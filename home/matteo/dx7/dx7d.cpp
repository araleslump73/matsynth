// dx7d: sintetizzatore FM a 6 operatori (compatibile DX7) per MatSynth. Client JACK stereo + porta MIDI ALSA "DX7".
// Motore: Synth_Dexed (il motore di Dexed come libreria; msfa Apache 2.0, resto GPL 3), scaricato da build.sh e
// non copiato nel repo. Qui solo l'host: MIDI dall'ALSA seq, audio verso JACK, nessuna allocazione nel callback.
//
//   dx7d [--client NOME] [--voices 1-32 (12)] [--engine mki|msfa] [--jack-connect SX,DX]
//
// Le voci (i suoni) NON sono qui: le manda MatSynth come SysEx DX7 "single voice" (163 byte, F0 43 0n 00 01 1B ...),
// letto dai file .syx dei banchi (dx7_banks.py). Cosi' dx7d non ha file da tenere allineati col server.
//
// MIDI (qualsiasi canale): note, pitch bend, aftertouch di canale, CC1 ruota, CC2 fiato, CC4 pedale, CC7 volume,
// CC64 sustain, CC66 sostenuto, CC120/123 tutto spento. Controlli del pannello (0-127):
//   CC74 brillantezza (filtro passa-basso di Dexed; 127 = filtro escluso), CC71 risonanza, CC75 mono (>=64).
// MatSynth concede alle parti solo CC7, gli altri li manda il pannello (vedi dx7_link.py).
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

#include "dexed.h"

namespace {

constexpr int kBlock = _N_;   // Synth_Dexed calcola a blocchi di 64 campioni

class DX7 : public Dexed {
public:
    DX7(uint8_t voices, uint32_t sr) : Dexed(voices, sr) {}

    // Prima di ogni blocco: le voci ormai mute tornano libere (Synth_Dexed lo fa solo dentro getNumNotesPlaying;
    // senza, una voce usata resta "viva" per sempre e continua a costare CPU).
    void block(float *out) { getNumNotesPlaying(); getSamples(out, kBlock); }

    // Nota nuova. Synth_Dexed prende a rotazione la prossima voce non premuta anche se sta ancora suonando
    // (coda di rilascio, pedale): la tronca di colpo e si sente un click. E se sono tutte premute scrive fuori
    // dall'array. Qui si sceglie prima la voce, poi Synth_Dexed la trova libera al primo colpo (currentNote):
    //   1. una voce muta, a rotazione;
    //   2. la coda di rilascio piu' debole (prima quelle non tenute dal pedale);
    //   3. tutte premute: la nota premuta da piu' tempo.
    void noteOn(uint8_t pitch, uint8_t velo) {
        if (!getMonoMode()) {
            const int n = getMaxNotes();
            int pick = -1;
            for (int k = 0; k < n && pick < 0; k++) {
                int i = (currentNote + k) % n;
                if (!voices[i].live && !voices[i].keydown && !voices[i].sostenuted) pick = i;
            }
            if (pick < 0) {
                const uint8_t carriers = controllers.core->get_carrier_operators(data[134]);
                uint64_t best = UINT64_MAX;
                for (int i = 0; i < n; i++) {
                    if (voices[i].keydown || voices[i].sostenuted) continue;
                    VoiceStatus st;
                    voices[i].dx7_note->peekVoiceStatus(st);
                    uint64_t level = 0;
                    for (int op = 0; op < 6; op++) if (carriers & (1 << op)) level += st.amp[op];
                    if (voices[i].sustained || voices[i].held) level += (uint64_t)1 << 40;   // tenute dal pedale: dopo
                    if (level < best) { best = level; pick = i; }
                }
            }
            if (pick < 0) {
                for (int i = 0; i < n; i++) if (pick < 0 || age_[i] < age_[pick]) pick = i;
                voices[pick].keydown = false;
                voices[pick].sustained = voices[pick].held = voices[pick].sostenuted = false;
            }
            currentNote = pick;
            age_[pick] = ++clock_;
        }
#ifdef DX7_OFFLINE
        if (g_oldAlloc) currentNote = oldCurrent_;
        countCut();
#endif
        keydown(pitch, velo);
#ifdef DX7_OFFLINE
        oldCurrent_ = (oldCurrent_ + 1) % getMaxNotes();
#endif
    }
#ifdef DX7_OFFLINE
    // prova: quante note nuove troncano una voce che suona ancora (allocazione nuova o quella di Synth_Dexed)
    static inline bool g_oldAlloc = false;
    static inline int g_cuts = 0;
    int oldCurrent_ = 0;
    void countCut() {
        const int n = getMaxNotes();
        for (int k = 0; k < n; k++) {
            int i = (currentNote + k) % n;
            if (voices[i].keydown || voices[i].sostenuted) continue;
            if (!voices[i].live) return;
            VoiceStatus st;
            voices[i].dx7_note->peekVoiceStatus(st);
            const uint8_t carriers = controllers.core->get_carrier_operators(data[134]);
            for (int op = 0; op < 6; op++)
                if ((carriers & (1 << op)) && !(st.amp[op] <= VOICE_SILENCE_LEVEL && st.ampStep[op] == 4)) { g_cuts++; return; }
            return;
        }
    }
#endif

private:
    uint32_t age_[32] = {};
    uint32_t clock_ = 0;
};

class Host {
public:
    void init(int voices, float sr, bool msfa) {
        synth_ = new DX7((uint8_t)voices, (uint32_t)sr);
        synth_->setEngineType(msfa ? MSFA : MKI);
        synth_->setPBController(2, 0);          // pitch bend +-2 semitoni, continuo
        synth_->setMWController(99, 1, 0);      // ruota -> profondita' del LFO sul pitch (vibrato), come sul DX7
        synth_->setFCController(99, 2, 0);      // pedale d'espressione -> ampiezza
        synth_->setBCController(99, 1, 0);      // fiato -> pitch
        synth_->setATController(99, 1, 0);      // aftertouch -> pitch (vibrato)
        synth_->setFilterCutoff(1.0f);          // filtro escluso
        synth_->setFilterResonance(0.0f);
        synth_->setGain(1.0f);
        synth_->activate();
        volume_ = 100;
    }

