// solinad: string machine tipo Solina per MatSynth. Client JACK stereo + porta MIDI ALSA "Solina".
// DSP proprio, pensato per il Pi Zero 2 W: nessuna dipendenza oltre JACK e ALSA, nessuna allocazione nel callback.
//
//   solinad [--client NOME] [--program 0-4] [--jack-connect SX,DX]
//
// Come funziona: ogni nota sonante ha tre saw PolyBLEP (16', 8', 4') con un inviluppo lento. Le note si sommano in tre
// bus (uno per piede) e i registri Violin/Viola/Cello/Bass sono filtri a un polo su quei bus, mescolati dai loro
// controlli. Alla fine l'ensemble: tre linee di ritardo modulate da LFO sfasati di 120 gradi (lento + veloce), come il
// chorus della Solina. Costo: una manciata di operazioni per nota sonante e per campione, piu' una cifra fissa.
//
// MIDI (qualsiasi canale): note, CC64 sustain, CC7 volume, Program Change 0-4 (preset). Controlli (0-127):
//   CC70 Violin, CC71 Viola, CC72 Cello, CC73 Bass, CC74 attacco, CC75 rilascio,
//   CC76 ensemble (>=64 acceso), CC77 velocita' ensemble, CC78 profondita' ensemble.
// MatSynth concede alle parti solo CC7, gli altri li manda il pannello (vedi solina_link.py).
// Nota: la profondita' e' su CC78 e non su CC1, per non farsela spostare dalla ruota di modulazione della tastiera.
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
constexpr int kVoices = 32;
constexpr int kDelayLen = 4096;  // potenza di 2: 40 ms a 96 kHz stanno largamente

struct Preset { uint8_t violin, viola, cello, bass, attack, release, ens, depth, rate; };
// ordine di Program Change 0-4, identico a solina_params.py
constexpr Preset kPresets[5] = {
    {100, 0, 60, 0, 40, 50, 127, 80, 64},     // Strings
    {127, 0, 0, 0, 30, 40, 127, 90, 64},      // Violin
    {0, 127, 40, 0, 50, 60, 127, 80, 50},     // Viola
    {0, 40, 127, 60, 50, 70, 127, 70, 45},    // Cello
    {90, 80, 90, 70, 60, 90, 127, 100, 70},   // Full
};

inline float polyblep(float t, float dt) {
    if (t < dt) { t /= dt; return t + t - t * t - 1.f; }
    if (t > 1.f - dt) { t = (t - 1.f) / dt; return t * t + t + t + 1.f; }
    return 0.f;
}

struct OnePole {
    float y = 0.f, a = 0.f;
    void setFreq(float hz, float sr) { a = 1.f - std::exp(-2.f * kPi * hz / sr); }
    inline float lp(float x) { y += a * (x - y); return y; }
};

struct Voice {
    bool active = false, gate = false, held = false;
    int note = 0;
    float inc = 0.f;        // frequenza / sr (8')
    float p16 = 0.f, p8 = 0.f, p4 = 0.f;
    float env = 0.f;
    uint32_t age = 0;
};

class Solina {
public:
    void init(float sr) {
        sr_ = sr;
        setProgram(0);
        volume_ = 100;
        filt(); envCoefs(); lfoRates();
        memset(delay_, 0, sizeof delay_);
    }

    void setProgram(int n) {
        if (n < 0 || n > 4) return;
        const Preset &p = kPresets[n];
        cc(70, p.violin); cc(71, p.viola); cc(72, p.cello); cc(73, p.bass); cc(74, p.attack); cc(75, p.release);
        cc(76, p.ens); cc(77, p.rate); cc(78, p.depth);
    }

    void cc(int c, int v) {
        v &= 0x7F;
        switch (c) {
        case 7: volume_ = v; break;
        case 10: pan_ = v; break;                // pan: 64 centro, il lato opposto si abbassa
        case 64: pedal_ = v >= 64; if (!pedal_) releaseHeld(); break;
        case 70: mix_[0] = v / 127.f; break;
        case 71: mix_[1] = v / 127.f; break;
        case 72: mix_[2] = v / 127.f; break;
        case 73: mix_[3] = v / 127.f; break;
        case 74: attack_ = v; envCoefs(); break;
        case 75: release_ = v; envCoefs(); break;
        case 76: ens_ = v >= 64; break;
        case 77: rate_ = v; lfoRates(); break;
        case 78: depth_ = v / 127.f; break;
        case 120: case 123: allOff(); break;
        }
    }

