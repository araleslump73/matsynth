/* matrec - registra in un WAV (PCM 16 bit stereo) quello che suona su JACK. Lo avvia MatSynth
 * (audio_export.py) per la durata di un'esportazione; fuori da li' non gira.
 *
 *   matrec --out FILE --left PORTA [--left PORTA..] --right PORTA [--right PORTA..] [--max-seconds N]
 *          [--gain-left G] [--gain-right G]      (0..2: per esempio 0.5 su un lato che somma sinistra e destra)
 *
 * Le porte indicate (uscite di FluidSynth, Mug-73, mateq) si collegano ai suoi ingressi in_L/in_R: JACK le
 * somma. E' un client a parte: se si guasta l'audio dal vivo non ne risente.
 *
 * Controllo da standard input, una parola per riga:  go  = comincia a scrivere;  stop (o fine del file)  =
 * chiude il WAV ed esce. Cosi', se muore chi lo ha avviato, il file si chiude comunque.
 * Standard output:  "ready <frequenza>"  quando e' collegato, poi alla fine
 *   "done frames=N rate=R dropped=D clipped=C peak=P limit=0|1"
 * Uscita: 0 bene, 1 avvio non riuscito, 3 JACK fermato, 4 scrittura non riuscita.
 *
 * Il thread audio di JACK copia soltanto in un ringbuffer; su disco scrive il thread principale. */
#include <errno.h>
#include <jack/jack.h>
#include <jack/ringbuffer.h>
#include <poll.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "wav.h"

#define RING_SECONDS 8                  /* la scheda SD puo' fermarsi per centinaia di ms */
#define CHUNK 256
#define MAX_SOURCES 8

static jack_port_t *g_in[2];
static jack_ringbuffer_t *g_ring;
static atomic_int g_writing, g_shutdown;
static atomic_ulong g_dropped;
static float g_gain[2] = { 1.0f, 1.0f };
static volatile sig_atomic_t g_signal;

