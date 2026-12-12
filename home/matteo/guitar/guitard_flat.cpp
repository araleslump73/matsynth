// guitard_flat: copia congelata della classica di prima (commit 4e56f82), "flat" = senza tocchi (il CC82 non fa
// nulla). Si tiene solo per il confronto con guitard.cpp, che ha il tocco polpastrello/unghia/plettro e la
// dinamica col timbro: stesse porte e stesso nome "Classica", stessi CC, si avvia al suo posto (vedi startfluid.sh).
// Non e' coperta dai test di allineamento (guitard.cpp lo e'): non va modificata.
//
// guitard: chitarra classica o elettrica per MatSynth. Client JACK stereo + porta MIDI ALSA.
// DSP proprio, pensato per il Pi Zero 2 W: nessuna dipendenza oltre JACK e ALSA, nessun campione, nessuna allocazione
// nel callback. Lo stesso programma fa i due strumenti, avviati come due processi separati:
//
//   guitard --model classical|electric [--client NOME] [--program N] [--jack-connect SX,DX]
//
// Come funziona: 6 corde = 6 voci (accordatura standard E2 A2 D3 G3 B3 E4). Ogni corda e' un anello Karplus-Strong
// esteso: linea di ritardo con interpolazione allpass (intonazione fine e bending), filtro di perdita a un polo,
// allpass di dispersione per le corde in acciaio. L'uscita e' il valore scritto nell'anello, quindi l'attacco si
// sente subito. Classica: sintesi "commuted", l'eccitazione contiene la risposta della cassa (modi smorzati generati
// all'avvio). Elettrica: pettine del pickup (manico/entrambi/ponte), tono, drive asimmetrico sovracampionato 2x,
// cabinet a 4 biquad. Costo: poche decine di operazioni per corda sonante e per campione, piu' una cifra fissa.
//
// MIDI (qualsiasi canale): note, CC7 volume, CC1 palm mute dal vivo (si somma al palm mute del pannello), CC64
// sustain, pitch bend, Program Change (preset). Controlli 0-127 (MatSynth concede alle parti CC7 e CC1, gli altri li
// manda il pannello, vedi guitar_params.py):
//   classica:  CC70 brillantezza, CC71 posizione del pizzico, CC72 cassa, CC73 durata, CC74 strum, CC75 velocita'
//              strum, CC76 legato, CC77 rumori, CC78 armonici, CC79 escursione bend, CC81 palm mute
//   elettrica: CC70 pickup, CC71 tono, CC72 drive, CC73 durata, CC74 strum, CC75 velocita' strum, CC76 legato,
//              CC77 rumori, CC78 armonici, CC79 escursione bend, CC80 cabinet, CC81 palm mute
// A fasce: strum (0-31 spento, 32-63 giu', 64-95 alternato, 96-127 su), pickup (0-42 manico, 43-85 entrambi,
// 86-127 ponte), bend (0-42: 2, 43-85: 5, 86-127: 12 semitoni), armonici e cabinet (da 64 acceso).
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

enum Model { kClassical = 0, kElectric = 1 };

