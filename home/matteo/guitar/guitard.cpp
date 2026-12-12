// guitard: chitarra classica per MatSynth. Client JACK stereo + porta MIDI ALSA.
// DSP proprio, pensato per il Pi Zero 2 W: nessuna dipendenza oltre JACK e ALSA, nessun campione, nessuna allocazione
// nel callback. Le chitarre elettriche e acustiche in acciaio di MatSynth vengono dal SoundFont (FluidSynth): qui solo
// la classica, un processo, una traccia.
//
//   guitard [--model classical] [--client NOME] [--program N] [--jack-connect SX,DX]
//
// Come funziona: 6 corde = 6 voci (accordatura standard E2 A2 D3 G3 B3 E4). Ogni corda e' un anello Karplus-Strong
// esteso: linea di ritardo con interpolazione allpass (intonazione fine), filtro di perdita a un polo calcolato dalla
// durata voluta della fondamentale e della sesta parziale (misurate su chitarre vere con tools/guitar_compare.py).
// Eccitazione "commuted": impulso del tocco (polpastrello, unghia o plettro: tabelle calcolate all'avvio), pettine
// della posizione del pizzico, un po' di risposta della cassa. Sull'uscita la cassa vera: tre risonatori (aria e tavola).
// Durante slide e bending la lettura passa all'interpolazione lineare per campione: nessun salto di stato.
//
// MIDI (qualsiasi canale): note, CC7 volume, CC1 palm mute dal vivo (si somma al palm mute del pannello), CC64
// sustain, pitch bend, Program Change (preset). Controlli 0-127 (MatSynth concede alle parti CC7 e CC1, gli altri li
// manda il pannello, vedi guitar_params.py):
//   CC70 brillantezza, CC71 posizione del pizzico, CC72 cassa, CC73 durata, CC74 strum, CC75 velocita' strum,
//   CC76 legato, CC77 rumori, CC78 armonici, CC79 escursione bend, CC81 palm mute, CC82 tocco
// A fasce: strum (0-31 spento, 32-63 giu', 64-95 alternato, 96-127 su), bend (0-42: 2, 43-85: 5, 86-127: 12 semitoni),
// tocco (0-42 polpastrello, 43-85 unghia, 86-127 plettro), armonici (da 64 acceso).
// Legato: 0 spento, poi tempo di glide 0..300 ms (sotto 8 ms = hammer-on/pull-off).
#include <algorithm>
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

