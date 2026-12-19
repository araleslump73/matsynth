// guitard: chitarra classica per MatSynth. Client JACK stereo + porta MIDI ALSA.
// DSP proprio, pensato per il Pi Zero 2 W: nessuna dipendenza oltre JACK e ALSA, nessun campione, nessuna allocazione
// nel callback. Le chitarre elettriche e acustiche in acciaio di MatSynth vengono dal SoundFont (FluidSynth): qui solo
// la classica, un processo, una traccia.
//
//   guitard [--model classical] [--client NOME] [--program N] [--jack-connect SX,DX]
//
// Come funziona: 6 corde = 6 voci (accordatura standard E2 A2 D3 G3 B3 E4). Ogni corda e' un anello Karplus-Strong
// esteso con due polarizzazioni (verticale e orizzontale, leggermente stonate: il battimento lento delle note vere):
// linea di ritardo con interpolazione allpass (intonazione fine), filtro di perdita a un polo che perde piu' in alto
// delle parziali alte, durata per corda e per tasto (le note premute durano meno delle corde a vuoto), glide di
// intonazione all'attacco (la tensione della corda sale col pizzico forte e rientra in un secondo).
// Eccitazione "commuted" generata a ogni nota dal tocco e dalla forza (asse continuo "b": polpastrello, unghia,
// plettro leggero, plettro forte): impulso di contatto, corpo a bassa frequenza, rumore di sfregamento, pettine
// della posizione del pizzico, un po' di risposta della cassa. Il tocco e la velocity non fanno solo piu' volume ma
// cambiano il timbro: col plettro forte le parziali alte crescono molto piu' del livello totale. L'attacco sale in
// poche decine di ms, come nelle note vere (rampa sull'uscita, non nell'anello). Sull'uscita la cassa vera: tre
// risonatori (aria e tavola). Le costanti dei tocchi (struct Tune) sono tarate sui campioni nylon CC0 di
// Meta-open-sound (spettro dell'attacco, centroide, inviluppo, durate per frequenza, battimenti, glide).
// Durante slide e bending la lettura passa all'interpolazione lineare per campione: nessun salto di stato.
// La classica di prima, senza tocchi, e' congelata in guitard_flat_engine.h: suona col tocco "Nessuno" (CC83).
//
// MIDI (qualsiasi canale): note, CC7 volume, CC1 palm mute dal vivo (si somma al palm mute del pannello), CC64
// sustain, pitch bend, Program Change (preset). Controlli 0-127 (MatSynth concede alle parti CC7 e CC1, gli altri li
// manda il pannello, vedi guitar_params.py):
//   CC70 brillantezza, CC71 posizione del pizzico, CC72 cassa, CC73 durata, CC74 strum, CC75 velocita' strum,
//   CC76 corde reali, CC77 rumori, CC79 escursione bend, CC81 palm mute, CC82 tocco, CC83 tocco "Nessuno",
//   CC85 battimenti (64 = normale, 0 nessuno), CC80 stoppata (da 64: le note dei 100 ms dopo suonano stoppate, la
//   mano sinistra appoggiata: corda cupa che si ferma in ~30 ms, colpo sulla cassa, raschio del plettro; lo manda il
//   Ritmo di strum.py prima di una pennata stoppata)
//   (da 64 in su suona la classica di prima, senza tocchi: guitard_flat_engine.h, stesso processo, cambio al volo)
// A fasce: strum (0-31 spento, 32-63 giu', 64-95 alternato, 96-127 su), bend (0-42: 2, 43-85: 5, 86-127: 12 semitoni),
// tocco (0-42 polpastrello, 43-85 unghia, 86-127 plettro).
// Corde reali (CC76, interruttore, da 64 acceso, iniziale acceso): ogni nota va sulla sua corda e tasto (estensione
// E2..E4+24, la stessa nota ripizzica la sua corda, una corda sola per nota). Spento, le sei voci suonano qualunque nota,
// senza vincoli di corda e di tasto. Legato e armonici non ci sono piu' (gli armonici sono il modello "Armonici" del SoundFont).
// Lo strum (CC74/75) lo fa la classe Classical, prima dei due motori: vale anche per il tocco "Nessuno".
// Dal 2026-12-13 lo strum della Classica lo fa il router (strum.py: a tempo col brano, forma della pennata) e a guitard
// arriva sempre CC74 = 0 (strum.guitard_msg): questo codice resta per le prove offline (guitar_test strum), non suona piu' da solo.
#include <algorithm>
#include <array>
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
constexpr int kExcRing = 1024;           // memoria dell'eccitazione per il pettine della posizione (>= meta' corda a 96 kHz)
constexpr int kTouches = 3;              // polpastrello, unghia, plettro

// Comandi e preset: stesso ordine e stessi numeri di guitar_params.py (lo controlla tests/test_guitar_params.py).
// GUITAR-CC-CLASSICAL
constexpr int kCcClassical[] = {70, 71, 72, 73, 74, 75, 76, 77, 79, 81, 82, 83, 84, 85};
constexpr int kNumCc = sizeof kCcClassical / sizeof kCcClassical[0];
// GUITAR-PRESETS-CLASSICAL (bright, pluck, body, decay, strum, strum_speed, real, noise, bend_range, palm,
// touch, flat, vel_touch, beat)
constexpr uint8_t kPresetsClassical[][kNumCc] = {
    {64, 64, 64, 64, 0, 64, 127, 40, 0, 0, 64, 0, 0, 64},    // Nylon (unghia)
    {35, 90, 90, 60, 0, 64, 127, 25, 0, 0, 20, 0, 0, 64},    // Nylon scuro (polpastrello)
    {100, 30, 60, 50, 80, 83, 127, 60, 0, 0, 64, 0, 0, 64},  // Flamenco
    {70, 70, 70, 85, 0, 64, 127, 30, 0, 0, 64, 0, 0, 64},    // Arpeggio
    {75, 40, 50, 64, 0, 67, 127, 40, 0, 0, 110, 0, 0, 64},   // Plettro
};
constexpr int kNumPresets = sizeof kPresetsClassical / sizeof kPresetsClassical[0];
// Strum: stesse regole del router per le chitarre del SoundFont (home/matteo/matsynth_web/strum.py; lo controlla
// tests/test_strum.py). GUITAR-STRUM: finestra di raccolta (ms), spaziatura minima e massima (ms), calo di velocity per
// nota, pausa (ms) dopo cui l'alternato riparte giu', ritardo (ms) dopo la chiusura entro cui una nota e' una
// ritardataria dello stesso accordo. Spaziatura esponenziale: MIN * (MAX/MIN)^(1 - velocita'/127).
constexpr float kStrumWindowMs = 30, kStrumMinMs = 4, kStrumMaxMs = 160, kStrumVelDrop = .04f, kStrumResetMs = 1000,
                kStrumLateMs = 60;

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