    void noteOn(int note, int vel) {
        if (vel == 0) { noteOff(note); return; }
        Voice *v = nullptr;
        for (auto &x : voices_) if (x.active && x.note == note) { v = &x; break; }   // stessa nota: riparte dall'inviluppo attuale
        if (!v) for (auto &x : voices_) if (!x.active) { v = &x; break; }
        if (!v) {                                                                     // piene: ruba la piu' vecchia
            v = &voices_[0];
            for (auto &x : voices_) if (x.age < v->age) v = &x;
        }
        bool fresh = !v->active || v->note != note;
        v->active = true; v->gate = true; v->held = false; v->note = note;
        v->inc = 440.f * std::exp2((note - 69) / 12.f) / sr_;
        if (fresh) { v->p16 = v->p8 = v->p4 = 0.f; v->env = 0.f; }
        v->age = ++clock_;
    }

    void noteOff(int note) {
        for (auto &x : voices_)
            if (x.active && x.gate && x.note == note) {
                x.gate = false;
                if (pedal_) x.held = true;
            }
    }

    // mono -> due canali
    void render(float *l, float *r, int n) {
        // Senza voci filtri ed ensemble si svuotano in pochi ms: dopo un attimo di silenzio non si calcola piu' nulla.
        bool playing = false;
        for (const auto &v : voices_) if (v.active) { playing = true; break; }
        if (playing) quiet_ = 0;
        else if (quiet_ >= int(kHold * sr_)) {
            memset(l, 0, n * sizeof(float));
            memset(r, 0, n * sizeof(float));
            return;
        }
        const float master = std::pow(volume_ / 127.f, 1.5f) * 0.5f;
        const float tl = std::min(1.f, 2.f * (1.f - pan_ / 127.f)), tr = std::min(1.f, 2.f * (pan_ / 127.f));
        for (int i = 0; i < n; i++) {
            float b16 = 0.f, b8 = 0.f, b4 = 0.f;
            for (auto &v : voices_) {
                if (!v.active) continue;
                if (v.gate || v.held) v.env += (1.f - v.env) * ca_;
                else { v.env -= v.env * cr_; if (v.env < 1e-4f) { v.active = false; continue; } }
                const float e = v.env * v.env;
                float a;
                v.p16 += v.inc * .5f; if (v.p16 >= 1.f) v.p16 -= 1.f;
                a = 2.f * v.p16 - 1.f - polyblep(v.p16, v.inc * .5f); b16 += a * e;
                v.p8 += v.inc;        if (v.p8 >= 1.f) v.p8 -= 1.f;
                a = 2.f * v.p8 - 1.f - polyblep(v.p8, v.inc); b8 += a * e;
                float i4 = v.inc * 2.f;
                v.p4 += i4;           if (v.p4 >= 1.f) v.p4 -= 1.f;
                a = 2.f * v.p4 - 1.f - polyblep(v.p4, i4); b4 += a * e;
            }
            // registri: filtri a un polo sui tre bus
            float violin = (b8 - f8hp_.lp(b8)) + .6f * (b4 - f4hp_.lp(b4));            // saw brillanti, senza il basso
            float viola  = f8bp_hi_.lp(b8) - f8bp_lo_.lp(b8) + .35f * f4lp_.lp(b4);      // banda media
            float cello  = f8cello_.lp(b8) + .5f * f16cello_.lp(b16);                    // caldo
            float bass   = f16bass_.lp(b16) + .5f * f8bass_.lp(b8);                      // profondo
            float dry = violin * mix_[0] + viola * mix_[1] * 1.6f + cello * mix_[2] * 1.3f + bass * mix_[3] * 1.6f;
            dry *= .18f;

            float oL = dry, oR = dry;
            if (ens_) {
                delay_[wp_] = dry;
                if ((lfoCount_++ & 15) == 0) {   // LFO ogni 16 campioni, il ritardo scivola linearmente nel mezzo
                    for (int k = 0; k < 3; k++) {
                        float lfo = .65f * std::sin(ph_[0] + k * 2.0944f) + .35f * std::sin(ph_[1] + k * 2.0944f);
                        float target = (kBase + kSwing * depth_ * lfo) * sr_;
                        dstep_[k] = (target - dcur_[k]) * (1.f / 16.f);
                    }
                    ph_[0] += w_[0] * 16.f; if (ph_[0] > 2 * kPi) ph_[0] -= 2 * kPi;
                    ph_[1] += w_[1] * 16.f; if (ph_[1] > 2 * kPi) ph_[1] -= 2 * kPi;
                }
                float t[3];
                for (int k = 0; k < 3; k++) {
                    dcur_[k] += dstep_[k];
                    float rp = (float)wp_ - dcur_[k];
                    if (rp < 0.f) rp += kDelayLen;
                    int i0 = (int)rp; float fr = rp - i0;
                    float s0 = delay_[i0 & (kDelayLen - 1)], s1 = delay_[(i0 + 1) & (kDelayLen - 1)];
                    t[k] = s0 + fr * (s1 - s0);
                }
                wp_ = (wp_ + 1) & (kDelayLen - 1);
                float wetL = t[0] + .7f * t[1], wetR = t[2] + .7f * t[1];
                float w = .55f * (.4f + .6f * depth_);
                oL = dry * (1.f - .45f * w) + wetL * w * 1.1f;
                oR = dry * (1.f - .45f * w) + wetR * w * 1.1f;
            }
            panL_ += (tl - panL_) * .002f; panR_ += (tr - panR_) * .002f;
            l[i] = soft(oL * master) * panL_;
            r[i] = soft(oR * master) * panR_;
        }
        if (!playing) {
            float peak = 0.f;
            for (int i = 0; i < n; i++) peak = std::fmax(peak, std::fmax(std::fabs(l[i]), std::fabs(r[i])));
            quiet_ = peak <= 1e-6f ? quiet_ + n : 0;                    // -120 dBFS
        }
    }

private:
    static constexpr float kBase = .0065f;   // ritardo medio dell'ensemble (s)
    static constexpr float kSwing = .0030f;  // escursione massima (s)
    static constexpr float kHold = .1f;      // silenzio prima di fermarsi (s): molto piu' del ritardo dell'ensemble
    int quiet_ = 0;                          // campioni muti di fila senza voci