static int process(jack_nframes_t n, void *arg) {
    (void)arg;
    if (!atomic_load(&g_writing)) return 0;
    const float *l = jack_port_get_buffer(g_in[0], n), *r = jack_port_get_buffer(g_in[1], n);
    if (jack_ringbuffer_write_space(g_ring) < (size_t)n * 2 * sizeof(float)) {
        atomic_fetch_add(&g_dropped, n);                    /* disco troppo lento: si perde il blocco, non l'audio */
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

static void on_shutdown(void *arg) { (void)arg; atomic_store(&g_shutdown, 1); }
static void on_signal(int s) { (void)s; g_signal = 1; }

/* Dal ringbuffer al file. -> 0 bene, -1 scrittura non riuscita. */
static int drain(FILE *f, wav_stats_t *st, uint64_t *frames, uint64_t max_frames) {
    float in[CHUNK * 2];
    uint8_t out[CHUNK * WAV_BYTES_PER_FRAME];
    for (;;) {
        size_t avail = jack_ringbuffer_read_space(g_ring) / (2 * sizeof(float));
        if (!avail) return 0;
        size_t k = avail < CHUNK ? avail : CHUNK;
        jack_ringbuffer_read(g_ring, (char *)in, k * 2 * sizeof(float));
        if (*frames + k > max_frames) k = (size_t)(max_frames - *frames);     /* oltre il tetto si scarta */
        for (size_t i = 0; i < k * 2; i++) wav_le16(out + 2 * i, (uint16_t)wav_sample(in[i] * g_gain[i & 1], st));
        if (k && fwrite(out, WAV_BYTES_PER_FRAME, k, f) != k) return -1;
        *frames += k;
    }
}

static int usage(const char *why) {
    fprintf(stderr, "matrec: %s\nuso: matrec --out FILE --left PORTA --right PORTA [--max-seconds N]\n", why);
    return 1;
}

int main(int argc, char **argv) {
    const char *out = NULL, *name = "matrec";
    const char *src[2][MAX_SOURCES];
    int n_src[2] = { 0, 0 };
    long max_seconds = 3600;
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 >= argc) return usage("valore mancante");
        if (!strcmp(argv[i], "--out")) out = argv[i + 1];
        else if (!strcmp(argv[i], "--name")) name = argv[i + 1];
        else if (!strcmp(argv[i], "--max-seconds")) max_seconds = atol(argv[i + 1]);
        else if (!strcmp(argv[i], "--gain-left")) g_gain[0] = strtof(argv[i + 1], NULL);
        else if (!strcmp(argv[i], "--gain-right")) g_gain[1] = strtof(argv[i + 1], NULL);
        else if (!strcmp(argv[i], "--left") || !strcmp(argv[i], "--right")) {
            int side = argv[i][2] == 'r';
            if (n_src[side] >= MAX_SOURCES) return usage("troppe sorgenti");
            src[side][n_src[side]++] = argv[i + 1];
        } else return usage("argomento sconosciuto");
    }
    if (!out || (!n_src[0] && !n_src[1])) return usage("servono --out e almeno una sorgente");
    for (int side = 0; side < 2; side++)
        if (!(g_gain[side] >= 0.0f && g_gain[side] <= 2.0f)) return usage("--gain da 0 a 2");
    if (max_seconds < 1 || max_seconds > 6 * 3600) return usage("--max-seconds da 1 a 21600");

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);

    jack_status_t status;
    jack_client_t *c = jack_client_open(name, JackNoStartServer, &status);
    if (!c) { fprintf(stderr, "matrec: JACK non raggiungibile (stato %d)\n", (int)status); return 1; }
    uint32_t rate = jack_get_sample_rate(c);
    g_ring = jack_ringbuffer_create((size_t)rate * RING_SECONDS * 2 * sizeof(float));
    if (!g_ring) { fprintf(stderr, "matrec: memoria insufficiente\n"); return 1; }
    jack_ringbuffer_mlock(g_ring);
    g_in[0] = jack_port_register(c, "in_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    g_in[1] = jack_port_register(c, "in_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    if (!g_in[0] || !g_in[1]) {
        fprintf(stderr, "matrec: porte JACK non registrate (limite di porte di jackd raggiunto?)\n");
        return 1;
    }
    jack_set_process_callback(c, process, NULL);
    jack_on_shutdown(c, on_shutdown, NULL);

    FILE *f = fopen(out, "wb");
    uint8_t header[WAV_HEADER_BYTES];
    wav_header(header, rate, 0);
    if (!f || fwrite(header, 1, sizeof header, f) != sizeof header) {
        fprintf(stderr, "matrec: %s: %s\n", out, strerror(errno));
        return 4;
    }
    if (jack_activate(c)) { fprintf(stderr, "matrec: attivazione fallita\n"); return 1; }
    for (int side = 0; side < 2; side++) {
        for (int i = 0; i < n_src[side]; i++) {
            int r = jack_connect(c, src[side][i], jack_port_name(g_in[side]));
            if (r && r != EEXIST) {
                fprintf(stderr, "matrec: collegamento di %s non riuscito\n", src[side][i]);
                return 1;
            }
        }
    }
    printf("ready %u\n", rate);
    fflush(stdout);

    wav_stats_t st = { 22222u, 0, 0.0f };
    uint64_t frames = 0, max_frames = (uint64_t)rate * (uint64_t)max_seconds;
    char line[64];
    size_t len = 0;
    int stop = 0, failed = 0;
    while (!stop) {
        struct pollfd p = { STDIN_FILENO, POLLIN, 0 };
        if (poll(&p, 1, 20) > 0) {
            char buf[64];
            ssize_t r = read(STDIN_FILENO, buf, sizeof buf);
            if (r == 0 || (r < 0 && errno != EINTR && errno != EAGAIN)) stop = 1;
            for (ssize_t i = 0; i < r; i++) {
                if (buf[i] != '\n') { if (len < sizeof line - 1) line[len++] = buf[i]; continue; }
                line[len] = 0;
                len = 0;
                if (!strcmp(line, "go")) atomic_store(&g_writing, 1);
                else if (!strcmp(line, "stop")) stop = 1;
            }
        }
        if (drain(f, &st, &frames, max_frames)) { failed = 1; break; }
        if (g_signal || atomic_load(&g_shutdown) || frames >= max_frames) stop = 1;
    }
    atomic_store(&g_writing, 0);
    int lost = atomic_load(&g_shutdown);
    if (!lost) jack_deactivate(c);
    if (!failed && drain(f, &st, &frames, max_frames)) failed = 1;
    wav_header(header, rate, (uint32_t)frames);
    if (!failed && (fseek(f, 0, SEEK_SET) || fwrite(header, 1, sizeof header, f) != sizeof header)) failed = 1;
    if (fclose(f)) failed = 1;
    if (!lost) jack_client_close(c);

    if (failed) { fprintf(stderr, "matrec: scrittura non riuscita: %s\n", strerror(errno)); return 4; }
    printf("done frames=%llu rate=%u dropped=%lu clipped=%llu peak=%.4f limit=%d\n",
           (unsigned long long)frames, rate, (unsigned long)atomic_load(&g_dropped),
           (unsigned long long)st.clipped, (double)st.peak, frames >= max_frames);
    fflush(stdout);
    return lost ? 3 : 0;
}