// Una polarizzazione della corda: anello Karplus-Strong con ritardo frazionario (allpass, oppure cubica se si muove).
struct Ring {
    float buf[kBufLen];
    int wp = 0, N = 100;
    float apc = 0, apx = 0, apy = 0;         // allpass d'interpolazione
    float lp = 0;                            // stato del filtro di perdita
    float g = .99f, gT = .99f;               // guadagno dell'anello (attuale, obiettivo)
    float P = 100, Pprev = 100, P0 = 100;    // ritardo voluto (campioni, frazionario) ora, al blocco prima, senza glide
    bool moving = false;                     // ritardo in movimento (slide, bending, glide): lettura cubica
};

// Il tocco ("quanto e' brillante e rumoroso l'attacco") e' un solo asse continuo b: 0 = polpastrello, 1 = plettro leggero,
// 2 = plettro forte. I tre punti di riferimento sono stati tarati sullo spettro dei primi 30 ms di campioni veri di
// nylon (Meta Open Sound, CC0: Vel01Finger, Vel02Pick, Vel03Pick).
struct Anchor {
    float tau;      // larghezza dell'impulso (ms)
    float gN;       // rumore che entra nella corda
    float nMs;      // decadimento di quel rumore (ms)
    float nFc;      // passa-basso del rumore (Hz)
    float fc;       // passa-basso a 2 poli dell'eccitazione (Hz)
    float click;    // rumore diretto sull'uscita (tic dell'unghia, strisciata del plettro)
    float body;     // peso della risposta della cassa nell'eccitazione
    float ra;       // ampiezza iniziale dell'uscita della corda (sale a 1: la corda non parte a pieno volume)
    float rp;       // durata della salita, in periodi della fondamentale
};

// Costanti tarate sui campioni veri (tools/guitar_compare.py, tools/guitar_meta_tune.py e Meta Open Sound); tutte float, in fila: guitar_test le
// puo' cambiare per indice senza ricompilare (variabile GUITAR_TUNE).
struct Tune {
    Anchor anch[4];            // b = -0.5 (molto scuro), 0 polpastrello, 1 plettro leggero, 2 plettro forte
    float touchB[kTouches][2]; // b = touchB[t][0] + touchB[t][1] * velocita'^1.2
    float beat[2];             // probabilita' di battimenti forti: corde basse (Mi, La), le altre
    float glide[2];            // cent di tension modulation: base, in piu' fra b = 1 e 2
    float lvl[3];              // ampiezza = lvl0 + lvl1 * (vel/127)^lvl2
    float t60[kStrings];       // durata (s) della corda a vuoto con "durata" 64
    float fret;                // quanto accorcia la durata un tasto premuto (12° tasto: 1 / (1 + fret))
    float detune;              // scala dei cent di scarto fra le due polarizzazioni (0 = nessun battimento)
    float slope;               // dB/s per kHz di decadimento in piu' delle parziali alte
    float fm[2];               // frequenza (min, max) a cui il passa-basso dell'anello rispetta la pendenza
    float rampMs[2];           // durata (min, max) della salita dell'uscita, in ms
    float tilt[2];             // il passa-basso dell'eccitazione e del rumore scalano con (fondamentale/330 Hz)^-tilt: note gravi piu' aperte
    float slopeTilt;           // la perdita sulle alte frequenze scala con (fondamentale/330 Hz)^slopeTilt: acute piu' veloci, gravi piu' lente
    // stoppata (CC80): T60 massimo (s), perdita alte x, corda x, colpo sulla cassa x, passa-basso dell'eccitazione x,
    // rumore nella corda x, raschio del plettro (livello, ms, passa-alto Hz, passa-basso Hz)
    float dead[10];
};
Tune T = {
    {{2.6f, 0.015f, 4.f, 1200.f, 700.f, 0.f, 3.4f, 0.2f, 1.f},
     {1.0145f, 0.053008f, 6.553f, 5202.2f, 1430.3f, 0.0069565f, 2.536f, 0.184f, 0.857f},
     {0.21193f, 0.045977f, 5.707f, 2437.f, 11637.f, 0.024196f, 1.2928f, 0.0376f, 0.741f},
     {0.08432f, 0.043076f, 16.24f, 4015.8f, 8413.f, 0.064113f, 0.53675f, 0.02f, 2.008f}},
    {{-0.5f, 1.f}, {0.f, 1.f}, {0.12f, 1.8f}},
    {0.15f, 0.1f},
    {3.9f, 4.7f},
    {0.03f, 0.97f, 1.3f},
    {8.7156f, 11.f, 12.938f, 4.0327f, 4.0361f, 5.0435f},
    1.04f, 1.f, 9.486f, {804.2f, 1291.7f}, {3.79f, 18.24f}, {0.596f, 0.1324f}, 0.3324f,
    {0.084f, 8.4f, 0.47f, 0.315f, 0.0735f, 8.f, 0.47f, 16.5f, 80.f, 1078.f}};
constexpr float kOutB = .8f;               // peso in uscita della polarizzazione orizzontale
constexpr float kCentRatio = .0005776f;    // delta ritardo relativo per cent (ln 2 / 1200)
constexpr float kGlEnd = .08f;             // sotto questi cent la tension modulation e' finita

struct Voice {
    Ring r[2];                               // verticale (r[0], quella che irradia di piu') e orizzontale (r[1])
    float la = .9f;                          // filtro di perdita
    float det = 1.f;                         // r[1] ha la frequenza di r[0] * det (battimenti)
    float t60B = 1.f;                        // durata dell'orizzontale rispetto alla verticale
    float shareA = 1.f, shareB = 0.f;        // quota dell'eccitazione nelle due polarizzazioni
    float glc = 0, glcA = 0, glcB = 0, glAmpA = 0, glAmpB = 0;   // tension modulation: cent sopra l'intonazione, due costanti
    // eccitazione: impulso Hann + risposta della cassa + rumore, pettine della posizione, passa-basso a 2 poli
    int excN = 1 << 30, excLen = 0, excP = 0;
    float excCg = 0, excEa = .5f, excEl = 0, excEl2 = 0, excGain = 0, excBody = 0;
    float pw = 1, pg = 0;                    // larghezza (campioni) e ampiezza dell'impulso
    float nzGain = 0, nzEnv = 0, nzDec = 0, nzA = .5f, nzLp = 0;   // rumore dentro la corda
    uint32_t nzSeed = 1;
    float xr[kExcRing];                      // eccitazione grezza, per il pettine
    // rumore diretto sull'uscita (unghia, plettro, rilascio): un burst filtrato passa-banda
    float nEnv = 0, nDec = 0, nLp = 0, nHp = 0, nA = .5f, nB = .1f;
    // smorzamento morbido dell'energia vecchia (re-pluck, hammer-on): 1 - depth*sin(pi*i/len)
    int rpLen = 0, rpI = 0; float rpDepth = 0;
    // salita dell'uscita della corda: 1 - rampE, rampE decade da 1 - ra
    float rampE = 0, rampDec = 0;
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
    bool dead = false;            // nota stoppata (CC80): la mano sinistra appoggiata, suona solo il colpo
    float deadT60 = 0, deadSlope = 1;   // stoppata: quanto la corda ci mette a fermarsi, ogni volta un po' diverso
};