    static inline float soft(float x) {      // limitatore morbido, razionale (niente tanh)
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    void filt() {
        f8hp_.setFreq(450, sr_); f4hp_.setFreq(900, sr_);
        f8bp_hi_.setFreq(2200, sr_); f8bp_lo_.setFreq(350, sr_); f4lp_.setFreq(1500, sr_);
        f8cello_.setFreq(900, sr_); f16cello_.setFreq(500, sr_);
        f16bass_.setFreq(330, sr_); f8bass_.setFreq(260, sr_);
    }
    void envCoefs() {   // attacco 5 ms..1.5 s, rilascio 30 ms..3 s (costante di tempo = tempo / 4)
        float ta = .005f * std::pow(300.f, attack_ / 127.f), tr = .03f * std::pow(100.f, release_ / 127.f);
        ca_ = 1.f - std::exp(-4.f / (ta * sr_));
        cr_ = 1.f - std::exp(-4.f / (tr * sr_));
    }
    void lfoRates() {   // 0.3..1.3x: lento ~0.55 Hz, veloce ~6.1 Hz al centro
        float k = .3f + 1.0f * rate_ / 127.f;
        w_[0] = 2.f * kPi * .55f * k / sr_;
        w_[1] = 2.f * kPi * 6.1f * k / sr_;
    }
    void releaseHeld() { for (auto &x : voices_) if (x.held) x.held = false; }
    void allOff() { for (auto &x : voices_) { x.gate = false; x.held = false; } }

    float sr_ = 48000.f;
    Voice voices_[kVoices];
    uint32_t clock_ = 0;
    int pan_ = 64;
    float panL_ = 1.f, panR_ = 1.f;
    int volume_ = 100, attack_ = 40, release_ = 50, rate_ = 64;
    bool pedal_ = false, ens_ = true;
    float depth_ = .6f, mix_[4] = {1.f, 0.f, 0.f, 0.f};
    float ca_ = .001f, cr_ = .001f;
    OnePole f8hp_, f4hp_, f8bp_hi_, f8bp_lo_, f4lp_, f8cello_, f16cello_, f16bass_, f8bass_;
    float delay_[kDelayLen];
    int wp_ = 0;
    float ph_[2] = {0.f, 0.f}, w_[2] = {0.f, 0.f};
    float dcur_[3] = {300.f, 300.f, 300.f}, dstep_[3] = {0.f, 0.f, 0.f};
    unsigned lfoCount_ = 0;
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

Solina g_synth;

}  // namespace

#ifdef SOLINA_OFFLINE
// Prova senza JACK: suona un accordo e scrive un WAV mono a 16 bit; stampa picco, NaN e tempo di calcolo.
//   g++ -O2 -DSOLINA_OFFLINE solinad.cpp -o solina_test && ./solina_test out.wav [programma]
#include <chrono>
int main(int argc, char **argv) {
    const int sr = 48000, secs = 6;
    flushDenormals();
    g_synth.init((float)sr);
    if (argc > 2) g_synth.setProgram(atoi(argv[2]));
    std::vector<float> L, R;
    const int block = 128;
    float bl[block], br[block];
    int notes[] = {48, 55, 60, 64, 67, 72, 76, 79};
    double busy = 0; float peak = 0; bool bad = false;
    for (int b = 0; b < sr * secs / block; b++) {
        if (b == 0) for (int n : notes) g_synth.noteOn(n, 100);
        if (b == sr * 4 / block) for (int n : notes) g_synth.noteOff(n);
        auto t0 = std::chrono::steady_clock::now();
        g_synth.render(bl, br, block);
        busy += std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        for (int i = 0; i < block; i++) {
            if (!std::isfinite(bl[i]) || !std::isfinite(br[i])) bad = true;
            peak = std::fmax(peak, std::fmax(std::fabs(bl[i]), std::fabs(br[i])));
            L.push_back(bl[i]); R.push_back(br[i]);
        }
    }
    FILE *f = fopen(argv[1], "wb");
    uint32_t n = L.size() * 4, v32; uint16_t v16;
    fwrite("RIFF", 1, 4, f); v32 = 36 + n; fwrite(&v32, 4, 1, f); fwrite("WAVEfmt ", 1, 8, f);
    v32 = 16; fwrite(&v32, 4, 1, f); v16 = 1; fwrite(&v16, 2, 1, f); v16 = 2; fwrite(&v16, 2, 1, f);
    v32 = sr; fwrite(&v32, 4, 1, f); v32 = sr * 4; fwrite(&v32, 4, 1, f); v16 = 4; fwrite(&v16, 2, 1, f);
    v16 = 16; fwrite(&v16, 2, 1, f); fwrite("data", 1, 4, f); fwrite(&n, 4, 1, f);
    for (size_t i = 0; i < L.size(); i++) {
        int16_t s[2] = {(int16_t)(L[i] * 32000), (int16_t)(R[i] * 32000)};
        fwrite(s, 2, 2, f);
    }
    fclose(f);
    printf("picco %.3f, NaN/inf: %s, CPU: %.2f%% di un core (8 note, ensemble)\n", peak, bad ? "SI" : "no", 100.0 * busy / secs);
    return bad ? 1 : 0;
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
    std::string name = "Solina", connect;
    int program = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--program" && i + 1 < argc) program = atoi(argv[++i]);
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else { fprintf(stderr, "uso: solinad [--client NOME] [--program 0-4] [--jack-connect SX,DX]\n"); return 2; }
    }

    g_client = jack_client_open(name.c_str(), JackNoStartServer, nullptr);
    if (!g_client) { fprintf(stderr, "solinad: JACK non raggiungibile\n"); return 1; }
    g_out[0] = jack_port_register(g_client, "out_l", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_r", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);

    if (snd_seq_open(&g_seq, "default", SND_SEQ_OPEN_INPUT, SND_SEQ_NONBLOCK) < 0) {
        fprintf(stderr, "solinad: ALSA seq non disponibile\n"); return 1;
    }
    snd_seq_set_client_name(g_seq, name.c_str());
    if (snd_seq_create_simple_port(g_seq, name.c_str(), SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
                                   SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION) < 0) {
        fprintf(stderr, "solinad: porta ALSA non creata\n"); return 1;
    }

    g_synth.init((float)jack_get_sample_rate(g_client));
    if (program > 0 && program < 5) g_synth.setProgram(program);

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "solinad: attivazione JACK fallita\n"); return 1; }

    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "solinad: pronto (%s, %u Hz)\n", name.c_str(), jack_get_sample_rate(g_client));

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    while (g_run) usleep(200000);
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
#endif
