// mellotrond: Mellotron a nastri per MatSynth. Client JACK stereo + porta MIDI ALSA "Mellotron".
// Lettore di campioni proprio, pensato per il Pi Zero 2 W: nessuna dipendenza oltre JACK e ALSA, nessuna allocazione,
// nessun lock e nessuna lettura della SD nel callback.
//
//   mellotrond [--client NOME] [--tapes CARTELLA] [--program 0-5] [--jack-connect SX,DX]
//
// Come funziona: come nello strumento vero ogni tasto ha il suo nastro di ~8 secondi, che parte dall'inizio a ogni
// pressione e finisce (niente loop, se non lo si chiede). Tre piste A/B/C, ognuna con uno dei dieci nastri di kTapeIds, e un
// selettore continuo fra A, A+B, B, B+C, C. Ogni voce legge i nastri con un sinc a 8 punti (sorgente a 22050 Hz: con
// una Hermite le immagini sopra 11 kHz si sentirebbero), un motore solo trascina tutti i nastri (wow e flutter comuni) e ogni
// tasto ha una sua piccola deriva. Dopo la somma: usura (alti persi, saturazione, soffio), tono, rumore dei tasti.
//
// Nastri in RAM: al massimo due (~11,5 MB l'uno), perche' il selettore ne fa sentire al massimo due: A e B sotto il centro, B e
// C sopra. Al centro il nastro uscente ha guadagno zero, quindi li' lo scambio non si sente. Carica e libera solo il thread
// principale (Loader): mmap + mlock a pezzi, poi pubblica un puntatore atomico; il callback dissolve il nastro vecchio
// e lo restituisce. I campioni li scrive tools/make_mellotron_tapes.py (formato di tape.idx: vedi il suo docstring).
//
// MIDI (qualsiasi canale): note, pitch bend (+-2 semitoni), CC64 sustain, CC7 volume, CC10 pan (64 = centro), CC120/123
// tutto spento, Program Change 0-5 (preset). Controlli (0-127, stesso ordine di mellotron_params.py):
//   CC75/76/77 nastro della pista A/B/C (0-9), CC71 selettore (0 = A, 64 = B, 127 = C), CC74 tono, CC70 intonazione
//   (64 = esatta, +-3 semitoni), CC73 attacco, CC72 rilascio, CC78 wow e flutter, CC79 usura, CC80 rumore dei tasti,
//   interruttori (>= 64): CC81 dinamica, CC82 loop, CC83 mezza velocita', CC84 tasti oltre l'estensione.
// MatSynth concede alle parti solo CC7 e CC10, gli altri li manda il pannello (vedi mellotron_link.py).
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#if defined(__SSE__)
#include <xmmintrin.h>
#endif
#if defined(__aarch64__)
#include <arm_neon.h>
#endif

