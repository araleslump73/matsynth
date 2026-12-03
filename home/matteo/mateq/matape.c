/* matape - suona le tracce audio del sequencer di MatSynth su JACK, a tempo con il trasporto. Lo avvia e lo
 * comanda audio_tracks.py; gira solo quando il progetto ha tracce audio. Il lavoro sui file e' in tape.h.
 *
 *   matape [--name matape]
 *
 * Comandi da standard input, uno per riga (tracce 0..7, tempi in secondi sulla timeline del brano):
 *   load <traccia> <inizio> <percorso>   WAV 16 bit alla frequenza di JACK; <inizio> puo' essere negativo
 *   move <traccia> <inizio>
 *   clear <traccia>
 *   gain <traccia> <0..4>                0 = muta; ha effetto subito
 *   loop <inizio> <fine>                 "loop 0 0" = nessun loop
 *   arm <posizione>                      prepara il buffer: il play successivo da li' non aspetta la SD
 *   play <istante> <posizione>           "all'istante <istante> di CLOCK_MONOTONIC suona <posizione>"
 *   stop
 *   quit                                 (o fine dello standard input)
 * load, move, clear e loop fermano la riproduzione.
 *
 * Standard output:
 *   ready <frequenza> <scarto_us>        scarto_us = CLOCK_MONOTONIC - orologio di JACK
 *   loaded <traccia> <fotogrammi> <canali>  |  error <traccia> <motivo>
 *   armed <posizione>
 *   stat <istante> <fotogrammi_suonati> <fotogrammi_persi>     circa una volta al secondo mentre suona
 * Uscita: 0 bene, 1 avvio non riuscito, 3 JACK fermato. */
#include <jack/jack.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <sys/mman.h>
#include <time.h>

#include "tape.h"

enum { STOPPED, WAITING, PLAYING, STOPPING };

static jack_client_t *g_client;
static jack_port_t *g_out[2];
static tape_t g_tape;
static atomic_int g_state, g_shutdown;
static atomic_ulong g_cycles, g_played;
static int64_t g_anchor_us;                 /* istante di partenza nell'orologio di JACK; scritto con l'audio fermo */
static uint32_t g_rate;
static volatile sig_atomic_t g_signal;

static int process(jack_nframes_t n, void *arg) {
    (void)arg;
    float *l = jack_port_get_buffer(g_out[0], n), *r = jack_port_get_buffer(g_out[1], n);
    int state = atomic_load(&g_state);
    uint32_t from = 0;
    if (state == WAITING) {
        jack_nframes_t frame;
        jack_time_t now_us, next_us;
        float period_us;
        if (jack_get_cycle_times(g_client, &frame, &now_us, &next_us, &period_us)) now_us = jack_get_time();
        int64_t until = llround((double)(g_anchor_us - (int64_t)now_us) * (double)g_rate / 1e6);
        if (until >= (int64_t)n) {
            from = n;                                               /* non ancora */
        } else {
            if (until > 0) from = (uint32_t)until;                  /* parte dentro questo periodo */
            else tape_skip(&g_tape, (uint32_t)-until);              /* in ritardo: si salta avanti, resta a tempo */
            int expected = WAITING;
            atomic_compare_exchange_strong(&g_state, &expected, PLAYING);
            state = PLAYING;
        }
    }
    if (state == STOPPED || (state == WAITING)) {
        memset(l, 0, n * sizeof *l);
        memset(r, 0, n * sizeof *r);
    } else if (state == STOPPING) {
        tape_mix(&g_tape, l, r, n, 1.0f, 0.0f);                     /* un periodo di dissolvenza */
        atomic_store(&g_state, STOPPED);
    } else {
        memset(l, 0, from * sizeof *l);
        memset(r, 0, from * sizeof *r);
        tape_mix(&g_tape, l + from, r + from, n - from, 1.0f, 1.0f);
        atomic_fetch_add(&g_played, n - from);
    }
    atomic_fetch_add(&g_cycles, 1);
    return 0;
}

