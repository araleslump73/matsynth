/* matlisten - manda in rete (su standard output) quello che esce dalle casse del Pi, per ascoltarlo dal browser
 * di un altro computer ("Ascolta sul PC"). Lo avvia MatSynth (listen_stream.py) solo mentre qualcuno ascolta:
 * quando il browser si scollega, la scrittura su stdout fallisce e matlisten esce. Se muore chi lo ha avviato,
 * esce anche lui (PR_SET_PDEATHSIG). Fuori dall'ascolto non gira.
 *
 *   matlisten [--left PORTA] [--right PORTA] [--format pcm|opus] [--kbps N] [--name NOME]
 *
 * --left/--right: le porte di cui fare da "specchio" (default system:playback_1 e _2, le casse). Tutto cio' che
 *   e' collegato li' si collega anche a in_L/in_R di matlisten; se i collegamenti cambiano (Collegamenti, effetti)
 *   lo specchio si aggiorna da solo.
 * --format pcm  (default): "MLPC" + frequenza (u32 LE), poi PCM 16 bit stereo LE alla frequenza di JACK.
 *          Nessuna codifica: CPU quasi zero, circa 1,5 Mbit/s a 48 kHz.
 * --format opus: flusso Ogg Opus (audio/ogg) a 48 kHz, riproducibile da un <audio>. --kbps 16..256 (default 96).
 *          Poca banda, un po' di CPU (complessita' bassa, pensata per il Cortex-A53).
 * Uscita: 0 fine normale (stdout chiuso o segnale), 1 avvio non riuscito, 3 JACK fermato.
 *
 * Il thread audio di JACK copia soltanto in un ringbuffer; conversione, codifica e scrittura le fa il thread
 * principale. */
#include <errno.h>
#include <jack/jack.h>
#include <jack/ringbuffer.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <time.h>
#include <unistd.h>

#ifdef MATLISTEN_OPUS
#include <opus/opus.h>
#endif

#include "listen_ogg.h"

#define RING_SECONDS 2
#define CHUNK 256
#define OPUS_RATE 48000
#define OPUS_FRAME 960                  /* 20 ms a 48 kHz */
#define PACKETS_PER_PAGE 3              /* una pagina Ogg ogni 60 ms */

static jack_client_t *g_client;
static jack_port_t *g_in[2];
static jack_ringbuffer_t *g_ring;
static atomic_int g_shutdown, g_graph_changed = 1;
static atomic_ulong g_dropped;
static volatile sig_atomic_t g_signal;

static int process(jack_nframes_t n, void *arg) {
    (void)arg;
    const float *l = jack_port_get_buffer(g_in[0], n), *r = jack_port_get_buffer(g_in[1], n);
    if (jack_ringbuffer_write_space(g_ring) < (size_t)n * 2 * sizeof(float)) {
        atomic_fetch_add(&g_dropped, n);                    /* rete ferma: si perde il blocco, non l'audio */
        return 0;
    }
    float buf[CHUNK * 2];
    for (jack_nframes_t done = 0; done < n;) {
        jack_nframes_t k = n - done < CHUNK ? n - done : CHUNK;
        for (jack_nframes_t i = 0; i < k; i++) {
            buf[2 * i] = l[done + i];
            buf[2 * i + 1] = r[done + i];
        }
        jack_ringbuffer_write(g_ring, (const char *)buf, k * 2 * sizeof(float));
        done += k;
    }
    return 0;
}

static int on_graph(void *arg) { (void)arg; atomic_store(&g_graph_changed, 1); return 0; }
static void on_shutdown(void *arg) { (void)arg; atomic_store(&g_shutdown, 1); }
static void on_signal(int s) { (void)s; g_signal = 1; }

/* ── Specchio: in_X riceve esattamente cio' che arriva a `target` ── */
static int in_list(const char **list, const char *name) {
    for (int i = 0; list && list[i]; i++)
        if (!strcmp(list[i], name)) return 1;
    return 0;
}

static void mirror(const char *target, jack_port_t *mine) {
    jack_port_t *t = jack_port_by_name(g_client, target);
    const char **want = t ? jack_port_get_all_connections(g_client, t) : NULL;
    const char **have = jack_port_get_all_connections(g_client, mine);
    const char *me = jack_port_name(mine);
    for (int i = 0; want && want[i]; i++)
        if (!in_list(have, want[i])) jack_connect(g_client, want[i], me);
    for (int i = 0; have && have[i]; i++)
        if (!in_list(want, have[i])) jack_disconnect(g_client, have[i], me);
    if (want) jack_free(want);
    if (have) jack_free(have);
}

/* ── Scrittura su stdout: tutto o niente (il browser se ne e' andato) ── */
static int write_all(const void *p, size_t n) {
    const uint8_t *b = p;
    while (n) {
        ssize_t w = write(STDOUT_FILENO, b, n);
        if (w < 0) { if (errno == EINTR) continue; return -1; }
        b += w;
        n -= (size_t)w;
    }
    return 0;
}