namespace {

constexpr float kPi = 3.14159265358979f;
constexpr int kPoly = 18;        // note insieme (ognuna legge fino a due nastri)
constexpr int kVoices = 32;      // voci fisiche: quelle oltre kPoly si stanno spegnendo (rubate o ribattute, pochi ms)
constexpr int kBlk = 16;         // passo di controllo in campioni: inviluppi, wow e guadagni scivolano nel mezzo
constexpr int kTapes = 10, kPrograms = 6;
constexpr int kKeyLo = 43, kKeyHi = 77;     // i 35 tasti veri
constexpr int kPad = 64;         // campioni muti fra un tasto e l'altro in tape.raw

// numero = valore di CC75/76/77, id = cartella; stesso ordine di mellotron_params.py e make_mellotron_tapes.py
constexpr const char *kTapeIds[kTapes] = {"mk2_violins", "m400_strings", "mk2_flute", "m400_choir", "m400_cello",
                                          "mk2_brass", "gc3_brass", "m400_woodwind", "m300a_violins", "m300b_violin"};

// nastro A, B, C, selettore, tono, intonazione, attacco, rilascio, wow, usura, tasti, dinamica, loop, mezza, estensione
constexpr int kOrder[15] = {75, 76, 77, 71, 74, 70, 73, 72, 78, 79, 80, 81, 82, 83, 84};
// ordine di Program Change 0-5, identico a mellotron_params.py
constexpr uint8_t kPresets[kPrograms][15] = {
    {0, 2, 3, 0, 100, 64, 0, 20, 40, 30, 30, 0, 0, 0, 127},       // Archi MkII
    {0, 2, 3, 64, 95, 64, 0, 20, 45, 30, 35, 0, 0, 0, 127},       // Flauto
    {0, 2, 3, 127, 100, 64, 5, 30, 35, 25, 25, 0, 0, 0, 127},     // Coro
    {1, 3, 4, 32, 100, 64, 5, 30, 40, 30, 25, 0, 0, 0, 127},      // Archi e coro
    {5, 4, 1, 32, 105, 64, 0, 20, 40, 30, 30, 0, 0, 0, 127},      // Ottoni e cello
    {0, 2, 3, 32, 70, 64, 0, 25, 100, 100, 70, 0, 0, 0, 127},     // Nastro consumato
};

// ── Interpolatore ───────────────────────────────────────────────────────────
// Sinc con finestra di Kaiser: 8 punti, 128 fasi con interpolazione lineare dei coefficienti (8 KB, sta nella cache L1).
constexpr int kTaps = 8, kPhaseBits = 7, kPhases = 1 << kPhaseBits;
constexpr double kCut = 0.92, kBeta = 5.0;      // taglio rispetto a 11025 Hz, finestra
alignas(64) float g_sinc[kPhases][2 * kTaps];   // coefficienti, poi differenza dalla fase seguente

void initSinc() {
    auto bessel = [](double x) {
        double s = 1, t = 1;
        for (int k = 1; k < 25; k++) { t *= x / (2 * k) * x / (2 * k); s += t; }
        return s;
    };
    std::vector<double> h((kPhases + 1) * kTaps);
    for (int p = 0; p <= kPhases; p++) {
        double sum = 0;
        for (int k = 0; k < kTaps; k++) {
            const double t = k - (kTaps / 2 - 1) - double(p) / kPhases, w = t / (kTaps / 2);
            const double s = std::fabs(t) < 1e-9 ? 1.0 : std::sin(M_PI * kCut * t) / (M_PI * kCut * t);
            h[p * kTaps + k] = std::fabs(w) >= 1 ? 0 : s * bessel(kBeta * std::sqrt(1 - w * w));
            sum += h[p * kTaps + k];
        }
        for (int k = 0; k < kTaps; k++) h[p * kTaps + k] /= sum;
    }
    for (int p = 0; p < kPhases; p++)
        for (int k = 0; k < kTaps; k++) {
            g_sinc[p][k] = float(h[p * kTaps + k]);
            g_sinc[p][kTaps + k] = float(h[(p + 1) * kTaps + k] - h[p * kTaps + k]);
        }
}

// Somma in `out` n campioni letti da `s` alla posizione pos (32.32) a passo step, col guadagno che scivola da g di dg.
void readTape(float *out, int n, const int16_t *s, uint64_t pos, uint64_t step, float g, float dg) {
    for (int i = 0; i < n; i++, pos += step) {
        const int16_t *p = s + int64_t(pos >> 32) - (kTaps / 2 - 1);
        const uint32_t fr = uint32_t(pos);
        const float *c = g_sinc[fr >> (32 - kPhaseBits)];
        const float mu = float(fr << kPhaseBits) * (1.f / 4294967296.f);
#if defined(__aarch64__)
        const int16x8_t w = vld1q_s16(p);
        float32x4_t a = vmulq_f32(vcvtq_f32_s32(vmovl_s16(vget_low_s16(w))), vfmaq_n_f32(vld1q_f32(c), vld1q_f32(c + 8), mu));
        a = vfmaq_f32(a, vcvtq_f32_s32(vmovl_high_s16(w)), vfmaq_n_f32(vld1q_f32(c + 4), vld1q_f32(c + 12), mu));
        const float y = vaddvq_f32(a);
#else
        float y = 0.f;
        for (int k = 0; k < kTaps; k++) y += float(p[k]) * (c[k] + mu * c[kTaps + k]);
#endif
        out[i] += y * g;
        g += dg;
    }
}

// ── Nastri ──────────────────────────────────────────────────────────────────
struct TapeNote {
    int offset = 0, length = 0, loopStart = 0, loopEnd = 0, xfade = 0;
    float corr = 0.f;
    float gain = 0.f;             // gia' diviso per 32768
    double ratio = 1.0;           // rate del nastro in Hz per la correzione d'accordatura
};
struct Tape {
    int id = 0, samples = 0;
    double rate = 0;
    TapeNote notes[kKeyHi - kKeyLo + 1];
    const int16_t *pcm = nullptr; // mmap bloccata in RAM
    size_t bytes = 0;
    ~Tape() { if (pcm) munmap(const_cast<int16_t *>(pcm), bytes); }
};

inline uint32_t packReq(int a, int b, int c, int mix) { return uint32_t(a | b << 4 | c << 8 | mix << 12); }

// Scambio dei nastri fra il thread principale e il callback: due posti, un puntatore atomico per verso.
struct Slots {
    std::atomic<uint32_t> req{0};              // piste e selettore voluti adesso (li scrive il callback)
    std::atomic<Tape *> in[2]{}, out[2]{};     // pubblicato dal caricatore / restituito dal callback
    std::atomic<bool> drop[2]{};               // il caricatore chiede il posto: dissolvi e restituisci
};

// ── Strumento ───────────────────────────────────────────────────────────────
struct Head {                     // una testina: la lettura del nastro di un posto da parte di una voce
    const TapeNote *n = nullptr;  // nullptr: nastro non caricato, o arrivato in fondo
    const int16_t *pcm = nullptr;
    uint64_t pos = 0;             // 32.32, relativa all'inizio del tasto
    bool looping = false;         // dentro la dissolvenza del loop
    float gOut = 0.f, gIn = 0.f;  // guadagni alla fine dell'ultimo passo
};
struct Voice {
    bool active = false, gate = false, held = false, dying = false;
    int note = 0, key = 0;        // tasto premuto e tasto (nastro) usato
    double t = 0;                 // secondi di nastro gia' passati: serve ai nastri che arrivano dopo
    double trans = 1.0;           // trasposizione dei tasti oltre l'estensione
    float vel = 1.f, att = 0.f, rel = 1.f, relS = 1.f;
    float dip = 1.f, dipTo = 1.f; // vuoti di livello del nastro consumato
    int dipLeft = 0;
    float drift = 0.f;            // deriva propria del tasto, in cent
    float amp = 0.f;
    uint32_t age = 0;
    Head h[2];
};

class Mellotron {
public:
    void init(float sr) {
        sr_ = sr;
        initSinc();
        blkS_ = kBlk / sr;
        for (int k = 0; k < 128; k++) {        // differenze fisse fra tasto e tasto: sempre le stesse, come una macchina vera
            keyOff_[k] = rnd() * 2.f;
            keyPh_[k] = rnd() * kPi;
            keyW_[k] = 2.f * kPi * (.09f + .05f * rnd());
        }
        relK_ = 1.f - std::exp(-blkS_ / .0012f);
        killK_ = std::exp(-6.9f * blkS_ / .005f);
        dipK_ = 1.f - std::exp(-blkS_ / .008f);
        slotK_ = blkS_ / .010f;
        glideK_ = 1.f - std::exp(-blkS_ / .05f);
        bendK_ = 1.f - std::exp(-blkS_ / .006f);
        const float hz[3] = {165.f, 610.f, 2100.f}, tau[3] = {.010f, .006f, .0025f}, lev[3] = {1.f, .8f, .55f};
        for (int m = 0; m < 3; m++) {          // risonanze della cassa: le eccita il colpo di ogni tasto
            const float r = std::exp(-1.f / (tau[m] * sr)), w = 2.f * kPi * hz[m] / sr;
            ra1_[m] = 2.f * r * std::cos(w); ra2_[m] = -r * r; rb_[m] = lev[m] * std::sin(w);
        }
        thumpK_ = std::exp(-1.f / (.0014f * sr));
        setProgram(0);
        bend_ = pitchTarget();
    }

    Slots slots;

    void setProgram(int n) {
        if (n < 0 || n >= kPrograms) return;
        for (int i = 0; i < 15; i++) cc(kOrder[i], kPresets[n][i]);
    }