namespace {

constexpr float kPi = 3.14159265358979f;
constexpr int kStrings = 6;
constexpr int kBufLen = 4096;            // potenza di 2: E1 (E2 con bend di -12) a 96 kHz sta ancora dentro
constexpr int kBufMask = kBufLen - 1;
constexpr int kChunk = 16;               // i comandi lenti (glide, guadagni, strum) si aggiornano ogni 16 campioni
constexpr int kOpen[kStrings] = {40, 45, 50, 55, 59, 64};
constexpr int kMaxQueue = 16;
constexpr int kPulseMax = 512;           // impulso del tocco: al massimo ~5 ms a 96 kHz
constexpr int kTouches = 3;              // polpastrello, unghia, plettro

// Comandi e preset: stesso ordine e stessi numeri di guitar_params.py (lo controlla tests/test_guitar_params.py).
// GUITAR-CC-CLASSICAL
constexpr int kCcClassical[] = {70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 81, 82};
constexpr int kNumCc = sizeof kCcClassical / sizeof kCcClassical[0];
// GUITAR-PRESETS-CLASSICAL (bright, pluck, body, decay, strum, strum_speed, legato, noise, harmonics, bend_range, palm,
// touch)
constexpr uint8_t kPresetsClassical[][kNumCc] = {
    {64, 64, 64, 64, 0, 50, 0, 40, 0, 0, 0, 64},       // Nylon (unghia)
    {35, 90, 90, 60, 0, 50, 0, 25, 0, 0, 0, 20},       // Nylon scuro (polpastrello)
    {100, 30, 60, 50, 80, 90, 0, 60, 0, 0, 0, 64},     // Flamenco
    {70, 70, 70, 85, 0, 50, 20, 30, 0, 0, 0, 64},      // Arpeggio
    {80, 64, 64, 90, 0, 50, 0, 20, 127, 0, 0, 64},     // Armonici
    {75, 40, 50, 64, 0, 60, 0, 40, 0, 0, 0, 110},      // Plettro
};
constexpr int kNumPresets = sizeof kPresetsClassical / sizeof kPresetsClassical[0];
// Strum: stesse regole del router per le chitarre del SoundFont (home/matteo/matsynth_web/strum.py; lo controlla
// tests/test_strum.py). GUITAR-STRUM: finestra di raccolta (ms), spaziatura minima e massima (ms), calo di velocity per
// nota, pausa (ms) dopo cui l'alternato riparte giu'.
constexpr float kStrumWindowMs = 8, kStrumMinMs = 4, kStrumMaxMs = 40, kStrumVelDrop = .04f, kStrumResetMs = 1000;

inline float clampf(float x, float lo, float hi) { return x < lo ? lo : (x > hi ? hi : x); }

struct Biquad {
    float b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0, z1 = 0, z2 = 0;
    inline float run(float x) {   // forma diretta II trasposta
        float y = b0 * x + z1;
        z1 = b1 * x - a1 * y + z2;
        z2 = b2 * x - a2 * y;
        return y;
    }
    void set(float b0n, float b1n, float b2n, float a0, float a1n, float a2n) {
        b0 = b0n / a0; b1 = b1n / a0; b2 = b2n / a0; a1 = a1n / a0; a2 = a2n / a0;
    }
    void bandpass(float f, float q, float sr) {   // guadagno 1 al centro
        float w = 2 * kPi * f / sr, c = std::cos(w), al = std::sin(w) / (2 * q);
        set(al, 0, -al, 1 + al, -2 * c, 1 - al);
    }
    void highpass(float f, float q, float sr) {
        float w = 2 * kPi * f / sr, c = std::cos(w), al = std::sin(w) / (2 * q);
        set((1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + al, -2 * c, 1 - al);
    }
    void peak(float f, float q, float db, float sr) {
        float A = std::pow(10.f, db / 40.f), w = 2 * kPi * f / sr, c = std::cos(w), al = std::sin(w) / (2 * q);
        set(1 + al * A, -2 * c, 1 - al * A, 1 + al / A, -2 * c, 1 - al / A);
    }
};

// ritardo di fase (campioni) alla pulsazione w di y += a*(x-y)
inline float lpDelay(float a, float w) {
    float b = 1.f - a;
    return std::atan2(b * std::sin(w), 1.f - b * std::cos(w)) / w;
}
// modulo di y += a*(x-y) alla pulsazione w
inline float lpGain(float a, float w) {
    float b = 1.f - a;
    return a / std::sqrt(1.f - 2.f * b * std::cos(w) + b * b);
}
// ritardo di fase dell'allpass (c + z^-1)/(1 + c z^-1)
inline float apDelay(float c, float w) {
    float ph = std::atan2(-std::sin(w), c + std::cos(w)) - std::atan2(-c * std::sin(w), 1.f + c * std::cos(w));
    return -ph / w;
}

struct Voice {
    float buf[kBufLen];
    int wp = 0, N = 100;
    float apc = 0, apx = 0, apy = 0;         // allpass d'interpolazione
    float lp = 0, la = .9f;                  // filtro di perdita
    float g = .99f, gT = .99f;               // guadagno dell'anello (attuale, obiettivo)
    float P = 100, Pprev = 100;              // ritardo voluto (campioni, frazionario) ora e al blocco prima
    bool moving = false;                     // ritardo in movimento (slide, bending): lettura lineare
    // eccitazione
    int excN = 1 << 30, excLen = 0, excP = 0, excTouch = 1;
    float excCg = 0, excEa = .5f, excEl = 0, excEl2 = 0, excGain = 0, excBody = 0;   // tocco: passa-basso a 2 poli
    // rumore (unghia, plettro, rilascio): un burst filtrato passa-banda
    float nEnv = 0, nDec = 0, nLp = 0, nHp = 0, nA = .5f, nB = .1f;
    // smorzamento morbido dell'energia vecchia (re-pluck, hammer-on): 1 - depth*sin(pi*i/len)
    int rpLen = 0, rpI = 0; float rpDepth = 0;
    // stato
    bool active = false, gate = false, held = false;
    int note = -1;                // nota suonante (quella che spegne il note-off)
    int k = 1;                    // armonico (1 = fondamentale, 2 = armonico al 12° tasto)
    float pitch = 40, pitchT = 40, glideStep = 0;   // nota della corda (semitoni, con glide)
    int vel = 0;
    uint32_t age = 0;
    uint64_t onTime = 0;
    float peak = 0;
    int quietChunks = 0;
    bool dirty = true;            // ricalcolare N/apc/perdita
};

class Guitar {
public:
    void init(float sr) {
        sr_ = sr;
        uint32_t s = 22222u;
        for (int i = 0; i < kBufLen; i++) noise_[i] = rnd(s);
        // risposta della cassa nell'eccitazione (corta: il grosso della cassa e' sull'uscita)
        bodyLen_ = std::min((int)(0.05f * sr_), (int)body_.size());
        static const float modes[][3] = {   // Hz, costante di tempo (s), ampiezza
            {100, .020f, 1.0f}, {205, .015f, .7f}, {245, .012f, .45f}, {400, .009f, .4f},
            {530, .007f, .3f}, {780, .005f, .25f}, {1100, .004f, .2f}, {1600, .003f, .15f}};
        float e = 0;
        for (int i = 0; i < bodyLen_; i++) {
            float t = i / sr_, v = 0;
            for (auto &md : modes) v += md[2] * std::exp(-t / md[1]) * std::sin(2 * kPi * md[0] * t);
            body_[i] = v; e += v * v;
        }
        for (int i = 0; i < bodyLen_; i++) body_[i] /= std::sqrt(e);   // energia 1, come l'impulso del tocco
        // impulsi del tocco, area 1 (stessa fondamentale): finestre di Hann larghe come il contatto
        auto hann = [&](float *dst, float ms, float amt) {
            int n = std::max(1, std::min(kPulseMax, (int)(ms * .001f * sr_)));
            float sum = 0;
            for (int i = 0; i < n; i++) sum += .5f - .5f * std::cos(2 * kPi * (i + .5f) / n);
            for (int i = 0; i < n; i++) dst[i] += amt * (.5f - .5f * std::cos(2 * kPi * (i + .5f) / n)) / sum;
            return n;
        };
        memset(pulse_, 0, sizeof pulse_);
        pulseLen_[0] = hann(pulse_[0], .9f, 1.f);                                         // polpastrello
        pulseLen_[1] = std::max(hann(pulse_[1], .35f, .55f), hann(pulse_[1], .16f, .45f)); // unghia: polpa + unghia
        pulseLen_[2] = hann(pulse_[2], .06f, 1.f);                                        // plettro
        dcR_ = 1 - 2 * kPi * 20 / sr_;
        // cassa sull'uscita: aria, tavola e i suoi modi bassi (dove le nylon vere hanno piu' energia, guitar_compare.py)
        bodyBp_[0].bandpass(140, 1.4f, sr_); bodyBp_[1].bandpass(290, 1.8f, sr_);
        bodyHp_.highpass(115, 1.4f, sr_);   // sotto ~100 Hz la cassa irradia poco
        for (auto &v : v_) memset(v.buf, 0, sizeof v.buf);
        memset(val_, 0, sizeof val_);
        volume_ = 100;
        setProgram(0);
    }

    void setProgram(int n) {
        if (n < 0 || n >= kNumPresets) return;
        for (int i = 0; i < kNumCc; i++) cc(kCcClassical[i], kPresetsClassical[n][i]);
    }

    void cc(int c, int v) {
        v &= 0x7F;
        switch (c) {
        case 1: liveMute_ = v / 127.f; markAll(); return;
        case 7: volume_ = v; return;
        case 64: pedal_ = v >= 64; if (!pedal_) releaseHeld(); return;
        case 120: case 123: allOff(); return;
        }
        if (c < 70 || c > 82) return;
        val_[c] = (uint8_t)v;
        if (c == 72) {   // cassa sull'uscita
            const float b = p(72);
            bodyMix_ = 4.5f * b;
            bodyNorm_ = 1.f / (1.f + 1.8f * b);   // la cassa cambia il colore, non il volume
            bodyCut_.peak(850, 1.f, -5.f * b, sr_);
        }
        markAll();
    }

    void pitchBend(int v) {   // -8192..8191
        bend_ = v / 8192.f * bendRange();
        markAll();
    }