static inline int16_t to16(float x) {
    if (x > 1.0f) x = 1.0f;
    else if (x < -1.0f) x = -1.0f;
    return (int16_t)(x * 32767.0f);
}

static int pump_pcm(void) {
    float in[CHUNK * 2];
    uint8_t out[CHUNK * 4];
    for (;;) {
        size_t k = jack_ringbuffer_read_space(g_ring) / (2 * sizeof(float));
        if (!k) return 0;
        if (k > CHUNK) k = CHUNK;
        jack_ringbuffer_read(g_ring, (char *)in, k * 2 * sizeof(float));
        for (size_t i = 0; i < k * 2; i++) {
            uint16_t v = (uint16_t)to16(in[i]);
            out[2 * i] = (uint8_t)v;
            out[2 * i + 1] = (uint8_t)(v >> 8);
        }
        if (write_all(out, k * 4)) return -1;
    }
}

#ifdef MATLISTEN_OPUS
/* Ricampionamento lineare verso 48 kHz (solo se JACK non gira a 48 kHz: per l'ascolto basta). */
typedef struct { double step, pos; float prev[2]; int primed; } resamp_t;

static OpusEncoder *g_enc;
static float g_frame[OPUS_FRAME * 2];
static int g_fill;
static ogg_stream_t g_ogg;
static uint8_t g_pkt[PACKETS_PER_PAGE][1500];
static int g_pkt_len[PACKETS_PER_PAGE], g_pkts;
static uint64_t g_granule;

static int flush_page(void) {
    if (!g_pkts) return 0;
    uint8_t page[OGG_MAX_PAGE];
    const uint8_t *pk[PACKETS_PER_PAGE];
    for (int i = 0; i < g_pkts; i++) pk[i] = g_pkt[i];
    size_t n = ogg_page(&g_ogg, page, pk, g_pkt_len, g_pkts, g_granule, 0);
    g_pkts = 0;
    return write_all(page, n);
}

static int push_frame_sample(float l, float r) {
    g_frame[2 * g_fill] = l;
    g_frame[2 * g_fill + 1] = r;
    if (++g_fill < OPUS_FRAME) return 0;
    g_fill = 0;
    int n = opus_encode_float(g_enc, g_frame, OPUS_FRAME, g_pkt[g_pkts], (opus_int32)sizeof g_pkt[0]);
    if (n < 0) return 0;                                    /* frame perso: meglio che fermare l'ascolto */
    g_pkt_len[g_pkts++] = n;
    g_granule += OPUS_FRAME;
    return g_pkts == PACKETS_PER_PAGE ? flush_page() : 0;
}

static int pump_opus(resamp_t *rs) {
    float in[CHUNK * 2];
    for (;;) {
        size_t k = jack_ringbuffer_read_space(g_ring) / (2 * sizeof(float));
        if (!k) return 0;
        if (k > CHUNK) k = CHUNK;
        jack_ringbuffer_read(g_ring, (char *)in, k * 2 * sizeof(float));
        for (size_t i = 0; i < k; i++) {
            float l = in[2 * i], r = in[2 * i + 1];
            if (rs->step == 1.0) {
                if (push_frame_sample(l, r)) return -1;
                continue;
            }
            if (!rs->primed) { rs->prev[0] = l; rs->prev[1] = r; rs->primed = 1; continue; }
            while (rs->pos < 1.0) {                         /* uscite tra il campione precedente e questo */
                float a = (float)rs->pos;
                if (push_frame_sample(rs->prev[0] + (l - rs->prev[0]) * a, rs->prev[1] + (r - rs->prev[1]) * a))
                    return -1;
                rs->pos += rs->step;
            }
            rs->pos -= 1.0;
            rs->prev[0] = l;
            rs->prev[1] = r;
        }
    }
}

static int opus_start(int kbps) {
    int e;
    g_enc = opus_encoder_create(OPUS_RATE, 2, OPUS_APPLICATION_AUDIO, &e);
    if (!g_enc) { fprintf(stderr, "matlisten: codificatore Opus non creato (%d)\n", e); return -1; }
    opus_encoder_ctl(g_enc, OPUS_SET_BITRATE(kbps * 1000));
    opus_encoder_ctl(g_enc, OPUS_SET_COMPLEXITY(3));        /* Pi Zero 2 W: qualita' ottima gia' a 3 */
    opus_encoder_ctl(g_enc, OPUS_SET_SIGNAL(OPUS_SIGNAL_MUSIC));
    opus_int32 skip = 0;
    opus_encoder_ctl(g_enc, OPUS_GET_LOOKAHEAD(&skip));
    ogg_stream_init(&g_ogg, (uint32_t)time(NULL) ^ (uint32_t)getpid());
    uint8_t head[OPUS_HEAD_BYTES], tags[64], page[OGG_MAX_PAGE];
    size_t nt = opus_tags(tags, sizeof tags, "matlisten");
    const uint8_t *p1[1] = { head }, *p2[1] = { tags };
    int l1[1] = { (int)opus_head(head, 2, (uint16_t)skip, OPUS_RATE) }, l2[1] = { (int)nt };
    size_t n = ogg_page(&g_ogg, page, p1, l1, 1, 0, OGG_BOS);
    if (write_all(page, n)) return -1;
    n = ogg_page(&g_ogg, page, p2, l2, 1, 0, 0);
    return write_all(page, n);
}
#endif