    void cc(int c, int v) {
        v &= 0x7F;
        const float x = v / 127.f;
        switch (c) {
        case 7: volume_ = v; break;
        case 10: pan_ = v; break;                // pan: 64 centro, il lato opposto si abbassa
        case 64: pedal_ = v >= 64; if (!pedal_) releaseHeld(); break;
        case 75: case 76: case 77: track_[c - 75] = std::min(v, kTapes - 1); request(); break;
        case 71: mix_ = v; request(); break;
        case 74: toneFreq(500.f * std::exp2(5.2f * x)); break;                        // 500 Hz .. 18 kHz
        case 70: pitch_ = v >= 64 ? 3.f * (v - 64) / 63.f : 3.f * (v - 64) / 64.f; break;
        case 73: attInc_ = blkS_ / (.0007f * std::pow(2850.f, x)); break;             // 0,7 ms .. 2 s
        case 72: relMul_ = std::exp(-6.9f * blkS_ / (.012f * std::pow(250.f, x))); break;   // -60 dB in 12 ms .. 3 s
        case 78: wow_ = std::pow(x, 1.7f); break;
        case 79:
            age_ = x;
            ageA_ = 1.f - std::exp(-2.f * kPi * std::min(.45f * sr_, 15000.f * std::pow(.22f, x)) / sr_);
            hiss_ = x <= 0.f ? 0.f : .0030f * std::pow(x, 1.6f);
            break;
        case 80: click_ = .025f * x * x; break;
        case 81: dyn_ = v >= 64; break;
        case 82: loop_ = v >= 64; break;
        case 83: half_ = v >= 64; break;
        case 84: extend_ = v >= 64; break;
        case 120: for (auto &w : voices_) if (w.active) kill(w); break;
        case 123: allOff(); break;
        }
    }

    void bend(int v) { wheel_ = 2.f * v / 8192.f; }     // -8192..8191 -> +-2 semitoni

    void noteOn(int note, int vel) {
        if (vel == 0) { noteOff(note); return; }
        const int key = std::max(kKeyLo, std::min(kKeyHi, note));
        if (key != note && (!extend_ || std::abs(key - note) > 12)) return;
        int sounding = 0;
        for (auto &x : voices_) {
            if (!x.active || x.dying) continue;
            if (x.note == note) kill(x);        // ribattuta: il nastro torna all'inizio, il vecchio si spegne in pochi ms
            else sounding++;
        }
        while (sounding >= kPoly) {             // piene: si spegne la piu' vecchia, prima fra quelle gia' rilasciate
            Voice *old = nullptr;
            for (auto &x : voices_) {
                if (!x.active || x.dying) continue;
                const bool xf = !x.gate && !x.held, of = old && !old->gate && !old->held;
                if (!old || (xf && !of) || (xf == of && x.age < old->age)) old = &x;
            }
            kill(*old);
            sounding--;
        }
        Voice *v = nullptr;
        for (auto &x : voices_) if (!x.active) { v = &x; break; }
        if (!v) {                               // tutte occupate (raffica in un solo blocco): quella che si sente meno
            for (auto &x : voices_) if (x.dying && (!v || x.amp < v->amp)) v = &x;
            if (!v) v = &voices_[0];
        }
        *v = Voice();
        v->active = true; v->gate = true; v->note = note; v->key = key;
        v->trans = std::exp2((note - key) / 12.0);
        const float s = vel / 127.f;
        v->vel = dyn_ ? .12f + .88f * s * s : 1.f;
        v->age = ++clock_;
        v->drift = driftOf(key);
        for (int k = 0; k < 2; k++) if (cur_[k]) attach(v->h[k], *cur_[k], *v);
        if (cur_[0] || cur_[1]) thump(1.f);
    }

    void noteOff(int note) {
        for (auto &x : voices_)
            if (x.active && !x.dying && x.gate && x.note == note) {
                x.gate = false;
                if (pedal_) x.held = true;
                else if (x.amp > 0.f) thump(.6f);
            }
    }

    // mono -> due canali
    void render(float *l, float *r, int n) {
        bool playing = false;
        for (const auto &v : voices_) if (v.active) { playing = true; break; }
        takeTapes(playing);
        if (playing) quiet_ = 0;
        else if (quiet_ >= int(kHold * sr_)) {  // silenzio: si azzerano le code dei filtri e non si calcola piu' nulla
            if (!clean_) { clearTails(); clean_ = true; }
            memset(l, 0, n * sizeof(float));
            memset(r, 0, n * sizeof(float));
            return;
        }
        clean_ = false;
        volT_ = std::pow(volume_ / 127.f, 1.5f) * kLevel;
        for (int at = 0; at < n; at += kBlk) step(l + at, r + at, std::min(kBlk, n - at));
        if (!playing) {
            float peak = 0.f;
            for (int i = 0; i < n; i++) peak = std::fmax(peak, std::fmax(std::fabs(l[i]), std::fabs(r[i])));
            quiet_ = peak <= 1e-6f ? quiet_ + n : 0;                    // -120 dBFS
        }
    }

private:
    static constexpr float kHold = .1f;       // silenzio prima di fermarsi (s)
    // -8 dB: alla pari con FluidSynth a tocco normale (velocity 75, 5 LUFS sotto la 100). Qui il tocco non conta (dyn
    // spenta), quindi tarato a velocity 100 risultava 3 LUFS sopra gli altri appena si suonava meno forte.
    static constexpr float kLevel = .4f;
    static constexpr float kEndS = .08f;      // dissolvenza in fondo al nastro (s di nastro)
    static constexpr float kMotorHz[4] = {.53f, 1.27f, 6.3f, 9.7f};