// Comandi e preset: stesso ordine e stessi numeri di guitar_params.py (lo controlla tests/test_guitar_params.py).
// GUITAR-CC-CLASSICAL
constexpr int kCcClassical[] = {70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 81};
// GUITAR-CC-ELECTRIC
constexpr int kCcElectric[] = {70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81};
// GUITAR-PRESETS-CLASSICAL (bright, pluck, body, decay, strum, strum_speed, legato, noise, harmonics, bend_range, palm)
constexpr uint8_t kPresetsClassical[][11] = {
    {64, 64, 90, 70, 0, 50, 0, 50, 0, 0, 0},        // Nylon
    {30, 100, 110, 60, 0, 50, 0, 40, 0, 0, 0},      // Nylon scuro
    {110, 30, 80, 55, 80, 90, 0, 80, 0, 0, 0},      // Flamenco
    {70, 70, 90, 90, 0, 50, 20, 40, 0, 0, 0},       // Arpeggio
    {80, 64, 90, 100, 0, 50, 0, 30, 127, 0, 0},     // Armonici
};
// GUITAR-PRESETS-ELECTRIC (pickup, tone, drive, decay, strum, strum_speed, legato, noise, harmonics, bend_range,
// cabinet, palm)
constexpr uint8_t kPresetsElectric[][12] = {
    {64, 80, 0, 70, 0, 60, 0, 40, 0, 0, 127, 0},       // Clean
    {110, 85, 60, 75, 0, 60, 0, 40, 0, 0, 127, 0},     // Crunch
    {110, 75, 105, 100, 0, 60, 30, 30, 0, 64, 127, 0}, // Lead
    {110, 70, 80, 70, 0, 60, 0, 50, 0, 0, 127, 90},    // Palm mute
    {20, 40, 0, 65, 0, 60, 25, 30, 0, 0, 127, 0},      // Jazz
    {110, 100, 0, 45, 100, 110, 0, 60, 0, 0, 127, 20}, // Funk
};
constexpr int kNumClassical = sizeof kPresetsClassical / sizeof kPresetsClassical[0];
constexpr int kNumElectric = sizeof kPresetsElectric / sizeof kPresetsElectric[0];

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
    void lowpass(float f, float q, float sr) {
        float w = 2 * kPi * f / sr, c = std::cos(w), al = std::sin(w) / (2 * q);
        set((1 - c) / 2, 1 - c, (1 - c) / 2, 1 + al, -2 * c, 1 - al);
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
// ritardo di fase dell'allpass (c + z^-1)/(1 + c z^-1)
inline float apDelay(float c, float w) {
    float ph = std::atan2(-std::sin(w), c + std::cos(w)) - std::atan2(-c * std::sin(w), 1.f + c * std::cos(w));
    return -ph / w;
}

struct Voice {
    float buf[kBufLen];
    int wp = 0, N = 100;
    float apc = 0, apx = 0, apy = 0;         // allpass d'interpolazione
    float lp = 0, la = .5f;                  // filtro di perdita
    float g = .99f, gT = .99f;               // guadagno dell'anello (attuale, obiettivo)
    float dx = 0, dy = 0;                    // allpass di dispersione
    // eccitazione
    int excN = 1 << 30, excLen = 0, excP = 0;
    float excCg = 0, excEa = .5f, excEl = 0, excGain = 0, excSrcAmt = 0, excImp = 1, excNoiseAmt = 0;
    int excHalf = 0;   // campioni di rumore nell'eccitazione
    // rumore (plettro, rilascio, slide)
    float nEnv = 0, nDec = 0, nLp1 = 0, nLp2 = 0, nSus = 0;
    // re-pluck: smorza l'energia vecchia durante il primo periodo
    int rpCount = 0; float rpMul = 1.f;
    // stato
    bool active = false, gate = false, held = false, offPending = false;
    int note = -1;                // nota suonante (quella che spegne il note-off)
    int k = 1;                    // armonico (1 = fondamentale, 2 = armonico al 12° tasto)
    float pitch = 40, pitchT = 40, glideStep = 0;   // nota della corda (semitoni, con glide)
    int vel = 0;
    uint32_t age = 0;
    uint64_t onTime = 0;
    float peak = 0;
    int quietChunks = 0;
    bool dirty = true;            // ricalcolare N/apc/pickup
    int dN = 0, dB = 0;           // ritardi dei pickup manico/ponte
};

class Guitar {
public:
    void init(Model m, float sr) {
        model_ = m; sr_ = sr;
        // tabelle: cassa (classica) e rumore (elettrica), calcolate una volta
        bodyLen_ = std::min((int)(0.09f * sr_), (int)body_.size());
        uint32_t s = 22222u;
        for (int i = 0; i < kBufLen; i++) noise_[i] = rnd(s);
        static const float modes[][3] = {   // Hz, costante di tempo (s), ampiezza: cassa di una classica
            {100, .030f, 1.0f}, {205, .022f, .7f}, {245, .018f, .45f}, {400, .012f, .4f},
            {530, .010f, .3f}, {780, .008f, .25f}, {1100, .006f, .2f}, {1600, .004f, .15f}};
        float e = 0;
        for (int i = 0; i < bodyLen_; i++) {
            float t = i / sr_, v = 0;
            for (auto &md : modes) v += md[2] * std::exp(-t / md[1]) * std::sin(2 * kPi * md[0] * t);
            v += .5f * noise_[i & kBufMask] * std::exp(-t / .004f);
            body_[i] = v; e += v * v;
        }
        float norm = 1.f / std::sqrt(e / 40.f);   // energia della cassa ~ quella dell'impulso del pizzico
        for (int i = 0; i < bodyLen_; i++) body_[i] *= norm;
        // rumore: banda 1.5-6 kHz
        nC1_ = 1 - std::exp(-2 * kPi * 6000 / sr_);
        nC2_ = 1 - std::exp(-2 * kPi * 1500 / sr_);
        dcR_ = 1 - 2 * kPi * 20 / sr_;
        cabHp_.highpass(80, .707f, sr_); cabLow_.peak(120, .8f, 4, sr_); cabMid_.peak(2000, 1.f, -6, sr_);
        cabLp_.lowpass(5000, .707f, sr_); plainHp_.highpass(60, .707f, sr_);
        for (auto &v : v_) memset(v.buf, 0, sizeof v.buf);
        memset(val_, 0, sizeof val_);
        volume_ = 100;
        setProgram(0);
    }

    void setProgram(int n) {
        if (model_ == kClassical) {
            if (n < 0 || n >= kNumClassical) return;
            for (int i = 0; i < 11; i++) cc(kCcClassical[i], kPresetsClassical[n][i]);
        } else {
            if (n < 0 || n >= kNumElectric) return;
            for (int i = 0; i < 12; i++) cc(kCcElectric[i], kPresetsElectric[n][i]);
        }
    }

    void cc(int c, int v) {
        v &= 0x7F;
        switch (c) {
        case 1: liveMute_ = v / 127.f; markAll(); return;
        case 7: volume_ = v; return;
        case 64: pedal_ = v >= 64; if (!pedal_) releaseHeld(); return;
        case 120: case 123: allOff(); return;
        }
        if (c < 70 || c > 81) return;
        val_[c] = (uint8_t)v;
        if (c == 71 && model_ == kElectric) toneA_ = 1 - std::exp(-2 * kPi * (1200 + 12000 * sq(v / 127.f)) / sr_);
        markAll();
    }

    void pitchBend(int v) {   // -8192..8191
        bend_ = v / 8192.f * bendRange();
        markAll();
    }

    void noteOn(int note, int vel) {
        if (vel == 0) { noteOff(note); return; }
        if (strumMode() != 0) {
            if (!collecting_) { collecting_ = true; collectEnd_ = t_ + (uint64_t)(0.008f * sr_); nPend_ = 0; }
            if (nPend_ < kMaxQueue) { pend_[nPend_][0] = note; pend_[nPend_][1] = vel; nPend_++; }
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
        const float master = std::pow(volume_ / 127.f, 1.5f) * outGain();
        for (int i0 = 0; i0 < n; i0 += kChunk) {
            int m = std::min(kChunk, n - i0);
            control();
            float mono[kChunk];
            for (int i = 0; i < m; i++) mono[i] = 0;
            for (auto &v : v_) if (v.active) voice(v, mono, m);
            for (int i = 0; i < m; i++) {
                float x = mono[i];
                float y = x - dcX_ + dcR_ * dcY_; dcX_ = x; dcY_ = y; x = y;   // DC fuori (il loop la conserva)
                if (model_ == kElectric) x = amp(x);
                x = soft(x * master);
                l[i0 + i] = x; r[i0 + i] = x;
            }
            t_ += m;
        }
    }

    int activeVoices() const { int c = 0; for (auto &v : v_) c += v.active; return c; }

private:
    static inline float sq(float x) { return x * x; }
    static inline float rnd(uint32_t &s) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return (int32_t)s * (1.f / 2147483648.f); }
    static inline float soft(float x) {      // limitatore morbido, razionale
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    float outGain() const { return model_ == kClassical ? .65f : .8f; }
    float p(int c) const { return val_[c] / 127.f; }
    int strumMode() const { int v = val_[74]; return v < 32 ? 0 : v < 64 ? 1 : v < 96 ? 2 : 3; }   // spento/giu'/alt/su
    float bendRange() const { int v = val_[79]; return v < 43 ? 2.f : v < 86 ? 5.f : 12.f; }
    bool harmonics() const { return val_[78] >= 64; }
    float palm() const { return std::max(p(81), liveMute_); }
    int maxFret() const { return model_ == kClassical ? 19 : 22; }
    int fretsOn(int s) const { return s == kStrings - 1 ? 24 : maxFret(); }   // la corda acuta arriva al 24°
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
        bool harm = harmonics();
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

    void pluck(Voice &v, int note, int base, int k, int vel) {
        if (!v.active) {
            memset(v.buf, 0, sizeof v.buf);
            v.apx = v.apy = v.lp = v.dx = v.dy = 0; v.excEl = 0; v.nLp1 = v.nLp2 = 0;
            v.g = v.gT = .99f; v.rpCount = 0; v.rpMul = 1;
        } else {
            v.rpCount = 1;   // fissato sotto, quando N e' noto
        }
        v.active = true; v.gate = true; v.held = false; v.offPending = false;
        v.note = note; v.k = k; v.vel = vel;
        v.pitch = v.pitchT = (float)base; v.glideStep = 0;
        v.age = ++clock_; v.onTime = t_; v.quietChunks = 0; v.peak = 1;
        v.dirty = true;
        params(v);
        if (v.rpCount) { v.rpCount = v.N; v.rpMul = 1; }
        // eccitazione
        const float vk = std::pow(vel / 127.f, 1.4f), pm = palm();
        float fc;
        int s = (int)(&v - v_);
        if (model_ == kClassical) {
            fc = (250 + 7500 * (.25f + .75f * p(70)) * vk) * (1 - .65f * pm);
            float beta = .06f + .24f * p(71);
            v.excP = std::max(1, (int)(beta * v.N));
            v.excCg = .9f;
            v.excSrcAmt = .3f + 1.2f * p(72);
            v.excImp = 1; v.excNoiseAmt = 0; v.excHalf = 0;
            v.excLen = bodyLen_ + v.excP + 32;
        } else {
            fc = (900 + 9000 * vk) * (1 - .85f * pm);
            v.excP = std::max(1, (int)((.1f + .02f * s) * v.N));   // posizione del plettro
            v.excCg = .85f;
            v.excSrcAmt = 0; v.excImp = .3f; v.excNoiseAmt = 1;   // un periodo di rumore: KS classico
            v.excHalf = v.N;
            v.excLen = v.excHalf + v.excP + 32;
        }
        if (k == 2) { v.excP = std::max(1, v.N / 2); v.excCg = -1.f; fc = std::max(fc, 3000.f); }   // dito sul nodo
        v.excEa = 1 - std::exp(-2 * kPi * std::min(fc, .45f * sr_) / sr_);
        v.excGain = (.25f + .75f * vk) * (k == 2 ? (model_ == kClassical ? 2.5f : 1.3f) : 1.f);
        v.excN = 0; v.excEl = 0;
        // rumore del plettro/unghia
        float nl = p(77) * vk * (model_ == kClassical ? .12f : .05f);
        v.nEnv = std::max(v.nEnv, nl); v.nDec = std::exp(-1.f / (.003f * sr_)); v.nSus = 0;
    }

    void legato(Voice &v, int note, int base, int vel, int leg) {
        float ms = (leg - 1) / 126.f * 300.f;
        v.note = note; v.pitchT = (float)base; v.age = ++clock_; v.onTime = t_;
        if (ms < 8.f) {   // hammer-on / pull-off: salto immediato e una piccola eccitazione
            v.pitch = (float)base; v.glideStep = 0; v.dirty = true; params(v);
            float vk = std::pow(vel / 127.f, 1.4f);
            v.excP = 1; v.excCg = 0; v.excSrcAmt = 0; v.excImp = 0; v.excNoiseAmt = 1; v.excHalf = v.N / 2;
            v.excLen = v.excHalf + 32;
            v.excEa = 1 - std::exp(-2 * kPi * 2500 / sr_); v.excGain = .3f + .3f * vk; v.excN = 0; v.excEl = 0;
        } else {          // slide: la corda scivola, con un fruscio di dito sulla classica
            v.glideStep = (base - v.pitch) / std::max(1.f, ms * .001f * sr_ / kChunk);
            if (model_ == kClassical) v.nSus = p(77) * .02f;
        }
    }

    void release(Voice &v) {
        if (pedal_) { v.held = true; v.gate = false; return; }
        v.gate = false; v.dirty = true;
        // rumore di rilascio (dito che smorza, a volte)
        if (p(77) > 0 && (rnd(seed_) > .2f)) {
            v.nEnv = std::max(v.nEnv, p(77) * .025f); v.nDec = std::exp(-1.f / (.008f * sr_));
        }
        v.nSus = 0;
    }

    // N, interpolazione, perdita, guadagno obiettivo, pickup
    void params(Voice &v) {
        if (!v.dirty) return;
        v.dirty = false;
        const float pm = palm(), f0 = 440.f * std::exp2((v.pitch - 69) / 12.f);   // fondamentale della corda
        const bool ringing = v.gate || v.held;
        float t60, la;
        if (model_ == kClassical) {
            t60 = (2.f + 8.f * p(73)) * std::pow(82.4f / f0, .55f);
            la = .42f + .40f * p(70) + .05f * std::log2(f0 / 82.4f);
        } else {
            t60 = (3.f + 10.f * p(73)) * std::pow(82.4f / f0, .5f);
            la = .78f + .04f * std::log2(f0 / 82.4f);
        }
        t60 = std::max(t60, .35f);
        if (v.k == 2) { la += .15f; t60 *= 1.2f; }
        if (pm > 0) { t60 *= 1 - .95f * pm; la *= 1 - .45f * pm; }
        if (!ringing) { t60 = std::min(t60, model_ == kClassical ? .12f : .08f); la *= .6f; }
        la = clampf(la, .2f, .97f);
        v.la = la;
        v.gT = std::pow(10.f, -3.f / (std::max(t60, .03f) * f0));
        // ritardo dell'anello: la frequenza suonata (fondamentale * k) cade esattamente su un modo dell'anello
        const float ft = f0 * v.k * std::exp2(bend_ / 12.f), w = 2 * kPi * ft / sr_;
        float P = v.k * sr_ / ft - lpDelay(la, w);
        if (model_ == kElectric) P -= apDelay(kDisp, w);
        P = clampf(P, 4.f, kBufLen - 8.f);
        int N = (int)(P - .5f);
        float d = P - N;
        float c = (1 - d) / (1 + d);
        d += d - apDelay(c, w);                       // un passo di correzione: ritardo vero dell'allpass a w
        c = (1 - d) / (1 + d);
        v.N = N; v.apc = c;
        if (model_ == kElectric) {
            const float loop = v.k * sr_ / ft;          // andata e ritorno della corda, in campioni
            const float len = std::exp2(-(v.pitch - kOpen[(int)(&v - v_)]) / 12.f);   // parte vibrante
            v.dN = std::max(1, (int)(std::min(.24f / len, .5f) * loop));
            v.dB = std::max(1, (int)(std::min(.065f / len, .5f) * loop));
        }
    }

    // comandi lenti, ogni kChunk campioni
    void control() {
        // strum: chiuso il gruppo, le note partono ordinate e sfalsate
        if (collecting_ && t_ >= collectEnd_) {
            collecting_ = false;
            int mode = strumMode(), cnt = nPend_;
            for (int i = 1; i < cnt; i++)   // per altezza (insertion sort: al massimo 16)
                for (int j = i; j > 0 && pend_[j][0] < pend_[j - 1][0]; j--) std::swap(pend_[j], pend_[j - 1]);
            if (t_ - lastStrum_ > (uint64_t)sr_) downNext_ = true;
            bool down = mode == 1 ? true : mode == 3 ? false : downNext_;
            downNext_ = !down; lastStrum_ = t_;
            const float spacing = (.004f + .036f * (1 - p(75))) * sr_;
            for (int i = 0; i < cnt && nQueue_ < kMaxQueue; i++) {
                int *e = pend_[down ? i : cnt - 1 - i];
                queue_[nQueue_++] = {e[0], std::max(1, (int)(e[1] * (1 - .04f * i))), t_ + (uint64_t)(i * spacing), e[2] != 0};
            }
            for (int i = 0; i < kMaxQueue; i++) pend_[i][2] = 0;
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
                    v.pitch = v.pitchT; v.glideStep = 0; v.nSus = 0;
                }
                v.dirty = true;
            }
            params(v);
            v.g += (v.gT - v.g) * .35f;
            if (v.excN >= v.excLen && v.peak < 2e-5f) { if (++v.quietChunks > 8) v.active = false; }
            else v.quietChunks = 0;
            v.peak = 0;
        }
    }

    void voice(Voice &v, float *out, int m) {
        const bool slow = v.excN < v.excLen || v.rpCount > 0;   // attacco o re-pluck in corso: raro
        if (model_ == kClassical) { if (slow) loop<false, 0, true>(v, out, m); else loop<false, 0, false>(v, out, m); }
        else {
            const int pk = val_[70] < 43 ? 0 : val_[70] < 86 ? 1 : 2;
            if (pk == 0) { if (slow) loop<true, 0, true>(v, out, m); else loop<true, 0, false>(v, out, m); }
            else if (pk == 1) { if (slow) loop<true, 1, true>(v, out, m); else loop<true, 1, false>(v, out, m); }
            else { if (slow) loop<true, 2, true>(v, out, m); else loop<true, 2, false>(v, out, m); }
        }
        if (v.nEnv > 1e-5f || v.nSus > 0) {      // rumore: a parte, solo quando c'e'
            float nEnv = v.nEnv, l1 = v.nLp1, l2 = v.nLp2;
            for (int i = 0; i < m; i++) {
                float w = rnd(seed_) * (nEnv + v.nSus);
                nEnv *= v.nDec;
                l1 += nC1_ * (w - l1); l2 += nC2_ * (l1 - l2);
                out[i] += l1 - l2;
            }
            v.nEnv = nEnv; v.nLp1 = l1; v.nLp2 = l2;
        }
    }

    // Il ciclo della corda. Lo stato sta in variabili locali (le scritture in buf/out non costringono a rileggerlo),
    // e modello, pickup e attacco sono parametri del template: nessun ramo per campione.
    template <bool EL, int PK, bool SLOW>
    void loop(Voice &v, float *out, int m) {
        float *const buf = v.buf;
        const int N = v.N, dN = v.dN, dB = v.dB;
        const float apc = v.apc, la = v.la, g = v.g;
        int wp = v.wp;
        float apx = v.apx, apy = v.apy, lp = v.lp, dx = v.dx, dy = v.dy, pkPeak = v.peak;
        for (int i = 0; i < m; i++) {
            float x = buf[(wp - N) & kBufMask];
            float ap = apc * (x - apy) + apx; apx = x; apy = ap;
            lp += la * (ap - lp);
            float fb = lp * g;
            if (EL) { float d = kDisp * (fb - dy) + dx; dx = fb; dy = d; fb = d; }
            if (SLOW) {
                if (v.rpCount > 0) {
                    v.rpMul = std::max(.15f, v.rpMul * .96f); fb *= v.rpMul;
                    if (--v.rpCount == 0) v.rpMul = 1;
                }
                if (v.excN < v.excLen) {
                    int n = v.excN++;
                    float s = src(v, n);
                    if (n >= v.excP) s -= v.excCg * src(v, n - v.excP);
                    v.excEl += v.excEa * (s - v.excEl);
                    fb += v.excEl * v.excGain;
                }
            }
            buf[wp] = fb;
            float o = fb;
            if (EL) {
                if (PK == 0) o = fb - buf[(wp - dN) & kBufMask];
                else if (PK == 1) o = fb - .5f * (buf[(wp - dN) & kBufMask] + buf[(wp - dB) & kBufMask]);
                else o = 1.7f * (fb - buf[(wp - dB) & kBufMask]);
            }
            wp = (wp + 1) & kBufMask;
            float a = std::fabs(fb); pkPeak = a > pkPeak ? a : pkPeak;
            out[i] += o;
        }
        v.wp = wp; v.apx = apx; v.apy = apy; v.lp = lp; v.dx = dx; v.dy = dy; v.peak = pkPeak;
    }

    inline float src(const Voice &v, int n) const {
        float s = n == 0 ? v.excImp : 0.f;
        if (model_ == kClassical && n < bodyLen_) s += v.excSrcAmt * body_[n];
        if (n < v.excHalf) s += v.excNoiseAmt * noise_[n & kBufMask];
        return s;
    }

    // ── elettrica: tono, drive, cabinet ──
    static inline float cubic(float u) {   // clipper cubico morbido, senza divisioni: piatto a +-1 oltre +-1.5
        u = clampf(u, -1.5f, 1.5f);
        return u - (4.f / 27.f) * u * u * u;
    }
    float shape(float u) const { return cubic(u + .25f) - shapeBias_; }   // asimmetrico: armoniche pari
    float amp(float x) {
        tone_ += toneA_ * (x - tone_);
        x = tone_;
        const float d = p(72);
        if (d > 0) {
            const float pre = 1 + 40 * d * d;
            float u = x * pre;
            float mid = .5f * (osPrev_ + u); osPrev_ = u;   // 2x: punto di mezzo lineare
            float s0 = shape(mid), s1 = shape(u);
            float y = .25f * osLast_ + .5f * s0 + .25f * s1; osLast_ = s1;
            x = y * (1.2f / std::sqrt(pre)) * (1 + 1.5f * d);
        }
        if (val_[80] >= 64) x = cabLp_.run(cabMid_.run(cabLow_.run(cabHp_.run(x)))) * 1.3f;
        else x = plainHp_.run(x);
        return x;
    }

    static constexpr float kDisp = -.2f;
    struct Ev { int note, vel; uint64_t due; bool off; };

    Model model_ = kClassical;
    float sr_ = 48000.f;
    Voice v_[kStrings];
    std::vector<float> body_ = std::vector<float>(9000);
    float noise_[kBufLen];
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
    float nC1_ = .5f, nC2_ = .2f, dcR_ = .997f, dcX_ = 0, dcY_ = 0;
    float tone_ = 0, toneA_ = .5f, osPrev_ = 0, osLast_ = 0;
    const float shapeBias_ = .25f - (4.f / 27.f) * .25f * .25f * .25f;   // cubic(.25): niente DC a riposo
    Biquad cabHp_, cabLow_, cabMid_, cabLp_, plainHp_;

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

Model parseModel(const std::string &s, bool &ok) {
    ok = true;
    if (s == "classical") return kClassical;
    if (s == "electric") return kElectric;
    ok = false;
    return kClassical;
}

}  // namespace