    void noteOn(int note, int vel) {
        if (vel == 0) { noteOff(note); return; }
        if (strumMode() != 0) {
            if (!collecting_) { collecting_ = true; collectEnd_ = t_ + (uint64_t)(kStrumWindowMs * .001f * sr_); nPend_ = 0; }
            if (nPend_ < kMaxQueue) { pend_[nPend_][0] = note; pend_[nPend_][1] = vel; pend_[nPend_][2] = 0; nPend_++; }
            return;
        }
        play(note, vel);
    }

    void noteOff(int note) {
        for (int i = 0; i < nPend_; i++) if (pend_[i][0] == note) pend_[i][2] = 1;          // finira' subito dopo
        for (int i = 0; i < nQueue_; i++) if (queue_[i].note == note) queue_[i].off = true;
        for (auto &v : v_)
            if (v.active && v.gate && v.note == note) release(v);
    }

    void render(float *l, float *r, int n) {
        const float master = std::pow(volume_ / 127.f, 1.5f) * kOutGain;
        for (int i0 = 0; i0 < n; i0 += kChunk) {
            int m = std::min(kChunk, n - i0);
            control();
            float mono[kChunk];
            for (int i = 0; i < m; i++) mono[i] = 0;
            for (auto &v : v_) if (v.active) voice(v, mono, m);
            for (int i = 0; i < m; i++) {
                float x = mono[i];
                float y = x - dcX_ + dcR_ * dcY_; dcX_ = x; dcY_ = y; x = y;   // DC fuori (il loop la conserva)
                if (bodyMix_ > 0) {
                    float b = bodyBp_[0].run(x) + .8f * bodyBp_[1].run(x);
                    x = bodyCut_.run(bodyHp_.run(x + bodyMix_ * b)) * bodyNorm_;
                }
                x = soft(x * master);
                l[i0 + i] = x; r[i0 + i] = x;
            }
            t_ += m;
        }
    }