    static inline float soft(float x) {       // limitatore morbido, razionale (niente tanh)
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    float rnd() {                             // -1..1
        seed_ ^= seed_ << 13; seed_ ^= seed_ >> 17; seed_ ^= seed_ << 5;
        return float(int32_t(seed_)) * (1.f / 2147483648.f);
    }
    float pitchTarget() const { return pitch_ + wheel_; }
    void toneFreq(float hz) {                 // passa basso a due poli (SVF): coefficienti solo al cambio
        const float g = std::tan(kPi * std::min(hz, .45f * sr_) / sr_), k = 1.4142f;
        ta1_ = 1.f / (1.f + g * (g + k)); ta2_ = g * ta1_; ta3_ = g * ta2_;
    }
    void request() { slots.req.store(packReq(track_[0], track_[1], track_[2], mix_), std::memory_order_release); }
    float driftOf(int key) const { return (keyOff_[key] + 1.6f * std::sin(keyPh_[key] + keyW_[key] * time_)) * 1.6f; }
    void kill(Voice &v) { v.dying = true; v.gate = v.held = false; }
    void releaseHeld() { for (auto &x : voices_) if (x.held) { x.held = false; if (x.active && !x.dying) thump(.6f); } }
    void allOff() { for (auto &x : voices_) { x.gate = false; x.held = false; } }
    void thump(float a) { thump_ = std::min(2.f, thump_ + a * (.8f + .35f * rnd())); }
    void clearTails() {
        thump_ = 0.f; hg_ = 0.f; hissLp_ = age1_ = age2_ = ts1_ = ts2_ = 0.f;
        for (int m = 0; m < 3; m++) ry1_[m] = ry2_[m] = 0.f;
        volS_ = -1.f;
    }

    // Mette la testina sul nastro alla posizione che avrebbe se il nastro fosse stato li' dall'inizio della nota.
    void attach(Head &h, const Tape &tp, const Voice &v) {
        const TapeNote &n = tp.notes[v.key - kKeyLo];
        h = Head();
        double p = v.t * n.ratio;
        if (loop_ && p > n.loopEnd - n.xfade) {
            const double from = n.loopStart - n.xfade;
            p = from + std::fmod(p - from, double(n.loopEnd - n.loopStart));
        }
        if (p >= n.length) return;             // il nastro sarebbe gia' finito
        h.n = &n; h.pcm = tp.pcm + n.offset;
        h.pos = uint64_t(p * 4294967296.0);
    }

    // Posti dei nastri: restituisce quelli chiesti quando il guadagno e' arrivato a zero, prende quelli pubblicati.
    void takeTapes(bool playing) {
        for (int k = 0; k < 2; k++) {
            if (cur_[k] && slots.drop[k].load(std::memory_order_acquire) && (gs_[k] <= 0.f || !playing)) {
                for (auto &v : voices_) v.h[k] = Head();
                slots.drop[k].store(false, std::memory_order_relaxed);
                slots.out[k].store(cur_[k], std::memory_order_release);
                cur_[k] = nullptr;
            }
            if (!cur_[k]) {
                gs_[k] = 0.f;
                if (Tape *t = slots.in[k].exchange(nullptr, std::memory_order_acquire)) {
                    cur_[k] = t;
                    for (auto &v : voices_) if (v.active) attach(v.h[k], *t, v);
                }
            }
            if (!playing) gs_[k] = slotTarget(k);
        }
    }

    // Guadagno voluto del nastro nel posto k: selettore a potenza costante; lo stesso nastro su due piste conta una volta.
    float slotTarget(int k) const {
        if (!cur_[k] || slots.drop[k].load(std::memory_order_relaxed)) return 0.f;
        const bool hi = mix_ > 64;
        const float x = hi ? (mix_ - 64) / 63.f : mix_ / 64.f;
        const float ga = x >= 1.f ? 0.f : std::cos(x * kPi / 2), gb = x >= 1.f ? 1.f : std::sin(x * kPi / 2);
        const int first = track_[hi ? 1 : 0], second = track_[hi ? 2 : 1], id = cur_[k]->id;
        if (first == second) return id == first ? 1.f : 0.f;
        return id == first ? ga : id == second ? gb : 0.f;
    }

    // Un passo di controllo (fino a 16 campioni).
    void step(float *l, float *r, int m) {
        alignas(16) float bus[kBlk] = {0.f};
        const float inv = 1.f / m, dt = m / sr_;
        // motore: due sinusoidi lente (wow), due veloci (flutter) e un po' di irregolarita'
        time_ += dt;
        if (time_ > 4000.f) time_ -= 4000.f;
        jit_ += (rnd() - jit_) * .06f;
        for (int i = 0; i < 4; i++) { ph_[i] += kMotorHz[i] * 2.f * kPi * dt; if (ph_[i] > 2 * kPi) ph_[i] -= 2 * kPi; }
        const float cents = wow_ > 0.f ? wow_ * (19.f * std::sin(ph_[0]) + 9.f * std::sin(ph_[1]) + 4.5f * std::sin(ph_[2])
                                                 + 2.5f * std::sin(ph_[3]) + 14.f * jit_) : 0.f;
        bend_ += (pitchTarget() - bend_) * bendK_;
        if (std::fabs(pitchTarget() - bend_) < 1e-4f) bend_ = pitchTarget();
        oct_ += ((half_ ? -1.f : 0.f) - oct_) * glideK_;
        const double motor = std::exp2(double(oct_) + bend_ / 12.0 + cents / 1200.0);
        for (int k = 0; k < 2; k++) {          // guadagni dei due nastri: scivolano in 10 ms
            const float to = slotTarget(k);
            gs_[k] = to > gs_[k] ? std::min(to, gs_[k] + slotK_) : std::max(to, gs_[k] - slotK_);
        }
        const bool slow = (++ctl_ & 31) == 0;
        float power = 0.f;
        for (auto &v : voices_) if (v.active) power += voice(v, bus, m, inv, dt, motor, slow);
        finish(bus, l, r, m, inv, std::sqrt(power));
    }

    // Somma una voce nel bus; -> potenza del suo inviluppo (per il soffio).
    float voice(Voice &v, float *bus, int m, float inv, float dt, double motor, bool slow) {
        if (v.att < 1.f) v.att = std::min(1.f, v.att + attInc_);
        if (v.dying) v.rel *= killK_;
        else if (!v.gate && !v.held) v.rel *= relMul_;
        v.relS += (v.rel - v.relS) * relK_;    // smussa lo spigolo del distacco: niente clic digitale
        if (slow) v.drift = driftOf(v.key);
        if (age_ > 0.f) {                      // vuoti di nastro: rari, brevi, piu' profondi col nastro consumato
            if (v.dipLeft > 0) { if (--v.dipLeft == 0) v.dipTo = 1.f; }
            else if (std::fabs(rnd()) < 2.f * age_ * age_ * dt) {
                v.dipTo = 1.f - .55f * age_ * (.4f + .6f * std::fabs(rnd()));
                v.dipLeft = int((.045f + .035f * rnd()) / blkS_);
            }
        } else v.dipTo = 1.f;
        v.dip += (v.dipTo - v.dip) * dipK_;
        const float amp = v.att * v.att * (3.f - 2.f * v.att) * v.relS * v.vel * v.dip;
        v.amp = amp;
        if (v.relS < 3e-5f) { v.active = false; return 0.f; }
        const double speed = v.trans * motor * (1.0 + v.drift * wow_ * 5.7779e-4);
        bool alive = false;
        for (int k = 0; k < 2; k++) {
            Head &h = v.h[k];
            if (!h.n) continue;
            const TapeNote &n = *h.n;
            const uint64_t inc = uint64_t(speed * n.ratio / sr_ * 4294967296.0), next = h.pos + inc * m;
            const int p1 = int(next >> 32), xs = n.loopEnd - n.xfade;
            float out = 1.f, in = 0.f;         // dissolvenza in fondo al nastro / ingresso del giro nuovo
            if (!h.looping && loop_ && int(h.pos >> 32) <= xs && p1 > xs) h.looping = true;
            if (h.looping) {                   // livello costante: le due parti si somigliano per `corr`
                const float w = std::min(1.f, float(p1 - xs) / n.xfade), u = 1.f - w;
                const float norm = 1.f / std::sqrt(u * u + w * w + 2.f * u * w * std::max(0.f, n.corr));
                out = u * norm; in = w * norm;
            } else {
                const float left = float(n.length - p1) / float(kEndS * n.ratio);
                if (left < 1.f) out = left > 0.f ? left * left * (3.f - 2.f * left) : 0.f;
            }
            const float g = amp * gs_[k] * n.gain, o1 = g * out, i1 = g * in;
            if (h.gOut > 0.f || o1 > 0.f) readTape(bus, m, h.pcm, h.pos, inc, h.gOut, (o1 - h.gOut) * inv);
            h.gOut = o1;
            if (h.looping) {
                const uint64_t back = uint64_t(n.loopEnd - n.loopStart) << 32;
                if (h.gIn > 0.f || i1 > 0.f) readTape(bus, m, h.pcm, h.pos - back, inc, h.gIn, (i1 - h.gIn) * inv);
                h.gIn = i1;
                h.pos = next;
                if (p1 >= n.loopEnd) { h.pos = next - back; h.looping = false; h.gOut = i1; h.gIn = 0.f; }
            } else {
                h.pos = next;
                if (p1 >= n.length) { h.n = nullptr; continue; }
            }
            alive = true;
        }
        v.t += speed * dt;
        // Nastro finito: la voce si libera. Se un nastro deve ancora arrivare si aspetta, al piu' la durata di un nastro.
        if (!alive && ((cur_[0] && cur_[1]) || (v.t > 9.0 && !loop_))) v.active = false;
        return alive ? amp * amp : 0.f;
    }

    // Usura, tono, rumori e uscita.
    void finish(float *bus, float *l, float *r, int m, float inv, float hissTo) {
        const float drive = 1.f + 2.5f * age_, back = (1.f + .3f * age_) / drive;   // un filo di guadagno contro gli alti persi
        const float hs = hg_, hd = (hissTo * hiss_ - hg_) * inv;
        hg_ = hissTo * hiss_;
        if (volS_ < 0.f) volS_ = volT_;
        const float vd = (volT_ - volS_) * inv * .15f;
        const float tl = std::min(1.f, 2.f * (1.f - pan_ / 127.f)), tr = std::min(1.f, 2.f * (pan_ / 127.f));
        const bool noise = hs > 0.f || hd != 0.f;
        bool knock = thump_ > 1e-4f;
        for (int k = 0; k < 3; k++) knock = knock || std::fabs(ry1_[k]) + std::fabs(ry2_[k]) > 1e-7f;
        for (int i = 0; i < m; i++) {
            float x = bus[i];
            x += age_ * (soft(x * drive) * back - x);
            if (noise) { hissLp_ += .55f * (rnd() - hissLp_); x += hissLp_ * (hs + hd * i); }
            age1_ += ageA_ * (x - age1_); age2_ += ageA_ * (age1_ - age2_);
            const float v3 = age2_ - ts2_, v1 = ta1_ * ts1_ + ta2_ * v3, v2 = ts2_ + ta2_ * ts1_ + ta3_ * v3;
            ts1_ = 2.f * v1 - ts1_; ts2_ = 2.f * v2 - ts2_;
            float y = v2;
            if (knock) {
                const float e = thump_ * (.4f + .6f * rnd());   // colpo piu' fruscio: ogni tasto un po' diverso
                thump_ *= thumpK_;
                float s = .12f * e;
                for (int k = 0; k < 3; k++) {
                    const float q = rb_[k] * e + ra1_[k] * ry1_[k] + ra2_[k] * ry2_[k];
                    ry2_[k] = ry1_[k]; ry1_[k] = q; s += q;
                }
                y += s * click_;
            }
            volS_ += vd;
            y = soft(y * volS_);
            panL_ += (tl - panL_) * .002f; panR_ += (tr - panR_) * .002f;
            l[i] = y * panL_;
            r[i] = y * panR_;
        }
        if (thump_ < 1e-4f) thump_ = 0.f;
    }

    float sr_ = 48000.f, blkS_ = kBlk / 48000.f;
    Voice voices_[kVoices];
    Tape *cur_[2] = {nullptr, nullptr};
    float gs_[2] = {0.f, 0.f};
    uint32_t clock_ = 0, seed_ = 0x2545F491u;
    unsigned ctl_ = 0;
    int track_[3] = {0, 2, 3}, mix_ = 0, pan_ = 64, volume_ = 100, quiet_ = 0;
    bool pedal_ = false, dyn_ = false, loop_ = false, half_ = false, extend_ = true, clean_ = false;
    float pitch_ = 0.f, wheel_ = 0.f, bend_ = 0.f, oct_ = 0.f;
    float attInc_ = 1.f, relMul_ = 0.f, relK_ = 1.f, killK_ = 0.f, dipK_ = 1.f, slotK_ = 1.f, glideK_ = 1.f, bendK_ = 1.f;
    float wow_ = 0.f, age_ = 0.f, ageA_ = 1.f, hiss_ = 0.f, click_ = 0.f;
    float time_ = 0.f, jit_ = 0.f, ph_[4] = {0.f, 1.f, 2.f, 3.f};
    float keyOff_[128], keyPh_[128], keyW_[128];
    float volT_ = 0.f, volS_ = -1.f, panL_ = 1.f, panR_ = 1.f;
    float hg_ = 0.f, hissLp_ = 0.f, age1_ = 0.f, age2_ = 0.f, ts1_ = 0.f, ts2_ = 0.f, ta1_ = 1.f, ta2_ = 0.f, ta3_ = 0.f;
    float thump_ = 0.f, thumpK_ = 0.f, ra1_[3], ra2_[3], rb_[3], ry1_[3] = {0.f, 0.f, 0.f}, ry2_[3] = {0.f, 0.f, 0.f};
};

// ── Caricatore (thread principale) ──────────────────────────────────────────
class Loader {
public:
    Loader(Slots &s, std::string root) : s_(s), root_(std::move(root)) {}