#ifdef GUITAR_OFFLINE
// Prova senza JACK.
//   g++ -O2 -DGUITAR_OFFLINE guitard.cpp -o guitar_test
//   ./guitar_test demo  classical|electric out.wav [programma]   scala, strum, bend, palm, legato, armonici
//   ./guitar_test tune  classical|electric                         errore d'intonazione (cent) da E2 a E6
//   ./guitar_test cpu   classical|electric [programma [CC=valore...]]   6 corde tenute: % di un core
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

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "uso: guitar_test demo|tune|cpu classical|electric [...]\n"); return 2; }
    std::string mode = argv[1];
    bool ok; Model model = parseModel(argv[2], ok);
    if (!ok) { fprintf(stderr, "modello sconosciuto\n"); return 2; }
    flushDenormals();
    Runner R;
    g_synth.init(model, (float)R.sr);

    if (mode == "tune") {
        g_synth.cc(80, 0);   // cabinet spento: niente filtri che spostano la stima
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
    if (argc > 3 + (mode == "demo")) g_synth.setProgram(atoi(argv[3 + (mode == "demo")]));
    if (mode == "cpu") {
        for (int i = 5; i < argc; i++) { int c, v; if (sscanf(argv[i], "%d=%d", &c, &v) == 2) g_synth.cc(c, v); }   // es. 80=0
        int chord[] = {40, 47, 52, 56, 59, 64};
        for (int n : chord) g_synth.noteOn(n, 110);
        R.run(4.0);
        printf("6 corde: picco %.3f, NaN: %s, CPU %.2f%% di un core, voci attive alla fine %d\n", R.peak,
               R.bad ? "SI" : "no", 100.0 * R.busy / 4.0, g_synth.activeVoices());
        return R.bad ? 1 : 0;
    }
    if (mode != "demo" || argc < 4) { fprintf(stderr, "modalita' sconosciuta\n"); return 2; }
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
    // legato (hammer-on e slide)
    g_synth.cc(76, 2);
    int lick[] = {57, 59, 60, 62, 64};
    g_synth.noteOn(lick[0], 100); R.run(.25);
    for (int i = 1; i < 5; i++) { g_synth.noteOn(lick[i], 100); g_synth.noteOff(lick[i - 1]); R.run(.25); }
    g_synth.noteOff(64); R.run(.3);
    g_synth.cc(76, 60);
    g_synth.noteOn(60, 100); R.run(.4); g_synth.noteOn(67, 100); g_synth.noteOff(60); R.run(.8); g_synth.noteOff(67);
    g_synth.cc(76, 0); R.run(.4);
    // armonici
    g_synth.cc(78, 127);
    int harm[] = {64, 69, 74, 76};
    for (int n : harm) { g_synth.noteOn(n, 100); R.run(.5); g_synth.noteOff(n); }
    g_synth.cc(78, 0); R.run(1.0);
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
    std::string modelName = "classical", name, connect;
    int program = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--model" && i + 1 < argc) modelName = argv[++i];
        else if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--program" && i + 1 < argc) program = atoi(argv[++i]);
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else {
            fprintf(stderr, "uso: guitard --model classical|electric [--client NOME] [--program N] [--jack-connect SX,DX]\n");
            return 2;
        }
    }
    bool ok;
    Model model = parseModel(modelName, ok);
    if (!ok) { fprintf(stderr, "guitard: modello sconosciuto: %s\n", modelName.c_str()); return 2; }
    if (name.empty()) name = model == kClassical ? "Classica" : "Elettrica";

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

    g_synth.init(model, (float)jack_get_sample_rate(g_client));
    if (program > 0) g_synth.setProgram(program);

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "guitard: attivazione JACK fallita\n"); return 1; }

    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "guitard: pronto (%s, %s, %u Hz)\n", name.c_str(), modelName.c_str(), jack_get_sample_rate(g_client));

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    while (g_run) usleep(200000);
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
#endif