    int activeVoices() const { int c = 0; for (auto &v : v_) c += v.active; return c; }

private:
    static constexpr float kOutGain = .65f;
    static inline float sq(float x) { return x * x; }
    static inline float rnd(uint32_t &s) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return (int32_t)s * (1.f / 2147483648.f); }
    static inline float soft(float x) {      // limitatore morbido, razionale
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    float p(int c) const { return val_[c] / 127.f; }
    int strumMode() const { int v = val_[74]; return v < 32 ? 0 : v < 64 ? 1 : v < 96 ? 2 : 3; }   // spento/giu'/alt/su
    float bendRange() const { int v = val_[79]; return v < 43 ? 2.f : v < 86 ? 5.f : 12.f; }
    bool harmonics() const { return val_[78] >= 64; }
    int touch() const { int v = val_[82]; return v < 43 ? 0 : v < 86 ? 1 : 2; }
    float palm() const { return std::max(p(81), liveMute_); }
    int fretsOn(int s) const { return s == kStrings - 1 ? 24 : 19; }   // la corda acuta arriva al 24°
    void markAll() { for (auto &v : v_) v.dirty = true; }

    // ── corde ──
    // corda per la nota fondamentale `n` (gia' nell'estensione): libera e piu' acuta, altrimenti la piu' vecchia
    int pick(int n) {
        int best = -1;
        for (int s = kStrings - 1; s >= 0; s--) {
            if (n < kOpen[s] || n > kOpen[s] + fretsOn(s)) continue;
            Voice &v = v_[s];
            if (!v.active || (!v.gate && !v.held)) {   // libera o in coda di rilascio: prendi la piu' acuta libera
                if (best < 0 || (v_[best].gate || v_[best].held)) best = s;
                if (!v.active) return s;
                continue;
            }
            if (best < 0 || ((v_[best].gate || v_[best].held) && v.age < v_[best].age)) best = s;
        }
        return best;
    }

    void play(int note, int vel) {
        // armonici: la corda suona un'ottava sotto, eccitata sul nodo (resta l'armonico 2)
        // (sotto il Mi3 non c'e' una corda un'ottava sotto: nota normale, non l'armonico di un'ottava sopra)
        bool harm = harmonics() && note - 12 >= kOpen[0];
        int base = harm ? note - 12 : note;
        while (base < kOpen[0]) base += 12;
        while (base > kOpen[kStrings - 1] + 24) base -= 12;
        // stessa nota gia' sotto le dita: ripizzica quella corda
        for (auto &v : v_)
            if (v.active && v.note == note && (v.gate || v.held)) { pluck(v, note, base, harm ? 2 : 1, vel); return; }
        // legato: una sola nota tenuta, entro un'ottava, raggiungibile sulla stessa corda
        int leg = val_[76];
        if (leg > 0 && !harm) {
            Voice *held = nullptr; int count = 0;
            for (auto &v : v_) if (v.active && v.gate) { held = &v; count++; }
            if (count == 1 && held->k == 1 && std::abs(base - held->note) <= 12 &&
                t_ - held->onTime > (uint64_t)(0.02f * sr_)) {
                int s = (int)(held - v_);
                if (base >= kOpen[s] && base <= kOpen[s] + fretsOn(s)) { legato(*held, note, base, vel, leg); return; }
            }
        }
        int s = pick(base);
        if (s < 0) return;
        pluck(v_[s], note, base, harm ? 2 : 1, vel);
    }

    void dip(Voice &v, int len, float depth) { v.rpLen = std::max(1, len); v.rpI = 0; v.rpDepth = depth; }

    // rumore: burst di rumore filtrato (passa-alto hp, passa-basso lp), decadimento `ms`
    void burst(Voice &v, float level, float ms, float hp, float lp) {
        if (level <= v.nEnv) return;
        v.nEnv = level; v.nDec = std::exp(-1.f / (ms * .001f * sr_));
        v.nA = 1 - std::exp(-2 * kPi * std::min(lp, .45f * sr_) / sr_);
        v.nB = 1 - std::exp(-2 * kPi * hp / sr_);
    }

    void pluck(Voice &v, int note, int base, int k, int vel) {
        if (!v.active) {
            memset(v.buf, 0, sizeof v.buf);
            v.apx = v.apy = v.lp = 0; v.excEl = v.excEl2 = 0; v.nLp = v.nHp = 0;
            v.g = v.gT = .99f; v.rpLen = 0;
        }
        const bool wasRinging = v.active;
        v.active = true; v.gate = true; v.held = false;
        v.note = note; v.k = k; v.vel = vel;
        v.pitch = v.pitchT = (float)base; v.glideStep = 0;
        v.age = ++clock_; v.onTime = t_; v.quietChunks = 0; v.peak = 1;
        v.dirty = true;
        params(v);
        v.Pprev = v.P; v.moving = false;
        if (wasRinging) dip(v, v.N, .8f);   // il dito che torna sulla corda smorza la vibrazione di prima
        // eccitazione
        const float vk = std::pow(vel / 127.f, 1.4f), pm = palm(), br = p(70);
        const int t = touch();
        float fc;   // passa-basso del tocco
        if (t == 0) fc = (1300 + 3000 * (.4f + .6f * br) * vk);                 // polpastrello: scuro
        else if (t == 1) fc = (2200 + 4500 * (.35f + .65f * br) * vk);        // unghia
        else fc = (6000 + 9000 * (.5f + .5f * br) * (.4f + .6f * vk));         // plettro: brillante sempre
        fc *= 1 - .65f * pm;
        float beta = .06f + .24f * p(71);
        v.excTouch = t;
        v.excP = std::max(1, (int)(beta * v.N));
        v.excCg = .9f;
        v.excBody = (.3f + .9f * p(72)) * (t == 0 ? 1.3f : t == 1 ? 1.f : .7f);
        v.excLen = std::max(bodyLen_, pulseLen_[t]) + v.excP + 32;
        if (k == 2) { v.excP = std::max(1, v.N / 2); v.excCg = -1.f; fc = std::max(fc, 3000.f); }   // dito sul nodo
        v.excEa = 1 - std::exp(-2 * kPi * std::min(fc, .45f * sr_) / sr_);
        v.excGain = (.25f + .75f * vk) * (k == 2 ? kHarmGain : 1.f) * kTouchGain[t] *
                    (t == 2 ? std::pow(440.f * std::exp2((base - 69) / 12.f) / 165.f, -.35f) : 1.f);   // plettro: piu' brillante in alto
        v.excN = 0; v.excEl = v.excEl2 = 0;
        // rumori: tic d'unghia, strisciata del plettro, niente col polpastrello
        const float nz = p(77) * (.3f + .7f * vk);
        if (t == 1) burst(v, .03f * nz, 1.2f, 900, 3200);
        else if (t == 2) burst(v, .02f * nz, 2.5f, 2000, 5000);
        else burst(v, .006f * nz, 1.f, 150, 900);   // polpastrello: solo un tonfo appena percettibile
    }

    void legato(Voice &v, int note, int base, int vel, int leg) {
        float ms = (leg - 1) / 126.f * 300.f;
        const bool down = base < v.pitch;
        v.note = note; v.pitchT = (float)base; v.age = ++clock_; v.onTime = t_;
        if (ms < 8.f) {   // hammer-on / pull-off: salto immediato, il dito smorza appena e da' un piccolo colpo
            v.pitch = (float)base; v.glideStep = 0; v.dirty = true; params(v);
            v.Pprev = v.P; v.moving = false;
            dip(v, (int)(.003f * sr_), down ? .25f : .35f);
            const float vk = std::pow(vel / 127.f, 1.4f);
            v.excTouch = 0; v.excP = 1; v.excCg = 0; v.excBody = 0;
            v.excLen = pulseLen_[0] + 32;
            const float fc = down ? 2500.f : 1200.f;   // pull-off: la corda e' tirata dal dito, piu' brillante
            v.excEa = 1 - std::exp(-2 * kPi * fc / sr_);
            v.excGain = (down ? .3f : .2f) * (.5f + .5f * vk);
            v.excN = 0; v.excEl = v.excEl2 = 0;
        } else {          // slide: la corda scivola, la lettura lineare la tiene pulita
            v.glideStep = (base - v.pitch) / std::max(1.f, ms * .001f * sr_ / kChunk);
        }
    }

    void release(Voice &v) {
        if (pedal_) { v.held = true; v.gate = false; return; }
        v.gate = false; v.dirty = true;
        // rumore di rilascio: il dito che ferma la corda, raramente e piano
        if (p(77) > 0 && rnd(seed_) > .4f) burst(v, p(77) * .004f, 5.f, 200, 1500);
    }

    // N, interpolazione, perdita, guadagno obiettivo
    void params(Voice &v) {
        if (!v.dirty) return;
        v.dirty = false;
        const float pm = palm(), f0 = 440.f * std::exp2((v.pitch - 69) / 12.f);   // fondamentale della corda
        const bool ringing = v.gate || v.held;
        const float dec = p(73);
        // durata della fondamentale (T60): misure su nylon vere, ~12 s sul Mi basso, ~6 s sul Mi cantino a meta' corsa
        float t60 = (2.f + 20.f * std::pow(dec, 1.3f)) * std::pow(82.4f / f0, .5f);
        // quanto piu' in fretta muore la sesta parziale rispetto alla fondamentale
        float r = (1.1f + 1.6f * (1 - p(70))) * std::pow(f0 / 165.f, .3f) * (1.f - .25f * dec);
        if (v.k == 2) { t60 *= 1.2f; r = 1 + (r - 1) * .5f; }
        if (pm > 0) { t60 *= 1 - .95f * pm; r *= 1 + 5 * pm; }
        if (!ringing) { t60 = std::min(t60, .08f + .25f * dec); r = std::max(r, 2.5f); }
        t60 = std::max(t60, .03f);
        r = std::max(r, 1.02f);
        // filtro di perdita: attenuazione in piu' alla sesta parziale = (r-1)*60/t60 dB/s
        const float w6 = std::min(2 * kPi * 6 * f0 * v.k / sr_, 2.5f);
        const float D = (r - 1) * 60.f / t60 / (f0 * v.k);              // dB per periodo
        const float q = std::pow(10.f, D / 10.f) - 1, c = 1 - std::cos(w6);
        float b = q > 1e-9f ? ((q + c) - std::sqrt(sq(q + c) - q * q)) / q : 0.f;   // |H(w6)|^-2 = 1 + q
        const float la = clampf(1 - b, .12f, .9995f);
        v.la = la;
        const float ft = f0 * v.k * std::exp2(bend_ / 12.f), w = 2 * kPi * ft / sr_;
        // guadagno: la fondamentale decade in t60 (il filtro di perdita ne toglie gia' un poco)
        v.gT = std::min(.99999f, std::pow(10.f, -3.f / (t60 * ft)) / lpGain(la, w));
        // ritardo dell'anello: la frequenza suonata (fondamentale * k) cade esattamente su un modo dell'anello
        float P = v.k * sr_ / ft - lpDelay(la, w);
        P = clampf(P, 4.f, kBufLen - 8.f);
        v.P = P;
        int N = (int)(P - .5f);
        float d = P - N;
        float cc = (1 - d) / (1 + d);
        d += d - apDelay(cc, w);                       // un passo di correzione: ritardo vero dell'allpass a w
        cc = (1 - d) / (1 + d);
        v.N = N; v.apc = cc;
    }

    // comandi lenti, ogni kChunk campioni
    void control() {
        // strum: chiuso il gruppo, le note partono ordinate e sfalsate
        if (collecting_ && t_ >= collectEnd_) {
            collecting_ = false;
            int mode = strumMode(), cnt = nPend_;
            for (int i = 1; i < cnt; i++)   // per altezza (insertion sort: al massimo 16)
                for (int j = i; j > 0 && pend_[j][0] < pend_[j - 1][0]; j--) std::swap(pend_[j], pend_[j - 1]);
            if (t_ - lastStrum_ > (uint64_t)(kStrumResetMs * .001f * sr_)) downNext_ = true;
            bool down = mode == 1 ? true : mode == 3 ? false : downNext_;
            downNext_ = !down; lastStrum_ = t_;
            const float spacing = (kStrumMinMs + (kStrumMaxMs - kStrumMinMs) * (1 - p(75))) * .001f * sr_;
            for (int i = 0; i < cnt && nQueue_ < kMaxQueue; i++) {
                int *e = pend_[down ? i : cnt - 1 - i];
                queue_[nQueue_++] = {e[0], std::max(1, (int)std::lround(e[1] * (1 - kStrumVelDrop * i))),
                                     t_ + (uint64_t)(i * spacing), e[2] != 0};
            }
            nPend_ = 0;
        }
        for (int i = 0; i < nQueue_;) {
            if (queue_[i].due <= t_) {
                Ev e = queue_[i];
                queue_[i] = queue_[--nQueue_];
                play(e.note, e.vel);
                if (e.off) for (auto &v : v_) if (v.active && v.gate && v.note == e.note) release(v);
            } else i++;
        }
        for (auto &v : v_) {
            if (!v.active) continue;
            if (v.glideStep != 0) {
                v.pitch += v.glideStep;
                if ((v.glideStep > 0 && v.pitch >= v.pitchT) || (v.glideStep < 0 && v.pitch <= v.pitchT)) {
                    v.pitch = v.pitchT; v.glideStep = 0;
                }
                v.dirty = true;
            }
            v.Pprev = v.P;
            params(v);
            const bool moving = std::fabs(v.P - v.Pprev) > 1e-3f;
            if (v.moving && !moving) {   // fine del movimento: l'allpass riparte dallo stato attuale della corda
                float x = v.buf[(v.wp - v.N) & kBufMask];
                v.apx = x; v.apy = x;
            }
            v.moving = moving;
            v.g += (v.gT - v.g) * .35f;
            if (v.excN >= v.excLen && v.peak < 2e-5f && v.nEnv < 1e-5f) { if (++v.quietChunks > 8) v.active = false; }
            else v.quietChunks = 0;
            v.peak = 0;
        }
    }

    void voice(Voice &v, float *out, int m) {
        const bool slow = v.excN < v.excLen || v.rpLen > 0;   // attacco o smorzamento in corso: raro
        if (v.moving) loop<true, true>(v, out, m);
        else if (slow) loop<true, false>(v, out, m);
        else loop<false, false>(v, out, m);
        if (v.nEnv > 1e-5f) {      // rumore: a parte, solo quando c'e'
            float nEnv = v.nEnv, lp = v.nLp, hp = v.nHp;
            const float a = v.nA, b = v.nB;
            for (int i = 0; i < m; i++) {
                float w = rnd(seed_) * nEnv;
                nEnv *= v.nDec;
                lp += a * (w - lp); hp += b * (lp - hp);
                out[i] += lp - hp;
            }
            v.nEnv = nEnv; v.nLp = lp; v.nHp = hp;
        }
    }

    // Il ciclo della corda. Lo stato sta in variabili locali (le scritture in buf/out non costringono a rileggerlo).
    // SLOW: attacco o smorzamento in corso. GLIDE: ritardo che cambia (slide, bend), lettura lineare per campione.
    template <bool SLOW, bool GLIDE>
    void loop(Voice &v, float *out, int m) {
        float *const buf = v.buf;
        const int N = v.N;
        const float apc = v.apc, la = v.la, g = v.g;
        int wp = v.wp;
        float apx = v.apx, apy = v.apy, lp = v.lp, pkPeak = v.peak;
        float Pc = v.Pprev; const float dP = (v.P - v.Pprev) / m;
        for (int i = 0; i < m; i++) {
            float ap;
            if (GLIDE) {
                Pc += dP;
                const float rp = (float)wp - Pc;
                const int i0 = (int)std::floor(rp);
                const float fr = rp - i0;
                const float a0 = buf[i0 & kBufMask], a1 = buf[(i0 + 1) & kBufMask];
                ap = a0 + fr * (a1 - a0);
            } else {
                float x = buf[(wp - N) & kBufMask];
                ap = apc * (x - apy) + apx; apx = x; apy = ap;
            }
            lp += la * (ap - lp);
            float fb = lp * g;
            if (SLOW || GLIDE) {
                if (v.rpLen > 0) {
                    fb *= 1.f - v.rpDepth * std::sin(kPi * v.rpI / v.rpLen);
                    if (++v.rpI >= v.rpLen) v.rpLen = 0;
                }
                if (v.excN < v.excLen) {
                    int n = v.excN++;
                    float s = src(v, n);
                    if (n >= v.excP) s -= v.excCg * src(v, n - v.excP);
                    v.excEl += v.excEa * (s - v.excEl);
                    v.excEl2 += v.excEa * (v.excEl - v.excEl2);
                    fb += v.excEl2 * v.excGain;
                }
            }
            buf[wp] = fb;
            wp = (wp + 1) & kBufMask;
            float a = std::fabs(fb); pkPeak = a > pkPeak ? a : pkPeak;
            out[i] += fb;
        }
        v.wp = wp; v.apx = apx; v.apy = apy; v.lp = lp; v.peak = pkPeak;
    }

    inline float src(const Voice &v, int n) const {
        float s = n < pulseLen_[v.excTouch] ? pulse_[v.excTouch][n] : 0.f;
        if (n < bodyLen_) s += v.excBody * body_[n];
        return s;
    }

    static constexpr float kTouchGain[kTouches] = {.78f, 1.f, 1.3f};   // stesso volume medio (guitar_test level)
    static constexpr float kHarmGain = .97f;   // armonici: stesso volume medio delle note normali (guitar_test level)
    struct Ev { int note, vel; uint64_t due; bool off; };

    float sr_ = 48000.f;
    Voice v_[kStrings];
    std::vector<float> body_ = std::vector<float>(9000);
    float noise_[kBufLen];
    float pulse_[kTouches][kPulseMax];
    int pulseLen_[kTouches] = {1, 1, 1};
    int bodyLen_ = 0;
    uint8_t val_[128];
    int volume_ = 100;
    bool pedal_ = false;
    float liveMute_ = 0, bend_ = 0;
    uint32_t clock_ = 0, seed_ = 12345u;
    uint64_t t_ = 0;
    // strum
    bool collecting_ = false, downNext_ = true;
    uint64_t collectEnd_ = 0, lastStrum_ = 0;
    int pend_[kMaxQueue][3] = {}, nPend_ = 0;
    Ev queue_[kMaxQueue]; int nQueue_ = 0;
    // uscita
    float dcR_ = .997f, dcX_ = 0, dcY_ = 0;
    float bodyMix_ = 0, bodyNorm_ = 1;
    Biquad bodyBp_[2], bodyHp_, bodyCut_;

    void releaseHeld() { for (auto &v : v_) if (v.held) { v.held = false; v.dirty = true; } }
    void allOff() {
        for (auto &v : v_) { v.gate = false; v.held = false; v.dirty = true; }
        nQueue_ = 0; nPend_ = 0; collecting_ = false;
    }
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

Guitar g_synth;

bool parseModel(const std::string &s) { return s == "classical"; }

}  // namespace

#ifdef GUITAR_OFFLINE
// Prova senza JACK.
//   g++ -O2 -DGUITAR_OFFLINE guitard.cpp -o guitar_test
//   ./guitar_test demo  classical out.wav [programma]       scala, strum, bend, palm, legato, armonici, tocchi, cassa...
//   ./guitar_test tune  classical                           errore d'intonazione (cent) da E2 a E6
//   ./guitar_test cpu   classical [programma [CC=valore...]]   6 corde tenute: % di un core
//   ./guitar_test note  classical out.wav NOTA VEL SECONDI [CC=valore...]   una nota (tools/guitar_compare.py)
//   ./guitar_test level classical                           armonici e tocchi: stesso volume delle note normali
//   ./guitar_test sweep classical CC                        CC a 0/64/127: T60, energia per banda, centroide
#include <chrono>

static void writeWav(const char *path, const std::vector<float> &x, int sr) {
    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return; }
    uint32_t n = x.size() * 2, v32; uint16_t v16;
    fwrite("RIFF", 1, 4, f); v32 = 36 + n; fwrite(&v32, 4, 1, f); fwrite("WAVEfmt ", 1, 8, f);
    v32 = 16; fwrite(&v32, 4, 1, f); v16 = 1; fwrite(&v16, 2, 1, f); v16 = 1; fwrite(&v16, 2, 1, f);
    v32 = sr; fwrite(&v32, 4, 1, f); v32 = sr * 2; fwrite(&v32, 4, 1, f); v16 = 2; fwrite(&v16, 2, 1, f);
    v16 = 16; fwrite(&v16, 2, 1, f); fwrite("data", 1, 4, f); fwrite(&n, 4, 1, f);
    for (float s : x) { int16_t q = (int16_t)clampf(s * 32000.f, -32767.f, 32767.f); fwrite(&q, 2, 1, f); }
    fclose(f);
}

struct Runner {
    int sr = 48000;
    std::vector<float> out;
    double busy = 0; float peak = 0; bool bad = false;
    void run(double secs) {
        const int block = 128;
        float l[block], r[block];
        int nb = (int)(secs * sr / block);
        for (int b = 0; b < nb; b++) {
            auto t0 = std::chrono::steady_clock::now();
            g_synth.render(l, r, block);
            busy += std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
            for (int i = 0; i < block; i++) {
                if (!std::isfinite(l[i])) bad = true;
                peak = std::fmax(peak, std::fabs(l[i]));
                out.push_back(l[i]);
            }
        }
    }
};

// f0 per autocorrelazione normalizzata vicino al periodo atteso, con interpolazione parabolica
static double estimateF0(const float *x, int n, double expect, int sr) {
    double T = sr / expect;
    int lo = (int)(T * .8), hi = (int)(T * 1.25) + 2;
    std::vector<double> r(hi + 2, 0.0);
    for (int lag = lo - 1; lag <= hi + 1; lag++) {
        double s = 0, e0 = 0, e1 = 0;
        for (int i = 0; i + lag < n; i++) { s += x[i] * x[i + lag]; e0 += x[i] * x[i]; e1 += x[i + lag] * x[i + lag]; }
        r[lag] = s / std::sqrt(e0 * e1 + 1e-30);
    }
    int best = lo;
    for (int lag = lo; lag <= hi; lag++) if (r[lag] > r[best]) best = lag;
    double a = r[best - 1], b = r[best], c = r[best + 1];
    double off = .5 * (a - c) / (a - 2 * b + c);
    return sr / (best + off);
}

static double rmsDb(const std::vector<float> &x, size_t a, size_t b) {
    double s = 0; b = std::min(b, x.size());
    for (size_t i = a; i < b; i++) s += x[i] * x[i];
    return 10 * std::log10(s / std::max<size_t>(1, b - a) + 1e-20);
}

// energia (dB) in una banda: DFT diretta su poche frequenze, finestra di Hann
static double bandDb(const std::vector<float> &x, size_t a, size_t n, double f1, double f2, int sr) {
    n = std::min(n, x.size() - a);
    double e = 0;
    for (double f = f1; f < f2; f *= 1.03) {
        double re = 0, im = 0, w = 2 * M_PI * f / sr;
        for (size_t i = 0; i < n; i++) {
            double h = .5 - .5 * std::cos(2 * M_PI * i / n);
            re += h * x[a + i] * std::cos(w * i); im += h * x[a + i] * std::sin(w * i);
        }
        e += re * re + im * im;
    }
    return 10 * std::log10(e + 1e-20);
}

static double centroid(const std::vector<float> &x, size_t a, size_t n, int sr) {
    n = std::min(n, x.size() - a);
    double num = 0, den = 0;
    for (double f = 60; f < 10000; f *= 1.02) {
        double re = 0, im = 0, w = 2 * M_PI * f / sr;
        for (size_t i = 0; i < n; i++) {
            double h = .5 - .5 * std::cos(2 * M_PI * i / n);
            re += h * x[a + i] * std::cos(w * i); im += h * x[a + i] * std::sin(w * i);
        }
        double m = std::sqrt(re * re + im * im);
        num += f * m; den += m;
    }
    return num / (den + 1e-20);
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "uso: guitar_test demo|tune|cpu|note|level|sweep classical [...]\n"); return 2; }
    std::string mode = argv[1];
    if (!parseModel(argv[2])) { fprintf(stderr, "modello sconosciuto (solo classical)\n"); return 2; }
    flushDenormals();
    Runner R;
    g_synth.init((float)R.sr);

    if (mode == "tune") {
        double worst = 0;
        for (int n = 40; n <= 88; n += 3) {
            g_synth.cc(123, 0); R.run(.6); R.out.clear();
            g_synth.noteOn(n, 90); R.run(.9);
            g_synth.noteOff(n);
            double expect = 440.0 * std::pow(2.0, (n - 69) / 12.0);
            int st = (int)(.3 * R.sr);
            double f = estimateF0(R.out.data() + st, (int)(R.out.size() - st), expect, R.sr);
            double cents = 1200 * std::log2(f / expect);
            worst = std::max(worst, std::fabs(cents));
            printf("nota %d: %.2f Hz attesi %.2f, %+.2f cent\n", n, f, expect, cents);
            R.out.clear();
        }
        printf("errore massimo %.2f cent\n", worst);
        return worst < 3.0 ? 0 : 1;
    }
    if (mode == "note") {   // una nota, per tools/guitar_compare.py
        if (argc < 7) { fprintf(stderr, "uso: guitar_test note classical out.wav nota vel secondi [CC=v...]\n"); return 2; }
        for (int i = 7; i < argc; i++) { int c, v; if (sscanf(argv[i], "%d=%d", &c, &v) == 2) g_synth.cc(c, v); }
        g_synth.noteOn(atoi(argv[4]), atoi(argv[5])); R.run(atof(argv[6]));
        g_synth.noteOff(atoi(argv[4])); R.run(.5);
        writeWav(argv[3], R.out, R.sr);
        return R.bad ? 1 : 0;
    }
    if (mode == "level") {   // RMS dei primi 300 ms: armonici e tocchi contro la nota normale con l'unghia
        auto measure = [&](int note, int harm, int tch) {
            g_synth.setProgram(0); g_synth.cc(78, harm); g_synth.cc(82, tch);
            g_synth.cc(123, 0); R.run(.5); R.out.clear();
            g_synth.noteOn(note, 100); R.run(.3);
            double d = rmsDb(R.out, 0, R.out.size());
            g_synth.noteOff(note); R.run(.3); R.out.clear();
            return d;
        };
        // armonici: ogni nota entro 1.5 dB; tocchi: media entro 1.5 dB, ogni nota entro 4 (il tocco brillante si sente
        // anche un po' piu' presente)
        double worstH = 0, worstT = 0, sumF = 0, sumP = 0; int cnt = 0;
        for (int n : {45, 52, 57, 62, 64, 69}) {
            double ref = measure(n, 0, 64);
            double h = measure(n, 127, 64) - ref, f = measure(n, 0, 20) - ref, pk = measure(n, 0, 110) - ref;
            printf("nota %d: armonici %+.1f dB, polpastrello %+.1f dB, plettro %+.1f dB\n", n, h, f, pk);
            worstH = std::max(worstH, std::fabs(h)); worstT = std::max({worstT, std::fabs(f), std::fabs(pk)});
            sumF += f; sumP += pk; cnt++;
        }
        printf("armonici: scarto massimo %.1f dB (tolleranza 1.5); tocchi: media polpastrello %+.1f, plettro %+.1f dB "
               "(tolleranza 1.5), nota peggiore %.1f dB (tolleranza 4)\n", worstH, sumF / cnt, sumP / cnt, worstT);
        return worstH <= 1.5 && std::fabs(sumF / cnt) <= 1.5 && std::fabs(sumP / cnt) <= 1.5 && worstT <= 4 ? 0 : 1;
    }
    if (mode == "sweep") {   // stessa nota e stesso accordo con il comando a 0, 64, 127
        if (argc < 4) { fprintf(stderr, "uso: guitar_test sweep classical CC\n"); return 2; }
        int c = atoi(argv[3]);
        printf("CC%d   T60(s)  80-300Hz  300-1k  1k-4k (dB, primo secondo)  centroide 0.5s / 2s\n", c);
        for (int v : {0, 64, 127}) {
            g_synth.setProgram(0); g_synth.cc(c, v); g_synth.cc(123, 0); R.run(.5); R.out.clear();
            g_synth.noteOn(45, 100); g_synth.noteOn(52, 100); g_synth.noteOn(57, 100); R.run(4.0);
            g_synth.noteOff(45); g_synth.noteOff(52); g_synth.noteOff(57); R.run(.2);
            // T60 dall'inviluppo RMS (finestre di 50 ms): pendenza fra -5 e -25 dB sotto il picco, estrapolata
            std::vector<double> env;
            const size_t w = R.sr / 20;
            for (size_t a = 0; a + w <= (size_t)(4.0 * R.sr); a += w) env.push_back(rmsDb(R.out, a, a + w));
            double top = *std::max_element(env.begin(), env.end());
            int i5 = -1, i25 = -1;
            for (int i = 0; i < (int)env.size(); i++) {
                if (i5 < 0 && env[i] < top - 5) i5 = i;
                if (i25 < 0 && env[i] < top - 25) i25 = i;
            }
            double t60 = i5 >= 0 && i25 > i5 ? 3.0 * (i25 - i5) * .05 : (i5 >= 0 ? 60.0 * (env.size() - i5) * .05 / std::max(1e-3, env[i5] - env.back()) : 99);
            const size_t sec = R.sr;
            printf("%5d   %6.2f  %8.1f  %6.1f  %5.1f                       %6.0f / %6.0f\n", v, t60,
                   bandDb(R.out, 0, sec, 80, 300, R.sr), bandDb(R.out, 0, sec, 300, 1000, R.sr),
                   bandDb(R.out, 0, sec, 1000, 4000, R.sr), centroid(R.out, R.sr / 2, 4096, R.sr),
                   centroid(R.out, 2 * R.sr, 4096, R.sr));
            R.out.clear();
        }
        return 0;
    }
    if (argc > 3 + (mode == "demo")) g_synth.setProgram(atoi(argv[3 + (mode == "demo")]));
    if (mode == "cpu") {
        for (int i = 5; i < argc; i++) { int c, v; if (sscanf(argv[i], "%d=%d", &c, &v) == 2) g_synth.cc(c, v); }
        int chord[] = {40, 47, 52, 56, 59, 64};
        for (int n : chord) g_synth.noteOn(n, 110);
        R.run(4.0);
        printf("6 corde: picco %.3f, NaN: %s, CPU %.2f%% di un core, voci attive alla fine %d\n", R.peak,
               R.bad ? "SI" : "no", 100.0 * R.busy / 4.0, g_synth.activeVoices());
        return R.bad ? 1 : 0;
    }
    if (mode != "demo" || argc < 4) { fprintf(stderr, "modalita' sconosciuta\n"); return 2; }
    const int prog = argc > 4 ? atoi(argv[4]) : 0;
    auto reset = [&]() { g_synth.setProgram(prog); };
    // scala
    int scale[] = {40, 45, 50, 55, 59, 64, 67, 72};
    for (int n : scale) { g_synth.noteOn(n, 100); R.run(.35); g_synth.noteOff(n); }
    R.run(.6);
    // accordi con strum alternato (Do, Sol, La-, Fa)
    g_synth.cc(74, 80);
    int chords[4][5] = {{48, 52, 55, 60, 64}, {43, 47, 50, 55, 59}, {45, 52, 57, 60, 64}, {41, 48, 53, 57, 60}};
    for (auto &c : chords) for (int rep = 0; rep < 2; rep++) {
        for (int n : c) g_synth.noteOn(n, rep ? 80 : 110);
        R.run(.45);
        for (int n : c) g_synth.noteOff(n);
        R.run(.05);
    }
    g_synth.cc(74, 0); R.run(.8);
    // bending
    g_synth.noteOn(67, 110); R.run(.3);
    for (int i = 0; i <= 40; i++) { g_synth.pitchBend(i * 8191 / 40); R.run(.01); }
    R.run(.5); g_synth.noteOff(67); g_synth.pitchBend(0); R.run(.4);
    // palm mute
    g_synth.cc(1, 110);
    for (int i = 0; i < 8; i++) { g_synth.noteOn(40, 110); R.run(.15); g_synth.noteOff(40); }
    g_synth.cc(1, 0); R.run(.4);
    // legato (hammer-on, pull-off e slide)
    g_synth.cc(76, 2);
    int lick[] = {57, 59, 60, 62, 64, 62, 60, 59, 57};
    g_synth.noteOn(lick[0], 100); R.run(.25);
    for (int i = 1; i < 9; i++) { g_synth.noteOn(lick[i], 100); g_synth.noteOff(lick[i - 1]); R.run(.25); }
    g_synth.noteOff(57); R.run(.3);
    g_synth.cc(76, 60);
    g_synth.noteOn(60, 100); R.run(.4); g_synth.noteOn(67, 100); g_synth.noteOff(60); R.run(.8);
    g_synth.noteOn(64, 100); g_synth.noteOff(67); R.run(.8); g_synth.noteOff(64);
    g_synth.cc(76, 0); R.run(.4);
    // armonici
    g_synth.cc(78, 127);
    int harm[] = {64, 69, 74, 76};
    for (int n : harm) { g_synth.noteOn(n, 100); R.run(.5); g_synth.noteOff(n); }
    g_synth.cc(78, 0); R.run(1.0);
    // tocchi: la stessa frase con polpastrello, unghia, plettro
    int phrase[] = {52, 55, 59, 64, 59, 55};
    for (int t : {20, 64, 110}) {
        reset(); g_synth.cc(82, t);
        for (int n : phrase) { g_synth.noteOn(n, 95); R.run(.3); g_synth.noteOff(n); }
        R.run(.8);
    }
    // cassa e durata a 0 / 64 / 127 (accordo di Mi minore tenuto)
    int em[] = {40, 47, 52, 55, 59, 64};
    for (int c : {72, 73}) for (int v : {0, 64, 127}) {
        reset(); g_synth.cc(c, v);
        for (int n : em) g_synth.noteOn(n, 100);
        R.run(2.2);
        for (int n : em) g_synth.noteOff(n);
        R.run(.5);
    }
    // rumori 0 contro 127
    for (int v : {0, 127}) {
        reset(); g_synth.cc(77, v);
        for (int n : phrase) { g_synth.noteOn(n, 100); R.run(.25); g_synth.noteOff(n); }
        R.run(.6);
    }
    writeWav(argv[3], R.out, R.sr);
    printf("demo: %.1f s, picco %.3f, NaN: %s, CPU %.2f%% di un core\n", R.out.size() / (double)R.sr, R.peak,
           R.bad ? "SI" : "no", 100.0 * R.busy / (R.out.size() / (double)R.sr));
    return R.bad ? 1 : 0;
}
#else
#include <alsa/asoundlib.h>
#include <jack/jack.h>