static void on_shutdown(void *arg) { (void)arg; atomic_store(&g_shutdown, 1); }
static void on_signal(int s) { (void)s; g_signal = 1; }

static int64_t monotonic_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

static int64_t clock_offset_us(void) { return monotonic_us() - (int64_t)jack_get_time(); }

static void nap_ms(int ms) {
    struct timespec ts = { ms / 1000, (long)(ms % 1000) * 1000000L };
    nanosleep(&ts, NULL);
}

/* Ferma il lato audio e aspetta che non tocchi piu' il buffer. */
static void halt(void) {
    int state = atomic_load(&g_state);
    if (state == STOPPED) return;
    unsigned long seen = atomic_load(&g_cycles);
    atomic_store(&g_state, state == PLAYING ? STOPPING : STOPPED);
    for (int i = 0; i < 200 && !atomic_load(&g_shutdown); i++) {
        if (atomic_load(&g_state) == STOPPED && atomic_load(&g_cycles) >= seen + 2) break;
        nap_ms(2);
    }
    atomic_store(&g_state, STOPPED);
}

static int64_t frames_of(double seconds) { return llround(seconds * (double)g_rate); }

static int g_armed;                        /* il buffer parte da g_armed_pos e nessuno l'ha consumato */
static int64_t g_armed_pos;

static void arm(int64_t pos) {
    halt();
    if (g_armed && g_armed_pos == pos) return;
    tape_reset(&g_tape, pos);
    while (tape_fill(&g_tape)) { }
    g_armed = 1;
    g_armed_pos = pos;
}

static void changed(void) { halt(); g_armed = 0; }

static void command(char *line) {
    char verb[8] = { 0 };
    int used = 0, i = -1;
    double a = 0, b = 0;
    if (sscanf(line, "%7s%n", verb, &used) != 1) return;
    char *rest = line + used;
    if (!strcmp(verb, "load")) {
        int path_at = 0;
        if (sscanf(rest, "%d %lf %n", &i, &a, &path_at) != 2 || i < 0 || i >= TAPE_SLOTS || !rest[path_at]) return;
        changed();
        const char *why = tape_load(&g_tape, i, rest + path_at, frames_of(a), g_rate);
        if (why) printf("error %d %s\n", i, why);
        else printf("loaded %d %lld %d\n", i, (long long)g_tape.slot[i].frames, g_tape.slot[i].channels);
    } else if (!strcmp(verb, "move")) {
        if (sscanf(rest, "%d %lf", &i, &a) != 2 || i < 0 || i >= TAPE_SLOTS) return;
        changed();
        g_tape.slot[i].start = frames_of(a);
    } else if (!strcmp(verb, "clear")) {
        if (sscanf(rest, "%d", &i) != 1 || i < 0 || i >= TAPE_SLOTS) return;
        changed();
        tape_unload(&g_tape, i);
    } else if (!strcmp(verb, "gain")) {
        if (sscanf(rest, "%d %lf", &i, &a) != 2 || i < 0 || i >= TAPE_SLOTS || !(a >= 0 && a <= 4)) return;
        atomic_store(&g_tape.gain[i], (float)a);
    } else if (!strcmp(verb, "loop")) {
        if (sscanf(rest, "%lf %lf", &a, &b) != 2) return;
        int64_t s = frames_of(a), e = frames_of(b);
        if (e - s < (int64_t)TAPE_CHUNK / 4) s = e = 0;              /* nessun loop (o troppo corto per averne uno) */
        if (s == g_tape.loop_start && e == g_tape.loop_end) return;
        changed();
        g_tape.loop_start = s;
        g_tape.loop_end = e;
    } else if (!strcmp(verb, "arm")) {
        if (sscanf(rest, "%lf", &a) != 1) return;
        arm(frames_of(a));
        printf("armed %.6f\n", a);
    } else if (!strcmp(verb, "play")) {
        if (sscanf(rest, "%lf %lf", &a, &b) != 2) return;
        arm(frames_of(b));
        tape_snap_gains(&g_tape);
        g_armed = 0;
        g_anchor_us = llround(a * 1e6) - clock_offset_us();
        atomic_store(&g_played, 0);
        atomic_store(&g_tape.underruns, 0);
        atomic_store(&g_state, WAITING);
    } else if (!strcmp(verb, "stop")) {
        halt();
        g_armed = 0;
    }
}