    // Da chiamare ogni pochi ms. Aspetta che i comandi stiano fermi kSettleMs: una raffica carica solo l'ultimo stato.
    void poll(double nowMs) {
        for (int k = 0; k < 2; k++)
            if (Tape *t = s_.out[k].exchange(nullptr, std::memory_order_acquire)) {
                delete t;
                have_[k] = nullptr; dropping_[k] = false;
            }
        const uint32_t r = s_.req.load(std::memory_order_acquire);
        if (r != last_ || since_ < 0) { last_ = r; since_ = nowMs; }
        if (nowMs - since_ < kSettleMs) return;
        int want[2];
        const int n = wanted(r, want);
        unsigned mask = 0;
        for (int i = 0; i < n; i++) mask |= 1u << want[i];
        failed_ &= mask;                       // un nastro mancante si riprova solo quando lo si richiede di nuovo
        for (int k = 0; k < 2; k++)
            if (have_[k] && !dropping_[k] && !(mask & 1u << ids_[k])) {
                dropping_[k] = true;
                s_.drop[k].store(true, std::memory_order_release);
            }
        for (int i = 0; i < n; i++) {
            if (holds(want[i]) || (failed_ & 1u << want[i])) continue;
            const int k = !have_[0] ? 0 : !have_[1] ? 1 : -1;
            if (k < 0) return;                 // si aspetta che il callback restituisca un posto
            Tape *t = load(want[i]);
            if (t) { have_[k] = t; ids_[k] = t->id; s_.in[k].store(t, std::memory_order_release); }
            return;                            // uno per giro: fra un nastro e l'altro si rilegge la richiesta
        }
    }

