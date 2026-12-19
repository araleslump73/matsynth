// epianod: piano elettrico (mda ePiano) per MatSynth. Client JACK stereo + porta MIDI ALSA "EPiano".
// Il DSP e' mda ePiano (Paul Kellett / David Robillard, mda-lv2, GPL), compilato da build.sh senza modifiche;
// qui c'e' solo l'host: riceve MIDI da ALSA, lo passa al DSP come sequenza atom LV2 e scrive l'uscita JACK.
//
//   epianod [--client NOME] [--program N] [--jack-connect SX,DX]
//
// MIDI (qualsiasi canale): note, CC1 modulazione, CC7 volume, CC64 sustain, Program Change 0-4 (preset mda).
// Controlli in piu' (valore 0-127 -> parametro 0..1 del preset in uso):
//   CC75 decadimento, CC72 rilascio, CC73 durezza, CC74 acuti, CC71 tremolo/autopan, CC70 velocita' LFO,
//   CC76 sensibilita' al tocco, CC77 larghezza stereo, CC79 overdrive. Li manda il pannello del piano elettrico
//   (MatSynth concede alle parti solo CC7, vedi epiano_link.py)
#include "audioeffectx.h"
#include "mdaEPiano.h"

#include <alsa/asoundlib.h>
#include <jack/jack.h>
#include <lv2/atom/util.h>

#include <algorithm>
#include <atomic>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

AudioEffect *createEffectInstance(audioMasterCallback);  // definita in mdaEPiano.cpp

static std::atomic<bool> g_run{true};
static jack_client_t *g_client;
static jack_port_t *g_out[2];
static int g_pan = 64;                      // CC10: 64 centro, il lato opposto si abbassa
static float g_panL = 1.f, g_panR = 1.f;
static snd_seq_t *g_seq;
static mdaEPiano *g_fx;

static const uint32_t kMidiUrid = 1;
static constexpr size_t kSeqBytes = 8192;
alignas(8) static uint8_t g_seqbuf[kSeqBytes];

static int dummyMaster(int, int, int, int, int, int) { return 0; }

// CC -> indice del parametro mda
static int ccParam(int cc) {
    switch (cc) {
    case 75: return 0;  case 72: return 1;  case 73: return 2;  case 74: return 3;
    case 71: return 4;  case 70: return 5;  case 76: return 6;  case 77: return 7;
    case 79: return 11;
    }
    return -1;
}

// Aggiunge un evento MIDI di 3 byte (o 2) alla sequenza atom.
static void pushMidi(LV2_Atom_Sequence *seq, const uint8_t *d, uint32_t n) {
    struct { LV2_Atom_Event ev; uint8_t m[4]; } e;
    e.ev.time.frames = 0;
    e.ev.body.type = kMidiUrid;
    e.ev.body.size = n;
    memcpy(e.m, d, n);
    uint32_t total = lv2_atom_pad_size(sizeof(LV2_Atom_Event) + n);
    if (seq->atom.size + total + sizeof(LV2_Atom_Sequence_Body) > kSeqBytes - sizeof(LV2_Atom)) return;
    memcpy((uint8_t *)LV2_ATOM_CONTENTS(LV2_Atom_Sequence, seq) + seq->atom.size - sizeof(LV2_Atom_Sequence_Body), &e, sizeof(LV2_Atom_Event) + n);
    seq->atom.size += total;
}