int main(int argc, char **argv) {
    const char *name = "matape";
    if (argc == 3 && !strcmp(argv[1], "--name")) name = argv[2];
    else if (argc != 1) { fprintf(stderr, "uso: matape [--name NOME]\n"); return 1; }

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);
    setvbuf(stdout, NULL, _IOLBF, 0);

    jack_status_t status;
    g_client = jack_client_open(name, JackNoStartServer, &status);
    if (!g_client) { fprintf(stderr, "matape: JACK non raggiungibile (stato %d)\n", (int)status); return 1; }
    g_rate = jack_get_sample_rate(g_client);
    if (tape_init(&g_tape)) { fprintf(stderr, "matape: memoria insufficiente\n"); return 1; }
    if (mlock(g_tape.ring, (size_t)TAPE_RING_FRAMES * TAPE_WIDTH * sizeof(int16_t))) perror("matape: mlock");
    g_out[0] = jack_port_register(g_client, "out_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    if (!g_out[0] || !g_out[1]) {
        fprintf(stderr, "matape: porte JACK non registrate (limite di porte di jackd raggiunto?)\n");
        return 1;
    }
    jack_set_process_callback(g_client, process, NULL);
    jack_on_shutdown(g_client, on_shutdown, NULL);
    if (jack_activate(g_client)) { fprintf(stderr, "matape: attivazione fallita\n"); return 1; }
    printf("ready %u %lld\n", g_rate, (long long)clock_offset_us());

    char buf[4096];
    size_t len = 0;
    int quit = 0;
    int64_t last_stat = 0;
    while (!quit && !g_signal && !atomic_load(&g_shutdown)) {
        int playing = atomic_load(&g_state) != STOPPED;
        /* fermo e con il buffer pronto non c'e' niente da fare: si aspetta un comando senza consumare CPU */
        struct pollfd p = { STDIN_FILENO, POLLIN, 0 };
        if (poll(&p, 1, playing ? 10 : 250) > 0) {
            ssize_t got = read(STDIN_FILENO, buf + len, sizeof buf - 1 - len);
            if (got <= 0) quit = 1;
            else {
                len += (size_t)got;
                char *start = buf, *end;
                while ((end = memchr(start, '\n', len - (size_t)(start - buf)))) {
                    *end = 0;
                    if (!strcmp(start, "quit")) { quit = 1; break; }
                    command(start);
                    start = end + 1;
                }
                len -= (size_t)(start - buf);
                memmove(buf, start, len);
                if (len >= sizeof buf - 1) len = 0;                  /* riga assurda: si scarta */
            }
        }
        if (atomic_load(&g_state) != STOPPED) {
            while (tape_fill(&g_tape)) { }
            int64_t now = monotonic_us();
            if (atomic_load(&g_state) == PLAYING && now - last_stat >= 1000000) {
                last_stat = now;
                printf("stat %.6f %lu %lu\n", (double)now / 1e6, (unsigned long)atomic_load(&g_played),
                       (unsigned long)atomic_load(&g_tape.underruns));
            }
        }
    }
    int lost = atomic_load(&g_shutdown);
    if (!lost) {
        halt();
        jack_deactivate(g_client);
        jack_client_close(g_client);
    }
    tape_free(&g_tape);
    return lost ? 3 : 0;
}