    bool settled() const {
        int want[2];
        const uint32_t r = s_.req.load(std::memory_order_acquire);
        const int n = wanted(r, want);
        if (r != last_) return false;
        for (int i = 0; i < n; i++) if (!holds(want[i]) && !(failed_ & 1u << want[i])) return false;
        return true;
    }

    bool verbose = true;

private:
    static constexpr double kSettleMs = 40.0;
    static constexpr size_t kChunk = 512 * 1024;

    bool holds(int id) const {
        for (int k = 0; k < 2; k++) if (have_[k] && !dropping_[k] && ids_[k] == id) return true;
        return false;
    }

    // I nastri che servono alla richiesta, prima quello che si sente di piu'. -> quanti (1 o 2)
    int wanted(uint32_t r, int *w) const {
        const int a = r & 15, b = r >> 4 & 15, c = r >> 8 & 15, mix = r >> 12 & 127;
        int x, y;
        if (mix < 64) { x = a; y = b; if (mix > 32) std::swap(x, y); }
        else if (mix > 64) { x = b; y = c; if (mix > 96) std::swap(x, y); }
        else { x = b; y = !holds(a) && holds(c) ? c : a; }       // al centro resta il vicino gia' in RAM
        w[0] = x; w[1] = y;
        return x == y ? 1 : 2;
    }

    Tape *fail(int id, const std::string &why, Tape *t) {
        fprintf(stderr, "mellotrond: nastro %s non caricato: %s\n", kTapeIds[id], why.c_str());
        failed_ |= 1u << id;
        delete t;
        return nullptr;
    }

    Tape *load(int id) {
        const std::string dir = root_ + "/" + kTapeIds[id];
        Tape *t = new Tape;
        t->id = id;
        const std::string err = readIndex(dir + "/tape.idx", *t);
        if (!err.empty()) return fail(id, err, t);
        const int fd = open((dir + "/tape.raw").c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) return fail(id, std::string("tape.raw: ") + strerror(errno), t);
        struct stat st;
        const size_t bytes = size_t(t->samples) * 2;
        if (fstat(fd, &st) || size_t(st.st_size) < bytes) { close(fd); return fail(id, "tape.raw troppo corto", t); }
        void *m = mmap(nullptr, bytes, PROT_READ, MAP_SHARED, fd, 0);
        if (m == MAP_FAILED) { close(fd); return fail(id, "mmap fallita", t); }
        t->pcm = static_cast<const int16_t *>(m);
        t->bytes = bytes;
        posix_fadvise(fd, 0, 0, POSIX_FADV_SEQUENTIAL);
        // A pezzi, cosi' una richiesta nuova interrompe subito la lettura dalla SD. mlock legge e blocca le pagine.
        int lockErr = 0;
        volatile char sink = 0;
        const char *base = static_cast<const char *>(m);
        for (size_t at = 0; at < bytes; at += kChunk) {
            const size_t len = std::min(kChunk, bytes - at);
            posix_fadvise(fd, off_t(at + len), off_t(kChunk), POSIX_FADV_WILLNEED);
            if (!lockErr && mlock(base + at, len)) lockErr = errno;
            if (lockErr) for (size_t i = 0; i < len; i += 4096) sink = char(sink + base[at + i]);
            int want[2];
            const int n = wanted(s_.req.load(std::memory_order_acquire), want);
            if (want[0] != id && (n < 2 || want[1] != id)) {
                close(fd);
                if (verbose) fprintf(stderr, "mellotrond: nastro %s non serve piu', lettura interrotta\n", kTapeIds[id]);
                delete t;
                return nullptr;
            }
        }
        close(fd);
        if (lockErr && !warned_) {
            warned_ = true;
            fprintf(stderr, "mellotrond: mlock non riuscita (%s): possibili xrun\n", strerror(lockErr));
        }
        if (verbose) fprintf(stderr, "mellotrond: nastro %s in RAM (%.1f MB)\n", kTapeIds[id], bytes / 1048576.0);
        return t;
    }