    void cc(int c, int v) {
        v &= 0x7F;
        switch (c) {
        case 1: synth_->setModWheel(v); break;
        case 2: synth_->setBreathController(v); break;
        case 4: synth_->setFootController(v); break;
        case 7: volume_ = v; break;
        case 10: pan_ = v; break;                // pan: 64 centro, il lato opposto si abbassa (il centro resta com'era)
        case 64: synth_->setSustain(v >= 64); break;
        case 66: synth_->setSostenuto(v >= 64); break;
        case 71: synth_->setFilterResonance(v / 127.f * .95f); break;
        case 74: synth_->setFilterCutoff(v >= 127 ? 1.0f : v / 127.f); break;
        case 75: synth_->setMonoMode(v >= 64); break;
        case 120: synth_->panic(); break;
        case 123: synth_->notesOff(); break;
        }
    }

    void noteOn(int n, int vel) { if (vel == 0) synth_->keyup((uint8_t)n); else synth_->noteOn((uint8_t)n, (uint8_t)vel); }
    void noteOff(int n) { synth_->keyup((uint8_t)n); }
    void pitchBend(int v) { synth_->setPitchbend((int16_t)v); }           // -8192..8191
    void aftertouch(int v) { synth_->setAftertouch((uint8_t)(v & 0x7F)); }

    // SysEx completo (F0 .. F7). Solo la voce singola: i banchi da 32 li scompone MatSynth.
    bool sysex(const uint8_t *d, int len) {
        if (len != 163 || d[0] != 0xF0) return false;
        if (synth_->checkSystemExclusive(d, (uint16_t)len) != 100) return false;
        uint8_t voice[155];
        memcpy(voice, d + 6, 155);
        synth_->loadVoiceParameters(voice);   // spegne le note e chiede un "refresh" al prossimo blocco
        // Il refresh porta le note vive alla fase 3 dell'inviluppo: una nota arrivata nello stesso ciclo partirebbe
        // gia' in sustain (muta per pianoforti e percussioni). Lo si consuma subito, su un blocco scartato.
        float scratch[kBlock];
        synth_->block(scratch);
        return true;
    }