class Guitar {
public:
    void init(float sr) {
        sr_ = sr;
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
        dcR_ = 1 - 2 * kPi * 20 / sr_;
        glDecA_ = std::exp(-kChunk / (.10f * sr_)); glDecB_ = std::exp(-kChunk / (.45f * sr_));
        // cassa sull'uscita: aria, tavola e i suoi modi bassi (dove le nylon vere hanno piu' energia, guitar_compare.py)
        bodyBp_[0].bandpass(140, 1.4f, sr_); bodyBp_[1].bandpass(290, 1.8f, sr_);
        bodyHp_.highpass(115, 1.4f, sr_);   // sotto ~100 Hz la cassa irradia poco
        for (auto &v : v_) { memset(v.r[0].buf, 0, sizeof v.r[0].buf); memset(v.r[1].buf, 0, sizeof v.r[1].buf); }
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
        case 10: pan_ = v; return;                // pan: 64 centro, il lato opposto si abbassa
        case 64: pedal_ = v >= 64; if (!pedal_) releaseHeld(); return;
        case 120: case 123: allOff(); return;
        case 80:   // stoppata: le note dei prossimi 100 ms; 127 mano ben appoggiata, 64 appena appoggiata (piu' corda)
            deadUntil_ = v >= 64 ? t_ + (uint64_t)(kDeadWindowS * sr_) : 0;
            deadLoose_ = v >= 64 ? (127 - v) / 63.f : 0.f;
            return;
        case 86: deadVar_ = .6f + 1.6f * v / 127.f; return;   // quanto cambia una stoppata dall'altra (Umanizza del Ritmo)
        }
        if (c < 70 || c > 85) return;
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
        play(note, vel);
    }
    void noteOnTouch(int note, int vel, int t) { touchOv_ = t; noteOn(note, vel); touchOv_ = -1; }   // tocco della sola nota

    void noteOff(int note) {
        for (auto &v : v_)
            if (v.active && v.gate && v.note == note) release(v);
    }

    void render(float *l, float *r, int n) {
        const float master = std::pow(volume_ / 127.f, 1.5f) * kOutGain;
        const float tl = std::min(1.f, 2.f * (1.f - pan_ / 127.f)), tr = std::min(1.f, 2.f * (pan_ / 127.f));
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
                panL_ += (tl - panL_) * .002f; panR_ += (tr - panR_) * .002f;
                l[i0 + i] = x * panL_; r[i0 + i] = x * panR_;
            }
            t_ += m;
        }
    }

    int activeVoices() const { int c = 0; for (auto &v : v_) c += v.active; return c; }