    // Legge tape.idx e controlla ogni numero: un file rovinato deve dare un messaggio, mai una lettura fuori dai campioni.
    static std::string readIndex(const std::string &path, Tape &t) {
        FILE *f = fopen(path.c_str(), "r");
        if (!f) return "tape.idx: " + std::string(strerror(errno));
        char line[256];
        std::string err;
        unsigned long long seen = 0;
        int version = 0;
        if (!fgets(line, sizeof line, f) || sscanf(line, "mellotron-tape %d", &version) != 1 || version != 1)
            err = "tape.idx: formato non riconosciuto";
        while (err.empty() && fgets(line, sizeof line, f)) {
            int key; float cents, gain;
            TapeNote n;
            if (sscanf(line, "rate %lf", &t.rate) == 1 || sscanf(line, "samples %d", &t.samples) == 1) continue;
            if (strncmp(line, "note ", 5)) continue;
            if (sscanf(line, "note %d %d %d %f %f %d %d %d %f", &key, &n.offset, &n.length, &cents, &gain, &n.loopStart,
                       &n.loopEnd, &n.xfade, &n.corr) != 9) { err = "tape.idx: riga non valida"; break; }
            if (key < kKeyLo || key > kKeyHi) continue;
            const bool ok = t.rate >= 8000 && t.rate <= 48000 && t.samples > 0 && t.samples < (1 << 28) && n.offset >= kPad
                && n.length > 0 && n.offset < t.samples && n.length <= t.samples - n.offset - kPad && n.xfade >= 32
                && n.loopStart >= n.xfade && n.loopEnd <= n.length && n.loopEnd > n.loopStart
                && n.loopEnd - n.loopStart >= n.xfade + kPad && std::fabs(cents) <= 1300.f && gain >= 0.f && gain < 100.f
                && std::fabs(n.corr) <= 1.f;
            if (!ok) { err = "tape.idx: valori fuori posto al tasto " + std::to_string(key); break; }
            n.gain = gain / 32768.f;
            n.ratio = t.rate * std::exp2(cents / 1200.0);
            t.notes[key - kKeyLo] = n;
            seen |= 1ull << (key - kKeyLo);
        }
        fclose(f);
        if (err.empty() && seen != (1ull << (kKeyHi - kKeyLo + 1)) - 1) err = "tape.idx: mancano dei tasti";
        return err;
    }

    Slots &s_;
    std::string root_;
    Tape *have_[2] = {nullptr, nullptr};       // pubblicati e non ancora restituiti
    int ids_[2] = {0, 0};
    bool dropping_[2] = {false, false}, warned_ = false;
    unsigned failed_ = 0;
    uint32_t last_ = 0;
    double since_ = -1;
};

inline void flushDenormals() {
#if defined(__SSE__)
    _mm_setcsr(_mm_getcsr() | 0x8040);
#elif defined(__aarch64__)
    uint64_t fpcr;
    asm volatile("mrs %0, fpcr" : "=r"(fpcr));
    fpcr |= (1ull << 24);
    asm volatile("msr fpcr, %0" : : "r"(fpcr));
#endif
}

std::string besideBinary() {     // tapes/ accanto al binario
    char buf[4096];
    const ssize_t n = readlink("/proc/self/exe", buf, sizeof buf - 1);
    if (n <= 0) return "tapes";
    const std::string p(buf, size_t(n));
    return p.substr(0, p.rfind('/')) + "/tapes";
}

Mellotron g_synth;

}  // namespace

#ifdef MELLOTRON_OFFLINE
// Prova senza JACK: suona e scrive un WAV stereo; stampa picco, NaN e tempo di calcolo.
//   g++ -O2 -DMELLOTRON_OFFLINE mellotrond.cpp -o mellotron_test -lpthread
//   ./mellotron_test out.wav [programma] [--tapes CARTELLA]            accordo di 8 note + rilascio
//   ./mellotron_test out.wav --script FILE [--float] [--tapes ...]     una riga per evento, in ordine di tempo:
//                                             "MS on N V", "MS off N", "MS cc C V", "MS bend V", "MS pgm N", "MS end"
//   ./mellotron_test --stress SECONDI [--tapes ...]                    due thread e comandi a caso (per i sanitizer)
#include <chrono>
#include <thread>

static void writeWav(const char *path, const std::vector<float> &x, int sr, bool flt) {
    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return; }
    const int width = flt ? 4 : 2;
    auto u32 = [&](uint32_t v) { fwrite(&v, 4, 1, f); };
    auto u16 = [&](uint16_t v) { fwrite(&v, 2, 1, f); };
    const uint32_t n = uint32_t(x.size() * width);
    fwrite("RIFF", 1, 4, f); u32(36 + n); fwrite("WAVEfmt ", 1, 8, f); u32(16); u16(flt ? 3 : 1); u16(2); u32(sr);
    u32(sr * 2 * width); u16(2 * width); u16(8 * width); fwrite("data", 1, 4, f); u32(n);
    if (flt) fwrite(x.data(), 4, x.size(), f);
    else for (float v : x) { const int16_t s = int16_t(std::lrint(v * 32000.f)); fwrite(&s, 2, 1, f); }
    fclose(f);
}