#include <atomic>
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
        case SND_SEQ_EVENT_PITCHBEND: g_synth.pitchBend(ev->data.control.value); break;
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
    std::string modelName = "classical", name = "Classica", connect;
    int program = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--model" && i + 1 < argc) modelName = argv[++i];
        else if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--program" && i + 1 < argc) program = atoi(argv[++i]);
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else {
            fprintf(stderr, "uso: guitard [--model classical] [--client NOME] [--program N] [--jack-connect SX,DX]\n");
            return 2;
        }
    }
    if (!parseModel(modelName)) { fprintf(stderr, "guitard: modello sconosciuto: %s (solo classical)\n", modelName.c_str()); return 2; }

    g_client = jack_client_open(name.c_str(), JackNoStartServer, nullptr);
    if (!g_client) { fprintf(stderr, "guitard: JACK non raggiungibile\n"); return 1; }
    g_out[0] = jack_port_register(g_client, "out_l", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_r", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);

    if (snd_seq_open(&g_seq, "default", SND_SEQ_OPEN_INPUT, SND_SEQ_NONBLOCK) < 0) {
        fprintf(stderr, "guitard: ALSA seq non disponibile\n"); return 1;
    }
    snd_seq_set_client_name(g_seq, name.c_str());
    if (snd_seq_create_simple_port(g_seq, name.c_str(), SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
                                   SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION) < 0) {
        fprintf(stderr, "guitard: porta ALSA non creata\n"); return 1;
    }

    g_synth.init((float)jack_get_sample_rate(g_client));
    if (program > 0) g_synth.setProgram(program);

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "guitard: attivazione JACK fallita\n"); return 1; }

    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "guitard: pronto (%s, %u Hz)\n", name.c_str(), jack_get_sample_rate(g_client));

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    while (g_run) usleep(200000);
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
#endif