static int process(jack_nframes_t nframes, void *) {
    LV2_Atom_Sequence *seq = (LV2_Atom_Sequence *)g_seqbuf;
    seq->atom.type = 0;
    seq->atom.size = sizeof(LV2_Atom_Sequence_Body);
    seq->body.unit = 0;
    seq->body.pad = 0;

    snd_seq_event_t *ev = nullptr;
    while (snd_seq_event_input(g_seq, &ev) >= 0 && ev) {
        uint8_t m[3];
        switch (ev->type) {
        case SND_SEQ_EVENT_NOTEON:
            m[0] = 0x90; m[1] = ev->data.note.note; m[2] = ev->data.note.velocity;
            pushMidi(seq, m, 3); break;
        case SND_SEQ_EVENT_NOTEOFF:
            m[0] = 0x80; m[1] = ev->data.note.note; m[2] = 0;
            pushMidi(seq, m, 3); break;
        case SND_SEQ_EVENT_CONTROLLER: {
            int cc = ev->data.control.param, v = ev->data.control.value & 0x7F;
            if (cc == 10) { g_pan = v; break; }
            int p = ccParam(cc);
            if (p >= 0) { g_fx->setParameter(p, v / 127.0f); break; }
            m[0] = 0xB0; m[1] = cc & 0x7F; m[2] = v;
            pushMidi(seq, m, 3); break;
        }
        case SND_SEQ_EVENT_PGMCHANGE:
            m[0] = 0xC0; m[1] = ev->data.control.value & 0x7F;
            pushMidi(seq, m, 2); break;
        default: break;
        }
    }
    g_fx->setEventInput(seq);
    float *out[2] = {(float *)jack_port_get_buffer(g_out[0], nframes), (float *)jack_port_get_buffer(g_out[1], nframes)};
    g_fx->processReplacing(nullptr, out, (int32_t)nframes);
    // -6,5 dB d'uscita, tarato il 2026-12-19 sul Pi contro FluidSynth (CC7 100, velocity 100: tools/engine_levels.py).
    // Senza, il piano elettrico stava ~7 dB sopra gli altri motori e Autopan/Tremolo superavano il fondo scala.
    // mda ePiano non ha un volume d'uscita da spostare: una moltiplicazione per campione, trascurabile.
    static const float kOutTrim = 0.473f;
    const float tl = std::min(1.f, 2.f * (1.f - g_pan / 127.f)), tr = std::min(1.f, 2.f * (g_pan / 127.f));
    for (jack_nframes_t i = 0; i < nframes; i++) {
        g_panL += (tl - g_panL) * .002f; g_panR += (tr - g_panR) * .002f;
        out[0][i] *= kOutTrim * g_panL; out[1][i] *= kOutTrim * g_panR;
    }
    return 0;
}

static void onSignal(int) { g_run = false; }

int main(int argc, char **argv) {
    std::string name = "EPiano", connect;
    int program = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--program" && i + 1 < argc) program = atoi(argv[++i]);
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else { fprintf(stderr, "uso: epianod [--client NOME] [--program 0-4] [--jack-connect SX,DX]\n"); return 2; }
    }

    g_client = jack_client_open(name.c_str(), JackNoStartServer, nullptr);
    if (!g_client) { fprintf(stderr, "epianod: JACK non raggiungibile\n"); return 1; }
    g_out[0] = jack_port_register(g_client, "out_l", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_r", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);

    if (snd_seq_open(&g_seq, "default", SND_SEQ_OPEN_INPUT, SND_SEQ_NONBLOCK) < 0) {
        fprintf(stderr, "epianod: ALSA seq non disponibile\n"); return 1;
    }
    snd_seq_set_client_name(g_seq, name.c_str());
    if (snd_seq_create_simple_port(g_seq, name.c_str(), SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
                                   SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION) < 0) {
        fprintf(stderr, "epianod: porta ALSA non creata\n"); return 1;
    }

    g_fx = (mdaEPiano *)createEffectInstance(dummyMaster);
    g_fx->setMidiEventType(kMidiUrid);
    g_fx->setSampleRate((float)jack_get_sample_rate(g_client));
    if (program > 0 && program < NPROGS) g_fx->setProgram(program);
    g_fx->resume();

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "epianod: attivazione JACK fallita\n"); return 1; }

    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "epianod: pronto (%s, %u Hz)\n", name.c_str(), jack_get_sample_rate(g_client));

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    while (g_run) usleep(200000);
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