private:
    static constexpr float kOutGain = 1.84f;   // +7 dB sul .65 di prima (stesso livello della classica di prima), +2,1 dB dopo la taratura sui campioni Meta (12-13)
    static inline float sq(float x) { return x * x; }
    static inline float rnd(uint32_t &s) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return (int32_t)s * (1.f / 2147483648.f); }
    static inline float soft(float x) {      // limitatore morbido, razionale
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    float p(int c) const { return val_[c] / 127.f; }
    float bendRange() const { int v = val_[79]; return v < 43 ? 2.f : v < 86 ? 5.f : 12.f; }
    int touch() const { if (touchOv_ >= 0) return touchOv_; int v = val_[82]; return v < 43 ? 0 : v < 86 ? 1 : 2; }
    int touchOv_ = -1;   // tocco di questa nota (tocco a velocity), -1 = quello del comando 82
    uint64_t deadUntil_ = 0;   // CC80: fino a qui le note sono stoppate (pennata stoppata del Ritmo, strum.py)
    static constexpr float kDeadWindowS = .1f;
    float deadLoose_ = 0;      // CC80 sotto 127: la mano preme meno, le corde suonano un po' di piu'
    float deadVar_ = .6f;      // CC86: ampiezza delle differenze fra una stoppata e l'altra (0,6 .. 2,2)
    float dv(float spread) { return std::max(.15f, 1 + deadVar_ * spread * rnd(seed_)); }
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

    // corda per la nota quando le corde non contano (CC76 spento): la prima voce libera, altrimenti la piu' vecchia
    int pickAny() {
        int best = -1;
        for (int s = 0; s < kStrings; s++) {
            Voice &v = v_[s];
            if (!v.active) return s;
            const bool on = v.gate || v.held;
            if (best < 0 || (!on && (v_[best].gate || v_[best].held)) ||
                (on == (v_[best].gate || v_[best].held) && v.age < v_[best].age)) best = s;
        }
        return best;
    }

    void play(int note, int vel) {
        const bool real = val_[76] >= 64;   // corde reali: ogni nota sulla sua corda e tasto
        int base = note;
        while (base < kOpen[0]) base += 12;
        while (base > kOpen[kStrings - 1] + 24) base -= 12;
        // stessa nota gia' sotto le dita: ripizzica quella corda
        for (auto &v : v_)
            if (v.active && v.note == note && (v.gate || v.held)) { pluck(v, note, base, 1, vel); return; }
        int s = real ? pick(base) : pickAny();
        if (s < 0) return;
        pluck(v_[s], note, base, 1, vel);
    }

    void dip(Voice &v, int len, float depth) { v.rpLen = std::max(1, len); v.rpI = 0; v.rpDepth = depth; }

    // rumore: burst di rumore filtrato (passa-alto hp, passa-basso lp), decadimento `ms`
    void burst(Voice &v, float level, float ms, float hp, float lp) {
        if (level <= v.nEnv) return;
        v.nEnv = level; v.nDec = std::exp(-1.f / (ms * .001f * sr_));
        v.nA = 1 - std::exp(-2 * kPi * std::min(lp, .45f * sr_) / sr_);
        v.nB = 1 - std::exp(-2 * kPi * hp / sr_);
    }

    static inline float uni(uint32_t &s) { return .5f + .5f * rnd(s); }

    // il punto di lavoro del tocco sull'asse b (0 polpastrello, 1 plettro leggero, 2 plettro forte): fra i riferimenti
    // l'interpolazione e' geometrica per le frequenze e le durate, lineare per i guadagni
    static Anchor anchorAt(float b) {
        b = clampf(b, -.5f, 2.3f);
        int i = b < 0 ? 0 : b < 1 ? 1 : 2;
        const float f = (b - (i == 0 ? -.5f : (float)(i - 1))) / (i == 0 ? .5f : 1.f);
        const Anchor &a = T.anch[i], &c = T.anch[i + 1];
        auto geo = [&](float x, float y) { return std::exp((1 - f) * std::log(x) + f * std::log(y)); };
        auto lin = [&](float x, float y) { return std::max(0.f, x + f * (y - x)); };
        return {geo(a.tau, c.tau), lin(a.gN, c.gN), geo(a.nMs, c.nMs), geo(a.nFc, c.nFc), geo(a.fc, c.fc),
                lin(a.click, c.click), lin(a.body, c.body), lin(a.ra, c.ra), lin(a.rp, c.rp)};
    }

    void pluck(Voice &v, int note, int base, int k, int vel) {
        const int si = (int)(&v - v_);
        if (!v.active) {
            for (Ring &r : v.r) {
                memset(r.buf, 0, sizeof r.buf);
                r.apx = r.apy = r.lp = 0; r.g = r.gT = .99f; r.moving = false;
            }
            v.excEl = v.excEl2 = 0; v.nLp = v.nHp = 0; v.rpLen = 0; v.glc = v.glcA = v.glcB = 0;
        }
        const bool wasRinging = v.active;
        v.active = true; v.gate = true; v.held = false;
        v.note = note; v.k = k; v.vel = vel;
        v.pitch = v.pitchT = (float)base; v.glideStep = 0;
        v.age = ++clock_; v.onTime = t_; v.quietChunks = 0; v.peak = 1;
        v.dead = t_ < deadUntil_;
        if (v.dead) {   // la mano non preme mai uguale: ogni corda si ferma un po' diversa, ogni tanto una scappa
            const float L = deadLoose_;
            v.deadT60 = T.dead[0] * dv(.45f) * (1 + 3 * L);
            if (uni(seed_) < (.12f + .3f * L) * deadVar_) v.deadT60 *= 2.5f;
            v.deadSlope = T.dead[1] * (1 - .4f * L) * dv(.25f);
        }

        // ogni pizzicata e' un po' diversa: posizione, polarizzazione, battimento, intonazione dell'attacco
        const float F = vel / 127.f, x = std::pow(F, 1.2f), pm = palm(), br = p(70), nzf = .5f + 1.5f * p(77);
        const int t = touch();
        float b = T.touchB[t][0] + T.touchB[t][1] * x + (br - .5f) * .8f + .1f * rnd(seed_);
        if (k == 2) b = std::min(b, 1.f);
        const float bm = 2.f * p(85);   // manopola Battimenti: 64 = taratura, 0 = nessuno, 127 = il doppio
        const bool strong = uni(seed_) < bm * (si <= 1 ? T.beat[0] : T.beat[1]);   // piu' battimenti sulle corde basse
        const float rho = strong ? .3f + .25f * uni(seed_) : .05f + .25f * uni(seed_);   // orizzontale / verticale
        v.det = std::exp2(bm * T.detune * (strong ? 1.2f + 2.f * uni(seed_) : .3f + 1.7f * uni(seed_)) / 1200.f);
        v.t60B = .9f + .4f * uni(seed_);
        v.shareA = 1.f / std::sqrt(1.f + sq(rho / kOutB)); v.shareB = v.shareA * rho / kOutB;
        float g0 = T.glide[0] * (.6f + .4f * clampf(b, 0, 1)) + T.glide[1] * clampf(b - 1, 0, 1);   // cent all'attacco
        if (si <= 2) g0 *= 1.3f;
        if (k == 2) g0 *= .2f;
        v.glAmpA = .55f * g0; v.glAmpB = .45f * g0;
        v.glcA = wasRinging ? std::max(v.glcA, v.glAmpA) : v.glAmpA;
        v.glcB = wasRinging ? std::max(v.glcB, v.glAmpB) : v.glAmpB;
        v.glc = v.glcA + v.glcB;

        v.dirty = true;
        params(v);
        for (Ring &r : v.r) { if (!wasRinging || !r.moving) r.Pprev = r.P; r.moving = v.glc > 0; }
        if (wasRinging) dip(v, v.r[0].N, .8f);   // il dito che torna sulla corda smorza la vibrazione di prima

        // eccitazione
        Anchor a = anchorAt(b);
        a.fc *= 1 - .65f * pm; a.nFc *= 1 - .65f * pm;
        {   // brillantezza per registro (T.tilt): i campioni veri hanno le note gravi piu' aperte di quanto l'asse b dia da solo
            const float reg = 440.f * std::exp2((base - 69) / 12.f) / 330.f;
            a.fc *= std::pow(reg, -T.tilt[0]); a.nFc *= std::pow(reg, -T.tilt[1]);
        }
        if (wasRinging) v.rampE = 0;
        else {
            const float ms = clampf(a.rp * 1000.f / (440.f * std::exp2((base - 69) / 12.f) * k), T.rampMs[0], T.rampMs[1]);
            v.rampE = 1.f - a.ra; v.rampDec = std::exp(-1.f / (ms * .001f * sr_));
        }
        const float beta = (.06f + .24f * p(71)) * (1 + .03f * rnd(seed_));
        v.excP = std::max(1, (int)(beta * v.r[0].N));
        v.excCg = .9f;
        v.excBody = (.3f + .9f * p(72)) * a.body;
        v.pw = std::max(1.5f, a.tau * .001f * sr_); v.pg = 1.f;
        v.nzGain = a.gN * nzf * (k == 2 ? .3f : 1.f); v.nzEnv = 1.f; v.nzLp = 0; v.nzSeed = (uint32_t)(uni(seed_) * 4e9f) | 1u;
        v.nzDec = std::exp(-1.f / (a.nMs * .001f * sr_));
        v.nzA = 1 - std::exp(-2 * kPi * std::min(a.nFc, .45f * sr_) / sr_);
        float fc = a.fc;
        if (k == 2) { v.excP = std::max(1, v.r[0].N / 2); v.excCg = -1.f; fc = std::max(fc, 3000.f); }   // dito sul nodo
        v.excEa = 1 - std::exp(-2 * kPi * std::min(fc, .45f * sr_) / sr_);
        v.excLen = std::max({bodyLen_, (int)v.pw + 1, (int)(6 * a.nMs * .001f * sr_)}) + v.excP + 32;
        const float fB = 440.f * std::exp2((base - 69) / 12.f);   // fondamentale con il dito sul tasto
        v.excGain = (T.lvl[0] + T.lvl[1] * std::pow(F, T.lvl[2])) * (1 + .08f * rnd(seed_)) *
                    kTouchGain[t] * (t == 2 ? std::pow(fB / 165.f, -.35f) : 1.f) * (1.f + .5f * clampf(b - 1.f, 0.f, 1.f)) *
                    (t == 0 ? 1.f + .99f * clampf((fB - 500.f) / 250.f, 0.f, 1.f) : 1.f);   // il polpastrello sulle note acute
        v.excN = 0; v.excEl = v.excEl2 = 0;
        if (v.dead) {   // stoppata: poca corda (cupa), il colpo della mano sulla cassa, il plettro che gratta le corde morte
            const float L = deadLoose_;   // e anche colpo e raschio cambiano ogni volta: dove batte la mano, quanto gratta
            v.excGain *= T.dead[2] * dv(.3f) * (1 + .8f * L);
            v.excBody *= T.dead[3] * dv(.4f);
            v.excEa = 1 - std::exp(-2 * kPi * std::min(a.fc * T.dead[4] * dv(.25f), .45f * sr_) / sr_);
            v.nzGain *= T.dead[5] * dv(.3f);
            burst(v, T.dead[6] * (.25f + .75f * x) * dv(.4f), T.dead[7] * dv(.3f), T.dead[8] * dv(.2f), T.dead[9] * dv(.25f));
            return;
        }
        // rumori diretti: tic d'unghia, strisciata del plettro, un tonfo appena percettibile col polpastrello
        const float nz = p(77) * (.3f + .7f * x) * 3.2f * a.click;
        if (t == 1) burst(v, nz, 1.2f, 900, 3200);
        else if (t == 2) burst(v, nz, 2.5f, 2000, 5000);
        else burst(v, nz, 1.f, 150, 900);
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
        // durata della fondamentale (T60): corda a vuoto come nei campioni veri (Mi basso ~9 s, Si ~5 s), le note
        // premute sul tasto muoiono prima (al 12° ~2,3 volte piu' in fretta)
        const int si = (int)(&v - v_);
        const float fOpen = 440.f * std::exp2((kOpen[si] - 69) / 12.f), fret = clampf(v.pitch - kOpen[si], 0.f, 12.f);
        float t60 = T.t60[si] * (2.f + 20.f * std::pow(dec, 1.3f)) / 10.1f * std::pow(fOpen / f0, .3f) /
                    (1.f + T.fret * fret / 12.f);
        // perdita in piu' alle alte frequenze: nei campioni veri il decadimento cresce di ~12 dB/s per kHz
        const float f0k = f0 * v.k;
        const float fm = std::max(std::min(std::max(6 * f0k, T.fm[0]), T.fm[1]), 1.25f * f0k);   // mai sotto la fondamentale: il filtro di perdita sbanderebbe l'intonazione
        float slope = T.slope * (.45f + 1.1f * (1 - p(70))) * (1.14f - .28f * dec);
        slope *= std::pow(f0 / 330.f, T.slopeTilt);
        if (v.k == 2) { t60 *= 1.2f; slope *= .5f; }
        if (pm > 0) { t60 *= 1 - .95f * pm; slope *= 1 + 5 * pm; }
        if (v.dead) { t60 = std::min(t60, v.deadT60); slope *= v.deadSlope; }   // stoppata: la corda si ferma subito, cupa
        t60 = std::max(t60, .03f);
        float E = slope * std::max(fm - f0k, 0.f) * .001f;   // dB/s in piu' a fm rispetto alla fondamentale
        if (!ringing) { t60 = std::min(t60, .08f + .25f * dec); E = std::max(E, 90.f / t60); }
        t60 = std::max(t60, .03f);
        // filtro di perdita: attenuazione in piu' a fm = E dB/s
        const float wm = 2 * kPi * fm / sr_;
        const float D = E / f0k;                                          // dB per periodo
        const float q = std::pow(10.f, D / 10.f) - 1, c = 1 - std::cos(wm);
        float b = q > 1e-9f ? ((q + c) - std::sqrt(sq(q + c) - q * q)) / q : 0.f;   // |H(wm)|^-2 = 1 + q
        const float la = clampf(1 - b, .12f, .9995f);
        v.la = la;
        for (int ri = 0; ri < 2; ri++) {   // le due polarizzazioni: la seconda un po' piu' acuta e piu' (o meno) durevole
            Ring &rg = v.r[ri];
            const float ft = f0 * v.k * std::exp2(bend_ / 12.f) * (ri ? v.det : 1.f), w = 2 * kPi * ft / sr_;
            // guadagno: la fondamentale decade in t60 (il filtro di perdita ne toglie gia' un poco)
            rg.gT = std::min(.99999f, std::pow(10.f, -3.f / (t60 * (ri ? v.t60B : 1.f) * ft)) / lpGain(la, w));
            // ritardo dell'anello: la frequenza suonata (fondamentale * k) cade esattamente su un modo dell'anello
            float P = v.k * sr_ / ft - lpDelay(la, w);
            P = clampf(P, 4.f, kBufLen - 8.f);
            rg.P0 = P; rg.P = P * (1.f - kCentRatio * v.glc);
            int N = (int)(P - .5f);
            float d = P - N;
            float cc = (1 - d) / (1 + d);
            d += d - apDelay(cc, w);                       // un passo di correzione: ritardo vero dell'allpass a w
            cc = (1 - d) / (1 + d);
            rg.N = N; rg.apc = cc;
        }
    }

    // comandi lenti, ogni kChunk campioni
    void control() {
        for (auto &v : v_) {
            if (!v.active) continue;
            if (v.glideStep != 0) {
                v.pitch += v.glideStep;
                if ((v.glideStep > 0 && v.pitch >= v.pitchT) || (v.glideStep < 0 && v.pitch <= v.pitchT)) {
                    v.pitch = v.pitchT; v.glideStep = 0;
                }
                v.dirty = true;
            }
            // tension modulation: la corda appena pizzicata e' piu' tesa e sale di qualche cent, poi rientra
            const bool gl = v.glc > 0;
            if (gl) {
                v.glcA *= glDecA_; v.glcB *= glDecB_; v.glc = v.glcA + v.glcB;
                if (v.glc < kGlEnd) v.glc = v.glcA = v.glcB = 0;
            }
            for (Ring &r : v.r) r.Pprev = r.P;
            params(v);
            for (Ring &r : v.r) {
                if (gl) r.P = r.P0 * (1.f - kCentRatio * v.glc);
                const bool moving = gl || std::fabs(r.P - r.Pprev) > 1e-3f;
                if (r.moving && !moving) {   // fine del movimento: l'allpass riparte dallo stato attuale della corda
                    float x = r.buf[(r.wp - r.N) & kBufMask];
                    r.apx = x; r.apy = x;
                }
                r.moving = moving;
                r.g += (r.gT - r.g) * .35f;
            }
            if (v.excN >= v.excLen && v.peak < 2e-5f && v.nEnv < 1e-5f) { if (++v.quietChunks > 8) v.active = false; }
            else v.quietChunks = 0;
            v.peak = 0;
        }
    }

    // eccitazione di un blocco: impulso + cassa (passa-basso a 2 poli) + rumore, pettine della posizione
    void genExc(Voice &v, float *exc, int m) {
        for (int i = 0; i < m; i++) {
            const int n = v.excN;
            if (n >= v.excLen) { exc[i] = 0; continue; }
            v.excN++;
            float e = 0;
            if (n + .5f < v.pw) e = v.pg * (1.f - std::cos(2 * kPi * (n + .5f) / v.pw)) / v.pw;   // Hann, area 1
            if (n < bodyLen_) e += v.excBody * body_[n];
            v.excEl += v.excEa * (e - v.excEl);
            v.excEl2 += v.excEa * (v.excEl - v.excEl2);
            e = v.excEl2;
            if (v.nzEnv > 1e-4f) {
                v.nzLp += v.nzA * (rnd(v.nzSeed) * v.nzEnv - v.nzLp);
                v.nzEnv *= v.nzDec;
                e += v.nzGain * v.nzLp;
            }
            v.xr[n & (kExcRing - 1)] = e;
            float s = e;
            if (n >= v.excP) s -= v.excCg * v.xr[(n - v.excP) & (kExcRing - 1)];
            exc[i] = s * v.excGain;
        }
    }

    void voice(Voice &v, float *out, int m) {
        float exc[kChunk], dg[kChunk], rm[kChunk];
        const bool hasExc = v.excN < v.excLen, hasDip = v.rpLen > 0, hasRamp = v.rampE > .003f;
        const bool slow = hasExc || hasDip || hasRamp;   // attacco o smorzamento in corso: raro
        if (slow) {
            if (hasExc) genExc(v, exc, m); else for (int i = 0; i < m; i++) exc[i] = 0;
            for (int i = 0; i < m; i++) {
                dg[i] = 1.f;
                if (v.rpLen > 0) {
                    dg[i] = 1.f - v.rpDepth * std::sin(kPi * v.rpI / v.rpLen);
                    if (++v.rpI >= v.rpLen) v.rpLen = 0;
                }
                rm[i] = 1.f - v.rampE;
                v.rampE *= v.rampDec;
            }
            if (v.rampE <= .003f) v.rampE = 0;
        }
        float pk = 0;
        for (int ri = 0; ri < 2; ri++) {
            Ring &r = v.r[ri];
            const float xs = ri ? v.shareB : v.shareA, ow = ri ? kOutB : 1.f;
            if (r.moving) { if (slow) loopRing<true, true>(r, v.la, exc, dg, rm, xs, ow, out, m, pk); else loopRing<false, true>(r, v.la, exc, dg, rm, xs, ow, out, m, pk); }
            else if (slow) loopRing<true, false>(r, v.la, exc, dg, rm, xs, ow, out, m, pk);
            else loopRing<false, false>(r, v.la, exc, dg, rm, xs, ow, out, m, pk);
        }
        v.peak = std::max(v.peak, pk);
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

    // Il ciclo di una polarizzazione. Lo stato sta in variabili locali (le scritture in buf/out non costringono a
    // rileggerlo). SLOW: attacco o smorzamento in corso. GLIDE: ritardo che cambia (slide, bend, tension modulation):
    // lettura per campione con l'interpolazione cubica di Lagrange, che non spegne le parziali alte come la lineare.
    template <bool SLOW, bool GLIDE>
    void loopRing(Ring &r, float la, const float *exc, const float *dg, const float *rm, float xs, float ow, float *out, int m, float &pk) {
        float *const buf = r.buf;
        const int N = r.N;
        const float apc = r.apc, g = r.g;
        int wp = r.wp;
        float apx = r.apx, apy = r.apy, lp = r.lp, pkPeak = pk;
        float Pc = r.Pprev; const float dP = (r.P - r.Pprev) / m;
        for (int i = 0; i < m; i++) {
            float ap;
            if (GLIDE) {
                Pc += dP;
                const float rp = (float)wp - Pc;
                const int i0 = (int)std::floor(rp);
                const float fr = rp - i0, fa = fr + 1.f, fb1 = fr - 1.f, fc2 = fr - 2.f;
                ap = -fr * fb1 * fc2 * (1.f / 6) * buf[(i0 - 1) & kBufMask] + fa * fb1 * fc2 * .5f * buf[i0 & kBufMask] -
                     fa * fr * fc2 * .5f * buf[(i0 + 1) & kBufMask] + fa * fr * fb1 * (1.f / 6) * buf[(i0 + 2) & kBufMask];
            } else {
                float x = buf[(wp - N) & kBufMask];
                ap = apc * (x - apy) + apx; apx = x; apy = ap;
            }
            lp += la * (ap - lp);
            float fb = lp * g;
            if (SLOW) fb = fb * dg[i] + exc[i] * xs;
            buf[wp] = fb;
            wp = (wp + 1) & kBufMask;
            float a = std::fabs(fb); pkPeak = a > pkPeak ? a : pkPeak;
            out[i] += SLOW ? fb * ow * rm[i] : fb * ow;
        }
        r.wp = wp; r.apx = apx; r.apy = apy; r.lp = lp; pk = pkPeak;
    }

    static constexpr float kTouchGain[kTouches] = {.71f, 1.f, 1.35f};   // stesso volume medio (guitar_test level)

    float sr_ = 48000.f;
    Voice v_[kStrings];
    std::vector<float> body_ = std::vector<float>(9000);
    float glDecA_ = .99f, glDecB_ = .99f;   // tension modulation: decadimento per blocco delle due costanti di tempo
    int bodyLen_ = 0;
    uint8_t val_[128];
    int volume_ = 100;
    int pan_ = 64;
    float panL_ = 1.f, panR_ = 1.f;
    bool pedal_ = false;
    float liveMute_ = 0, bend_ = 0;
    uint32_t clock_ = 0, seed_ = 12345u;
    uint64_t t_ = 0;
    // uscita
    float dcR_ = .997f, dcX_ = 0, dcY_ = 0;
    float bodyMix_ = 0, bodyNorm_ = 1;
    Biquad bodyBp_[2], bodyHp_, bodyCut_;

    void releaseHeld() { for (auto &v : v_) if (v.held) { v.held = false; v.dirty = true; } }
    void allOff() {
        for (auto &v : v_) { v.gate = false; v.held = false; v.dirty = true; }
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

}  // namespace

// La Classica di prima, senza tocchi (tocco "Nessuno"): motore congelato in guitard_flat_engine.h.
namespace flat {
#include "guitard_flat_engine.h"
}  // namespace flat

namespace {

// Le due classiche nello stesso processo: col tocco "Nessuno" (CC83 da 64 in su) suona il motore di prima, se no
// quello coi tocchi. Comandi, pedale, bend e note spente vanno a tutti e due (stato allineato, nessuna nota appesa);
// le note nuove solo a quello scelto. Al cambio le note gia' partite finiscono nel loro motore: niente click, e il
// secondo motore si calcola solo finche' ha corde attive.
// Lo strum (CC74/75) e' qui, prima dei motori, con le regole di strum.py: le note che arrivano entro kStrumWindowMs
// dalla prima sono un accordo; partono ordinate per altezza e sfalsate; una nota che arriva entro kStrumLateMs dalla
// chiusura prende il suo posto nella pennata appena fatta (stessa direzione) invece di aprirne un'altra.
// I motori ricevono sempre CC74 = 0 (il loro strum resta spento); CC76 (corde reali) solo al motore coi tocchi.
class Classical {
public:
    void init(float sr) {
        sr_ = sr; tn_.init(sr); fl_.init(flat::kClassical, sr); flat_ = false;
        t_ = 0; collecting_ = false; nPend_ = nQueue_ = nChord_ = 0; downNext_ = true; hasLast_ = false;
        setProgram(0);
    }
    void setProgram(int n) {
        if (n < 0 || n >= kNumPresets) return;   // la tabella di oggi per tutti e due (quella vecchia e' diversa)
        for (int i = 0; i < kNumCc; i++) cc(kCcClassical[i], kPresetsClassical[n][i]);
    }
    void cc(int c, int v) {
        v &= 0x7F;
        if (c == 83) { flat_ = v >= 64; return; }
        if (c == 84) { velTouch_ = v >= 64; return; }
        if (c == 74) { strum_ = v; if (strumMode() == 0) flushStrum(); return; }
        if (c == 75) { speed_ = v; return; }
        if (c == 76) { tn_.cc(c, v); return; }   // la classica di prima non ha corde "libere"
        if (c == 80 || c == 86) { tn_.cc(c, v); return; }   // stoppata: solo il motore coi tocchi (per quello di prima CC80 e' la cassa dell'elettrica)
        if (c == 120 || c == 123) { nPend_ = nQueue_ = 0; collecting_ = false; }
        tn_.cc(c, v); fl_.cc(c, v);
    }
    void pitchBend(int v) { tn_.pitchBend(v); fl_.pitchBend(v); }
    void noteOn(int note, int vel) {
        if (vel == 0) { noteOff(note); return; }
        if (strumMode() == 0) { start(note, vel); return; }
        if (!collecting_ && hasLast_ && nChord_ > 0 && t_ - lastStrum_ <= ms(kStrumLateMs)) {   // ritardataria
            int rank = 0;
            for (int i = 0; i < nChord_; i++) rank += lastDown_ ? chord_[i] < note : chord_[i] > note;
            if (nChord_ < kMaxQueue) chord_[nChord_++] = note;
            const float gap = spacing(lastSpeed_);
            uint64_t due = lastStrum_ + (uint64_t)(rank * gap);
            if (due < t_) due = t_;
            for (int i = 0; i < nQueue_; i++) if (queue_[i].due >= due) queue_[i].due += (uint64_t)gap;   // le seguenti slittano
            enqueue(note, vel, rank, due, false);
            return;
        }
        if (!collecting_) { collecting_ = true; collectEnd_ = t_ + ms(kStrumWindowMs); nPend_ = 0; }
        if (nPend_ < kMaxQueue) { pend_[nPend_][0] = note; pend_[nPend_][1] = vel; pend_[nPend_][2] = 0; nPend_++; }
    }
    void noteOff(int note) {
        for (int i = 0; i < nPend_; i++) if (pend_[i][0] == note) pend_[i][2] = 1;          // finira' subito dopo
        for (int i = 0; i < nQueue_; i++) if (queue_[i].note == note) queue_[i].off = true;
        tn_.noteOff(note); fl_.noteOff(note);
    }
    void render(float *l, float *r, int n) {
        for (int i0 = 0; i0 < n; i0 += kChunk) {   // lo strum a passi di kChunk campioni, come i comandi lenti
            const int m = std::min(kChunk, n - i0);
            strumStep();
            renderEngines(l + i0, r + i0, m);
            t_ += m;
        }
    }
    int activeVoices() const { return tn_.activeVoices() + fl_.activeVoices(); }
    bool isFlat() const { return flat_; }
#ifdef GUITAR_OFFLINE
    void (*log)(int note, int vel, uint64_t t) = nullptr;   // guitar_test strum: note che partono davvero
#endif

private:
    struct Ev { int note, vel; uint64_t due; bool off; };
    static constexpr int kTmp = kChunk;
    Guitar tn_;
    flat::Guitar fl_;
    bool flat_ = false, velTouch_ = false;   // velTouch_: CC84, il tocco lo sceglie la velocity di ogni nota
    float tl_[kTmp], tr_[kTmp];
    float sr_ = 48000;
    uint64_t t_ = 0;
    int strum_ = 0, speed_ = 64;
    bool collecting_ = false, downNext_ = true, hasLast_ = false, lastDown_ = true;
    uint64_t collectEnd_ = 0, lastStrum_ = 0;
    int lastSpeed_ = 64;
    int pend_[kMaxQueue][3] = {}, nPend_ = 0;
    Ev queue_[kMaxQueue]; int nQueue_ = 0;
    int chord_[kMaxQueue] = {}, nChord_ = 0;   // altezze dell'ultima pennata, per le ritardatarie

    int strumMode() const { return strum_ < 32 ? 0 : strum_ < 64 ? 1 : strum_ < 96 ? 2 : 3; }   // spento/giu'/alt/su
    uint64_t ms(float x) const { return (uint64_t)(x * .001f * sr_); }
    float spacing(int speed) const {
        return kStrumMinMs * std::pow(kStrumMaxMs / kStrumMinMs, 1.f - speed / 127.f) * .001f * sr_;
    }
    void start(int note, int vel) {
#ifdef GUITAR_OFFLINE
        if (log) log(note, vel, t_);
#endif
        if (velTouch_) {   // tocco secondo la velocity: polpastrello, unghia, plettro, nessuno (da piano a forte)
            const int band = std::min(3, (vel - 1) >> 5);
            if (band == 3) fl_.noteOn(note, vel); else tn_.noteOnTouch(note, vel, band);
            return;
        }
        if (flat_) fl_.noteOn(note, vel); else tn_.noteOn(note, vel);
    }
    void enqueue(int note, int vel, int i, uint64_t due, bool off) {
        if (nQueue_ >= kMaxQueue) return;
        queue_[nQueue_++] = {note, std::max(1, (int)std::lround(vel * (1 - kStrumVelDrop * i))), due, off};
    }
    // strum spento a meta': quello che e' in raccolta o in coda parte subito
    void flushStrum() {
        for (int i = 0; i < nPend_; i++) enqueue(pend_[i][0], pend_[i][1], 0, t_, pend_[i][2] != 0);
        nPend_ = 0; collecting_ = false;
    }
    void strumStep() {
        if (collecting_ && t_ >= collectEnd_) {   // chiuso il gruppo: le note partono ordinate e sfalsate
            collecting_ = false;
            const int mode = strumMode(), cnt = nPend_;
            for (int i = 1; i < cnt; i++)   // per altezza (insertion sort: al massimo 16)
                for (int j = i; j > 0 && pend_[j][0] < pend_[j - 1][0]; j--) std::swap(pend_[j], pend_[j - 1]);
            if (!hasLast_ || t_ - lastStrum_ > ms(kStrumResetMs)) downNext_ = true;
            const bool down = mode == 1 ? true : mode == 3 ? false : downNext_;
            downNext_ = !down; lastStrum_ = t_; hasLast_ = true; lastDown_ = down; lastSpeed_ = speed_;
            const float gap = spacing(speed_);
            nChord_ = 0;
            for (int i = 0; i < cnt; i++) {
                int *e = pend_[down ? i : cnt - 1 - i];
                chord_[nChord_++] = e[0];
                enqueue(e[0], e[1], i, t_ + (uint64_t)(i * gap), e[2] != 0);
            }
            nPend_ = 0;
        }
        for (int i = 0; i < nQueue_;) {
            if (queue_[i].due <= t_) {
                Ev e = queue_[i];
                queue_[i] = queue_[--nQueue_];
                start(e.note, e.vel);
                if (e.off) { tn_.noteOff(e.note); fl_.noteOff(e.note); }
            } else i++;
        }
    }
    void renderEngines(float *l, float *r, int n) {
        if (flat_) fl_.render(l, r, n); else tn_.render(l, r, n);
        bool tail = flat_ ? tn_.activeVoices() > 0 : fl_.activeVoices() > 0;
        if (!tail) return;
        if (flat_) tn_.render(tl_, tr_, n); else fl_.render(tl_, tr_, n);   // code del motore lasciato
        for (int i = 0; i < n; i++) { l[i] += tl_[i]; r[i] += tr_[i]; }
    }
};

Classical g_synth;

bool parseModel(const std::string &s) { return s == "classical"; }

}  // namespace

#ifdef GUITAR_OFFLINE
// Prova senza JACK.
//   g++ -O2 -DGUITAR_OFFLINE guitard.cpp -o guitar_test
//   ./guitar_test demo  classical out.wav [programma]       scala, strum, bend, palm, tocchi, cassa...
//   ./guitar_test tune  classical                           errore d'intonazione (cent) da E2 a E6
//   ./guitar_test cpu   classical [programma [CC=valore...]]   6 corde tenute: % di un core
//   ./guitar_test note  classical out.wav NOTA VEL SECONDI [CC=valore...]   una nota (tools/guitar_compare.py)
//   ./guitar_test dump  classical                           i float della struct Tune (indice valore)
//   ./guitar_test level classical                           tocchi: stesso volume dell'unghia
//   ./guitar_test strum classical                           accordi suonati a mano (note sparse): ordine e tempi
//   ./guitar_test sweep classical CC                        CC a 0/64/127: T60, energia per banda, centroide
//   GUITAR_TUNE="indice=valore,..." cambia i float della struct Tune senza ricompilare (tarature)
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
    if (const char *e = getenv("GUITAR_TUNE")) {   // "indice=valore,..." sui float della struct Tune, in ordine
        float *f = reinterpret_cast<float *>(&T);
        for (const char *q = e; *q;) {
            int i, used = 0; float val;
            if (sscanf(q, "%d=%f%n", &i, &val, &used) != 2 || i < 0 || i >= (int)(sizeof T / sizeof(float))) break;
            f[i] = val; q += used; if (*q == ',') q++;
        }
    }
    Runner R;
    g_synth.init((float)R.sr);

    if (mode == "dump") {   // i float della struct Tune in fila (tools/guitar_meta_tune.py)
        const float *f = reinterpret_cast<const float *>(&T);
        for (size_t i = 0; i < sizeof T / sizeof(float); i++) printf("%zu %.9g\n", i, f[i]);
        return 0;
    }
    if (mode == "tune") {
        T.detune = 0; T.glide[0] = T.glide[1] = 0;   // si misura l'intonazione dell'anello, non lo scarto voluto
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
    if (mode == "level") {   // RMS dei primi 300 ms: tocchi contro la nota con l'unghia
        auto measure = [&](int note, int tch) {
            g_synth.setProgram(0); g_synth.cc(82, tch);
            g_synth.cc(123, 0); R.run(.5); R.out.clear();
            double sum = 0;   // media su piu' pizzicate: ognuna e' un po' diversa
            for (int rep = 0; rep < 4; rep++) {
                g_synth.noteOn(note, 100); R.run(.3);
                sum += std::pow(10.0, rmsDb(R.out, 0, R.out.size()) / 10);
                g_synth.noteOff(note); R.run(.3); R.out.clear();
                g_synth.cc(123, 0); R.run(.4); R.out.clear();
            }
            return 10 * std::log10(sum / 4);
        };
        // tocchi: media entro 1.5 dB, ogni nota entro 4 (il tocco brillante si sente anche un po' piu' presente)
        double worstT = 0, sumF = 0, sumP = 0; int cnt = 0;
        for (int n : {45, 52, 57, 62, 64, 69}) {
            double ref = measure(n, 64);
            double f = measure(n, 20) - ref, pk = measure(n, 110) - ref;
            printf("nota %d: polpastrello %+.1f dB, plettro %+.1f dB\n", n, f, pk);
            worstT = std::max({worstT, std::fabs(f), std::fabs(pk)});
            sumF += f; sumP += pk; cnt++;
        }
        printf("tocchi: media polpastrello %+.1f, plettro %+.1f dB (tolleranza 1.5), nota peggiore %.1f dB "
               "(tolleranza 4)\n", sumF / cnt, sumP / cnt, worstT);
        return std::fabs(sumF / cnt) <= 1.5 && std::fabs(sumP / cnt) <= 1.5 && worstT <= 4 ? 0 : 1;
    }
    if (mode == "strum") {   // accordo di Do (48 52 55 60 64) con le note sparse come le suona una mano
        static std::vector<std::array<long, 3>> got;
        g_synth.log = [](int n, int v, uint64_t t) { got.push_back({n, v, (long)t}); };
        const int chord[] = {55, 48, 64, 52, 60};
        const int spread[] = {0, 9, 17, 26, 34};   // ms: dentro la finestra le prime 4, l'ultima ritardataria
        bool ok = true;
        for (int mode : {40, 112, 80}) for (int speed : {127, 64, 0, 64}) {
            g_synth.cc(74, mode); g_synth.cc(75, speed); R.run(.05); got.clear();
            int ms = 0;
            for (int i = 0; i < 5; i++) { R.run((spread[i] - ms) / 1000.0); ms = spread[i]; g_synth.noteOn(chord[i], 100); }
            R.run(speed ? .4 : .8);
            printf("strum %3d vel. %3d:", mode, speed);
            for (auto &e : got) printf(" %ld@%.0fms", e[0], (e[2] - got[0][2]) * 1000.0 / R.sr);
            printf("\n");
            bool up = mode >= 96 || (mode >= 64 && got.size() > 1 && got[0][0] > got[1][0]);
            if (got.size() != 5) ok = false;
            // in ordine; col passo di 4 ms la ritardataria (34 ms) arriva quando la pennata e' gia' passata: parte subito
            for (size_t i = 1; i < got.size(); i++)
                if ((got[i][0] > got[i - 1][0]) == up && !(speed == 127 && got[i][0] == 60)) ok = false;
            for (int n : chord) g_synth.noteOff(n);
        }
        printf("%s\n", ok ? "ok: 5 note, una pennata sola, in ordine" : "ERRORE");
        return ok ? 0 : 1;
    }
    if (mode == "play") {   // eventi da file ("secondi n|f|c numero valore" per riga, in ordine) -> wav: ascolti offline
        if (argc < 5) { fprintf(stderr, "uso: guitar_test play classical eventi.txt out.wav [CC=v...]\n"); return 2; }
        for (int i = 5; i < argc; i++) { int c, v; if (sscanf(argv[i], "%d=%d", &c, &v) == 2) g_synth.cc(c, v); }
        g_synth.cc(74, 0);
        FILE *f = fopen(argv[3], "r");
        if (!f) { perror(argv[3]); return 2; }
        double t, now = 0; char k; int a, v;
        while (fscanf(f, "%lf %c %d %d", &t, &k, &a, &v) == 4) {
            if (t > now) { R.run(t - now); now = (double)R.out.size() / R.sr; }
            if (k == 'n' && v) g_synth.noteOn(a, v); else if (k == 'n' || k == 'f') g_synth.noteOff(a); else if (k == 'c') g_synth.cc(a, v);
        }
        fclose(f);
        R.run(2.0);
        writeWav(argv[4], R.out, R.sr);
        return R.bad ? 1 : 0;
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
    // corde non reali: un accordo a sette note suona tutto
    g_synth.cc(76, 0);
    for (int n : {40, 47, 52, 55, 59, 64, 71}) g_synth.noteOn(n, 100);
    R.run(1.0); g_synth.cc(123, 0); g_synth.cc(76, 127); R.run(.4);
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