    // mono -> due canali, a blocchi di 64 (gli avanzi restano per la chiamata dopo)
    void render(float *l, float *r, int n) {
        const float target = std::pow(volume_ / 127.f, 1.5f) * 0.9f;
        const float tl = std::min(1.f, 2.f * (1.f - pan_ / 127.f)), tr = std::min(1.f, 2.f * (pan_ / 127.f));
        int i = 0;
        while (i < n) {
            if (pos_ >= kBlock) { synth_->block(buf_); pos_ = 0; }
            int k = std::min(n - i, kBlock - pos_);
            for (int j = 0; j < k; j++) {
                gain_ += (target - gain_) * .002f;           // niente scalini girando il volume
                float s = soft(buf_[pos_ + j] * gain_);
                panL_ += (tl - panL_) * .002f; panR_ += (tr - panR_) * .002f;
                l[i + j] = s * panL_; r[i + j] = s * panR_;
            }
            pos_ += k; i += k;
        }
    }

    int notes() { return synth_->getNumNotesPlaying(); }

private:
    static inline float soft(float x) {      // limitatore morbido, razionale (come solinad)
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    DX7 *synth_ = nullptr;
    float buf_[kBlock] = {};
    int pos_ = kBlock;
    int volume_ = 100;
    float gain_ = 0.f;
    int pan_ = 64;
    float panL_ = 1.f, panR_ = 1.f;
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

Host g_host;

}  // namespace

#ifdef DX7_OFFLINE
// Prova senza JACK: carica la voce n di un banco .syx (32 voci), suona un accordo e scrive un WAV stereo a 16 bit;
// stampa picco, NaN e tempo di calcolo.
//   dx7_test out.wav banco.syx [voce 0-31] [mki|msfa] [note]
#include <chrono>
static bool voiceFromBank(const char *path, int idx, uint8_t out[163]) {
    FILE *f = fopen(path, "rb");
    if (!f) return false;
    uint8_t b[4104];
    size_t n = fread(b, 1, sizeof b, f);
    fclose(f);
    if (n != 4104 || b[0] != 0xF0 || b[3] != 9) return false;
    const uint8_t *p = b + 6 + 128 * idx;
    uint8_t v[155];
    for (int op = 0; op < 6; op++) {          // formato compresso (128 byte) -> voce (155 byte), come dx7_banks.py
        const uint8_t *s = p + op * 17;
        uint8_t *o = v + op * 21;
        for (int k = 0; k < 11; k++) o[k] = s[k];
        o[11] = s[11] & 3; o[12] = (s[11] >> 2) & 3;
        o[13] = s[12] & 7; o[20] = (s[12] >> 3) & 15;
        o[14] = s[13] & 3; o[15] = (s[13] >> 2) & 7;
        o[16] = s[14];
        o[17] = s[15] & 1; o[18] = (s[15] >> 1) & 31;
        o[19] = s[16];
    }
    for (int k = 0; k < 8; k++) v[126 + k] = p[102 + k];
    v[134] = p[110] & 31;
    v[135] = p[111] & 7; v[136] = (p[111] >> 3) & 1;
    for (int k = 0; k < 4; k++) v[137 + k] = p[112 + k];
    v[141] = p[116] & 1; v[142] = (p[116] >> 1) & 7; v[143] = (p[116] >> 4) & 7;
    v[144] = p[117];
    for (int k = 0; k < 10; k++) v[145 + k] = p[118 + k];
    uint8_t hdr[6] = {0xF0, 0x43, 0x00, 0x00, 0x01, 0x1B};
    memcpy(out, hdr, 6);
    memcpy(out + 6, v, 155);
    int sum = 0;
    for (int k = 0; k < 155; k++) sum -= v[k];
    out[161] = sum & 0x7F;
    out[162] = 0xF7;
    return true;
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "uso: dx7_test out.wav banco.syx [voce] [mki|msfa] [note]\n"); return 2; }
    const int sr = 48000, secs = 6;
    int voice = argc > 3 ? atoi(argv[3]) : 0;
    bool msfa = argc > 4 && std::string(argv[4]) == "msfa";
    int nn = argc > 5 ? atoi(argv[5]) : 8;
    flushDenormals();
    g_host.init(16, (float)sr, msfa);
    uint8_t sx[163];
    if (!voiceFromBank(argv[2], voice, sx) || !g_host.sysex(sx, 163)) { fprintf(stderr, "voce non caricata\n"); return 1; }
    std::vector<float> L, R;
    const int block = 128;
    float bl[block], br[block];
    int notes[] = {36, 48, 55, 60, 64, 67, 72, 76, 79, 84, 88, 91, 96, 43, 52, 59};
    if (nn > 16) nn = 16;
    double busy = 0; float peak = 0; bool bad = false;
    for (int b = 0; b < sr * secs / block; b++) {
        if (b == 0) for (int k = 0; k < nn; k++) g_host.noteOn(notes[k], 100);
        if (b == sr * 4 / block) for (int k = 0; k < nn; k++) g_host.noteOff(notes[k]);
        auto t0 = std::chrono::steady_clock::now();
        g_host.render(bl, br, block);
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
    printf("picco %.3f, NaN/inf: %s, CPU: %.2f%% di un core (%d note, %s)\n", peak, bad ? "SI" : "no",
           100.0 * busy / secs, nn, msfa ? "msfa" : "mki");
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
static uint8_t g_sx[512];     // SysEx in arrivo, anche se ALSA lo spezza in piu' eventi
static int g_sxLen = 0;

static void onSysex(const uint8_t *d, int len) {
    for (int i = 0; i < len; i++) {
        uint8_t b = d[i];
        if (b == 0xF0) g_sxLen = 0;
        if (g_sxLen < (int)sizeof g_sx) g_sx[g_sxLen++] = b; else g_sxLen = 0;
        if (b == 0xF7) { if (g_sxLen > 0) g_host.sysex(g_sx, g_sxLen); g_sxLen = 0; }
    }
}

static int process(jack_nframes_t nframes, void *) {
    static bool fz = false;
    if (!fz) { flushDenormals(); fz = true; }   // il flag e' per thread: va messo nel thread del callback
    snd_seq_event_t *ev = nullptr;
    while (snd_seq_event_input(g_seq, &ev) >= 0 && ev) {
        switch (ev->type) {
        case SND_SEQ_EVENT_NOTEON: g_host.noteOn(ev->data.note.note, ev->data.note.velocity); break;
        case SND_SEQ_EVENT_NOTEOFF: g_host.noteOff(ev->data.note.note); break;
        case SND_SEQ_EVENT_CONTROLLER: g_host.cc(ev->data.control.param, ev->data.control.value); break;
        case SND_SEQ_EVENT_PITCHBEND: g_host.pitchBend(ev->data.control.value); break;
        case SND_SEQ_EVENT_CHANPRESS: g_host.aftertouch(ev->data.control.value); break;
        case SND_SEQ_EVENT_SYSEX: onSysex((const uint8_t *)ev->data.ext.ptr, (int)ev->data.ext.len); break;
        default: break;
        }
    }
    float *l = (float *)jack_port_get_buffer(g_out[0], nframes);
    float *r = (float *)jack_port_get_buffer(g_out[1], nframes);
    g_host.render(l, r, (int)nframes);
    return 0;
}

static void onSignal(int) { g_run = false; }

int main(int argc, char **argv) {
    std::string name = "DX7", connect;
    int voices = 12;
    bool msfa = false;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--voices" && i + 1 < argc) voices = atoi(argv[++i]);
        else if (a == "--engine" && i + 1 < argc) msfa = std::string(argv[++i]) == "msfa";
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else { fprintf(stderr, "uso: dx7d [--client NOME] [--voices 1-32 (12)] [--engine mki|msfa] [--jack-connect SX,DX]\n"); return 2; }
    }
    if (voices < 1) voices = 1;
    if (voices > 32) voices = 32;

    g_client = jack_client_open(name.c_str(), JackNoStartServer, nullptr);
    if (!g_client) { fprintf(stderr, "dx7d: JACK non raggiungibile\n"); return 1; }
    g_out[0] = jack_port_register(g_client, "out_l", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_r", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);

    if (snd_seq_open(&g_seq, "default", SND_SEQ_OPEN_INPUT, SND_SEQ_NONBLOCK) < 0) {
        fprintf(stderr, "dx7d: ALSA seq non disponibile\n"); return 1;
    }
    snd_seq_set_client_name(g_seq, name.c_str());
    snd_seq_set_input_buffer_size(g_seq, 16384);     // una raffica di SysEx (voce + comandi) entra tutta
    if (snd_seq_create_simple_port(g_seq, name.c_str(), SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
                                   SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION) < 0) {
        fprintf(stderr, "dx7d: porta ALSA non creata\n"); return 1;
    }

    g_host.init(voices, (float)jack_get_sample_rate(g_client), msfa);

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "dx7d: attivazione JACK fallita\n"); return 1; }

    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "dx7d: pronto (%s, %u Hz, %d voci, motore %s)\n", name.c_str(), jack_get_sample_rate(g_client),
            voices, msfa ? "msfa" : "mki");

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    while (g_run) usleep(200000);
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
#endif