static int usage(const char *why) {
    fprintf(stderr, "matlisten: %s\nuso: matlisten [--left PORTA] [--right PORTA] [--format pcm|opus] [--kbps N]\n", why);
    return 1;
}

int main(int argc, char **argv) {
    const char *target[2] = { "system:playback_1", "system:playback_2" }, *name = "matlisten", *format = "pcm";
    int kbps = 96;
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 >= argc) return usage("valore mancante");
        if (!strcmp(argv[i], "--left")) target[0] = argv[i + 1];
        else if (!strcmp(argv[i], "--right")) target[1] = argv[i + 1];
        else if (!strcmp(argv[i], "--name")) name = argv[i + 1];
        else if (!strcmp(argv[i], "--format")) format = argv[i + 1];
        else if (!strcmp(argv[i], "--kbps")) kbps = atoi(argv[i + 1]);
        else return usage("argomento sconosciuto");
    }
    int opus = !strcmp(format, "opus");
    if (!opus && strcmp(format, "pcm")) return usage("--format pcm oppure opus");
#ifndef MATLISTEN_OPUS
    if (opus) return usage("compilato senza Opus");
#endif
    if (kbps < 16 || kbps > 256) return usage("--kbps da 16 a 256");

    prctl(PR_SET_PDEATHSIG, SIGTERM);                       /* muore MatSynth -> muore anche l'ascolto */
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);                               /* browser scollegato: write() da' EPIPE */

    jack_status_t status;
    g_client = jack_client_open(name, JackNoStartServer, &status);
    if (!g_client) { fprintf(stderr, "matlisten: JACK non raggiungibile (stato %d)\n", (int)status); return 1; }
    uint32_t rate = jack_get_sample_rate(g_client);
    g_ring = jack_ringbuffer_create((size_t)rate * RING_SECONDS * 2 * sizeof(float));
    if (!g_ring) { fprintf(stderr, "matlisten: memoria insufficiente\n"); return 1; }
    jack_ringbuffer_mlock(g_ring);
    g_in[0] = jack_port_register(g_client, "in_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    g_in[1] = jack_port_register(g_client, "in_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    if (!g_in[0] || !g_in[1]) { fprintf(stderr, "matlisten: porte JACK non registrate\n"); return 1; }
    jack_set_process_callback(g_client, process, NULL);
    jack_set_graph_order_callback(g_client, on_graph, NULL);
    jack_on_shutdown(g_client, on_shutdown, NULL);

#ifdef MATLISTEN_OPUS
    resamp_t rs = { (double)rate / OPUS_RATE, 0.0, { 0, 0 }, 0 };
    if (opus && opus_start(kbps)) return 1;
#endif
    if (!opus) {
        uint8_t h[8] = { 'M', 'L', 'P', 'C', (uint8_t)rate, (uint8_t)(rate >> 8), (uint8_t)(rate >> 16), (uint8_t)(rate >> 24) };
        if (write_all(h, sizeof h)) return 1;
    }
    if (jack_activate(g_client)) { fprintf(stderr, "matlisten: attivazione fallita\n"); return 1; }

    int failed = 0;
    const struct timespec tick = { 0, 10 * 1000 * 1000 };   /* 10 ms */
    while (!g_signal && !atomic_load(&g_shutdown)) {
        if (atomic_exchange(&g_graph_changed, 0)) {
            mirror(target[0], g_in[0]);
            mirror(target[1], g_in[1]);
        }
#ifdef MATLISTEN_OPUS
        if (opus ? pump_opus(&rs) : pump_pcm()) { failed = 1; break; }
#else
        if (pump_pcm()) { failed = 1; break; }
#endif
        nanosleep(&tick, NULL);
    }
    int lost = atomic_load(&g_shutdown);
    if (!lost) jack_client_close(g_client);
    fprintf(stderr, "matlisten: fine (%s) dropped=%lu\n", failed ? "ascoltatore scollegato" : lost ? "JACK fermato" : "segnale",
            (unsigned long)atomic_load(&g_dropped));
    return lost ? 3 : 0;
}