static int stress(const std::string &root, int secs) {
    std::atomic<bool> run{true}, bad{false};
    Loader loader(g_synth.slots, root);
    loader.verbose = false;
    std::thread audio([&] {
        flushDenormals();
        float l[256], r[256];
        unsigned s = 12345;
        auto rn = [&](int n) { s = s * 1664525u + 1013904223u; return int((s >> 8) % unsigned(n)); };
        const int ccs[] = {75, 76, 77, 71, 71, 74, 70, 73, 72, 78, 79, 80, 81, 82, 83, 84, 64, 7, 10, 120, 123};
        while (run) {
            for (int i = rn(4); i > 0; i--) {
                const int k = rn(12);
                if (k < 6) g_synth.noteOn(28 + rn(66), 1 + rn(127));
                else if (k < 9) g_synth.noteOff(28 + rn(66));
                else if (k == 9) { if (rn(40) == 0) g_synth.setProgram(rn(kPrograms)); }
                else if (k == 10) g_synth.bend(rn(16384) - 8192);
                else if (rn(6) == 0) g_synth.cc(ccs[rn(21)], rn(128));
            }
            const int n = 1 + rn(256);
            g_synth.render(l, r, n);
            for (int i = 0; i < n; i++) if (!std::isfinite(l[i]) || std::fabs(l[i]) > 1.f) bad = true;
            std::this_thread::sleep_for(std::chrono::microseconds(300));
        }
    });
    const auto t0 = std::chrono::steady_clock::now();
    for (;;) {
        const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        if (ms > secs * 1000.0) break;
        loader.poll(ms);
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    run = false;
    audio.join();
    printf("prova a due thread: %s\n", bad ? "VALORI NON VALIDI" : "ok");
    return bad ? 1 : 0;
}

int main(int argc, char **argv) {
    const int sr = 48000, block = 128;
    std::string out, script, root = besideBinary();
    int program = 0, stressS = 0;
    bool flt = false;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--tapes" && i + 1 < argc) root = argv[++i];
        else if (a == "--script" && i + 1 < argc) script = argv[++i];
        else if (a == "--stress" && i + 1 < argc) stressS = atoi(argv[++i]);
        else if (a == "--float") flt = true;
        else if (out.empty()) out = a;
        else program = atoi(a.c_str());
    }
    flushDenormals();
    g_synth.init(float(sr));
    if (stressS) return stress(root, stressS);
    if (out.empty()) { fprintf(stderr, "uso: mellotron_test out.wav [programma]\n"); return 2; }
    g_synth.setProgram(program);

    struct Ev { double ms; std::string k; int a, b; };
    std::vector<Ev> evs;
    if (script.empty()) {
        const int notes[] = {48, 55, 60, 64, 67, 72, 76, 77};
        for (int n : notes) evs.push_back({0, "on", n, 100});
        for (int n : notes) evs.push_back({4000, "off", n, 0});
        evs.push_back({6000, "end", 0, 0});
    } else {
        FILE *f = fopen(script.c_str(), "r");
        if (!f) { perror(script.c_str()); return 2; }
        char line[128], k[16];
        while (fgets(line, sizeof line, f)) {
            Ev e{0, "", 0, 0};
            if (sscanf(line, "%lf %15s %d %d", &e.ms, k, &e.a, &e.b) >= 2) { e.k = k; evs.push_back(e); }
        }
        fclose(f);
    }
    Loader loader(g_synth.slots, root);
    float bl[block], br[block];
    double clock = 0;                                        // tempo simulato: i nastri si caricano prima delle note
    for (int i = 0; i < 400 && !(i > 30 && loader.settled()); i++, clock += 1000.0 * block / sr) {
        g_synth.render(bl, br, block);
        loader.poll(clock);
    }
    std::vector<float> x;
    double busy = 0; float peak = 0; bool bad = false;
    size_t at = 0;
    for (long b = 0;; b++) {
        const double ms = b * 1000.0 * block / sr;
        bool end = at >= evs.size();
        for (; at < evs.size() && evs[at].ms <= ms; at++) {
            const Ev &e = evs[at];
            if (e.k == "on") g_synth.noteOn(e.a, e.b);
            else if (e.k == "off") g_synth.noteOff(e.a);
            else if (e.k == "cc") g_synth.cc(e.a, e.b);
            else if (e.k == "bend") g_synth.bend(e.a);
            else if (e.k == "pgm") g_synth.setProgram(e.a);
            else if (e.k == "end") end = true;
        }
        if (end) break;
        loader.poll(clock + ms);
        const auto t0 = std::chrono::steady_clock::now();
        g_synth.render(bl, br, block);
        busy += std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        for (int i = 0; i < block; i++) {
            if (!std::isfinite(bl[i]) || !std::isfinite(br[i])) bad = true;
            peak = std::fmax(peak, std::fmax(std::fabs(bl[i]), std::fabs(br[i])));
            x.push_back(bl[i]); x.push_back(br[i]);
        }
    }
    writeWav(out.c_str(), x, sr, flt);
    printf("picco %.3f, NaN/inf: %s, CPU: %.2f%% di un core\n", peak, bad ? "SI" : "no", 100.0 * busy * sr / (x.size() / 2.0));
    return bad ? 1 : 0;
}
#else
#include <alsa/asoundlib.h>
#include <jack/jack.h>

#include <chrono>
#include <csignal>

static std::atomic<bool> g_run{true};
static jack_client_t *g_client;
static jack_port_t *g_out[2];
static snd_seq_t *g_seq;

static int process(jack_nframes_t nframes, void *) {
    static bool fz = false;
    if (!fz) { flushDenormals(); fz = true; }   // il flag e' per thread: va messo nel thread del callback
    snd_seq_event_t *ev = nullptr;
    while (snd_seq_event_input(g_seq, &ev) >= 0 && ev) {
        switch (ev->type) {
        case SND_SEQ_EVENT_NOTEON: g_synth.noteOn(ev->data.note.note, ev->data.note.velocity); break;
        case SND_SEQ_EVENT_NOTEOFF: g_synth.noteOff(ev->data.note.note); break;
        case SND_SEQ_EVENT_CONTROLLER: g_synth.cc(ev->data.control.param, ev->data.control.value); break;
        case SND_SEQ_EVENT_PGMCHANGE: g_synth.setProgram(ev->data.control.value); break;
        case SND_SEQ_EVENT_PITCHBEND: g_synth.bend(ev->data.control.value); break;
        default: break;
        }
    }
    float *l = (float *)jack_port_get_buffer(g_out[0], nframes);
    float *r = (float *)jack_port_get_buffer(g_out[1], nframes);
    g_synth.render(l, r, (int)nframes);
    return 0;
}

static void onSignal(int) { g_run = false; }

int main(int argc, char **argv) {
    std::string name = "Mellotron", connect, tapes = besideBinary();
    int program = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--tapes" && i + 1 < argc) tapes = argv[++i];
        else if (a == "--program" && i + 1 < argc) program = atoi(argv[++i]);
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else {
            fprintf(stderr, "uso: mellotrond [--client NOME] [--tapes CARTELLA] [--program 0-5] [--jack-connect SX,DX]\n");
            return 2;
        }
    }

    g_client = jack_client_open(name.c_str(), JackNoStartServer, nullptr);
    if (!g_client) { fprintf(stderr, "mellotrond: JACK non raggiungibile\n"); return 1; }
    g_out[0] = jack_port_register(g_client, "out_l", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_r", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);

    if (snd_seq_open(&g_seq, "default", SND_SEQ_OPEN_INPUT, SND_SEQ_NONBLOCK) < 0) {
        fprintf(stderr, "mellotrond: ALSA seq non disponibile\n"); return 1;
    }
    snd_seq_set_client_name(g_seq, name.c_str());
    if (snd_seq_create_simple_port(g_seq, name.c_str(), SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
                                   SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION) < 0) {
        fprintf(stderr, "mellotrond: porta ALSA non creata\n"); return 1;
    }

    g_synth.init((float)jack_get_sample_rate(g_client));
    if (program > 0 && program < kPrograms) g_synth.setProgram(program);

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "mellotrond: attivazione JACK fallita\n"); return 1; }
    // Codice, pile e buffer JACK bloccati in RAM. Solo MCL_CURRENT: con MCL_FUTURE la mmap di un nastro lo leggerebbe
    // tutto in un colpo e non si potrebbe interrompere; i nastri si bloccano da soli, a pezzi (Loader::load).
    if (mlockall(MCL_CURRENT)) fprintf(stderr, "mellotrond: mlockall non riuscita (%s): possibili xrun\n", strerror(errno));

    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "mellotrond: pronto (%s, %u Hz, nastri in %s)\n", name.c_str(), jack_get_sample_rate(g_client), tapes.c_str());

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    Loader loader(g_synth.slots, tapes);
    const auto t0 = std::chrono::steady_clock::now();
    while (g_run) {
        loader.poll(std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count());
        usleep(20000);
    }
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
#endif
