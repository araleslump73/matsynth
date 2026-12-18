/* matape - suona e registra le tracce audio del sequencer di MatSynth su JACK, a tempo con il trasporto. Lo avvia
 * e lo comanda audio_tracks.py; gira solo quando serve. Il lavoro sui file e' in tape.h.
 *
 *   matape [--name matape]
 *   matape --peaks FILE.wav FILE.peaks       solo i picchi per la forma d'onda (senza JACK), poi esce
 *
 * Comandi da standard input, uno per riga (tracce 0..7, tempi in secondi):
 *   clear <traccia>                          toglie le clip della traccia
 *   clip <traccia> <inizio> <nel_file> <durata> <percorso>      WAV 16 bit alla frequenza di JACK
 *   gain <traccia> <0..4>                    0 = muta; ha effetto subito
 *   eq <traccia> <bassi> <medi> <alti>       dB da -12 a 12; ha effetto subito (EQ a 3 bande di una volta, peq_set_legacy)
 *   peq <traccia> <v1> ... <v18>             EQ parametrico (peq.h) con 18 valori normalizzati 0..1; meno valori = il resto di fabbrica
 *   aux <n>                                  n = 0..4 bus di send attivi: porte aux<k>_L / aux<k>_R per k < n (le altre
 *                                            non esistono); all'avvio 0. Risponde "aux <n>" a porte pronte
 *   direct <maschera>                        tracce (bit i = traccia i) con uscita propria: porte t<i>_L / t<i>_R, e la
 *                                            traccia non e' piu' nel mix out_L/R (volume, EQ, ascolto dell'ingresso e send
 *                                            restano quelli della traccia). 0 = nessuna; all'avvio 0. Risponde "direct <m>"
 *   send <traccia> <k> <0..1>                livello della traccia verso il bus k (0..3), DOPO volume ed EQ (muta =
 *                                            niente send); ha effetto subito, senza scatti. Il click non va nei bus
 *   loop <inizio> <fine>                     "loop 0 0" = nessun loop
 *   arm <posizione>                          prepara il buffer: il play successivo da li' non aspetta la SD
 *   monitor <0|1> [<traccia> <canali 1|2>]   misura il livello dell'ingresso; con la traccia lo fa anche sentire
 *                                            (uscita e send con volume, EQ e send di quella traccia), sempre
 *   rec <canali 1|2> <percorso>              il play successivo registra l'ingresso (in_L, e in_R se stereo)
 *   play <istante> <posizione>               "all'istante <istante> di CLOCK_MONOTONIC suona <posizione>"
 *   stop
 *   click <istante> <accento 0..2>           un click a quell'istante di CLOCK_MONOTONIC (uscita "click"), anche
 *                                            a riproduzione ferma (preconteggio); in ordine di tempo
 *   clickclear                               toglie i click non ancora suonati
 *   clickgain <0..2>                         volume del click
 *   clicksound <n>                           suono (click.h CLICK_SOUNDS)
 *   quit                                     (o fine dello standard input)
 * clear, clip e loop fermano la riproduzione.
 *
 * Standard output:
 *   ready <frequenza> <scarto_us> click      scarto_us = CLOCK_MONOTONIC - orologio di JACK
 *   aux <n>                                  bus di send attivi, dopo il comando aux
 *   direct <maschera>                        tracce con uscita propria, dopo il comando direct
 *   armed <posizione>
 *   recorded <fotogrammi> <latenza> <frequenza> <picco> <persi>   dopo lo stop di una registrazione; la latenza e'
 *                                            uscita + ingresso in fotogrammi, secondo JACK
 *   level <picco>                            ingresso (0..1), qualche volta al secondo con monitor 1
 *   stat <istante> <fotogrammi_suonati> <fotogrammi_persi>        circa una volta al secondo mentre suona
 *   error <motivo>
 * Uscita: 0 bene, 1 avvio non riuscito, 3 JACK fermato. */
#include <jack/jack.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <sys/mman.h>
#include <time.h>

#include "click.h"
#include "tape.h"

enum { STOPPED, WAITING, PLAYING, STOPPING };

static jack_client_t *g_client;
static jack_port_t *g_out[2], *g_in[2], *g_click_out;
static jack_port_t *g_aux[TAPE_AUX][2];     /* bus di send: validi per k < g_aux_n; il comando le (de)registra */
static atomic_int g_aux_n;                  /* bus attivi, letto dal lato audio */
static jack_port_t *g_dir[TAPE_SLOTS][2];   /* uscite dirette per traccia: valide per i bit di g_dir_mask */
static atomic_int g_dir_mask;               /* tracce con uscita diretta, letto dal lato audio */
static click_t g_click;
static tape_t g_tape;
static rec_t g_rec;
static atomic_int g_state, g_shutdown, g_recording, g_monitor;
static atomic_ulong g_cycles, g_played;
static _Atomic float g_level;
static int64_t g_anchor_us;                 /* istante di partenza nell'orologio di JACK; scritto con l'audio fermo */
static uint32_t g_rate;
static volatile sig_atomic_t g_signal;

static int process(jack_nframes_t n, void *arg) {
    (void)arg;
    float *l = jack_port_get_buffer(g_out[0], n), *r = jack_port_get_buffer(g_out[1], n);
    const float *il = jack_port_get_buffer(g_in[0], n), *ir = jack_port_get_buffer(g_in[1], n);
    int state = atomic_load(&g_state);
    int n_aux = atomic_load(&g_aux_n);
    float *ax[TAPE_AUX * 2];
    for (int b = 0; b < n_aux; b++)
        for (int c = 0; c < 2; c++) {
            ax[2 * b + c] = jack_port_get_buffer(g_aux[b][c], n);
            memset(ax[2 * b + c], 0, n * sizeof(float));
        }
    int dmask = atomic_load(&g_dir_mask);
    float *dr[TAPE_SLOTS * 2];                                       /* uscite dirette del periodo (NULL = nel mix) */
    for (int i = 0; i < TAPE_SLOTS; i++) {
        dr[2 * i] = dr[2 * i + 1] = NULL;
        if (dmask >> i & 1)
            for (int c = 0; c < 2; c++) {
                dr[2 * i + c] = jack_port_get_buffer(g_dir[i][c], n);
                memset(dr[2 * i + c], 0, n * sizeof(float));
            }
    }
    int recording = atomic_load(&g_recording);
    uint32_t from = 0;
    {
        jack_nframes_t cycle;
        jack_time_t start_us, next_us;
        float period_us;
        if (jack_get_cycle_times(g_client, &cycle, &start_us, &next_us, &period_us)) start_us = jack_get_time();
        click_process(&g_click, jack_port_get_buffer(g_click_out, n), n, (int64_t)start_us, g_rate);
    }
    if (atomic_load(&g_monitor)) {
        float peak = atomic_load(&g_level);
        for (jack_nframes_t k = 0; k < n; k++) {
            float v = fabsf(il[k]);
            if (v > peak) peak = v;
        }
        atomic_store(&g_level, peak);
    }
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
            else {
                tape_skip(&g_tape, (uint32_t)-until);               /* in ritardo: si salta avanti, resta a tempo */
                if (recording)                                      /* e la ripresa comincia con quel vuoto */
                    for (uint32_t left = (uint32_t)-until; left;) {
                        uint32_t k = left < 1024 ? left : 1024;
                        rec_push(&g_rec, NULL, NULL, k);
                        left -= k;
                    }
            }
            int expected = WAITING;
            atomic_compare_exchange_strong(&g_state, &expected, PLAYING);
            state = PLAYING;
        }
    }
    if (state == STOPPED || state == WAITING) {
        memset(l, 0, n * sizeof *l);
        memset(r, 0, n * sizeof *r);
    } else if (state == STOPPING) {
        memcpy(g_tape.dir, dr, sizeof dr);
        tape_mix_aux(&g_tape, l, r, n, 1.0f, 0.0f, ax, n_aux);                     /* un periodo di dissolvenza */
        atomic_store(&g_state, STOPPED);
    } else {
        memset(l, 0, from * sizeof *l);
        memset(r, 0, from * sizeof *r);
        if (recording) rec_push(&g_rec, il + from, ir + from, n - from);   /* prima di scrivere l'uscita */
        float *axf[TAPE_AUX * 2];
        for (int b = 0; b < n_aux * 2; b++) axf[b] = ax[b] + from;
        for (int b = 0; b < TAPE_SLOTS * 2; b++) g_tape.dir[b] = dr[b] ? dr[b] + from : NULL;
        tape_mix_aux(&g_tape, l + from, r + from, n - from, 1.0f, 1.0f, axf, n_aux);
        atomic_fetch_add(&g_played, n - from);
    }
    memcpy(g_tape.dir, dr, sizeof dr);
    tape_input(&g_tape, il, ir, l, r, n, ax, n_aux);                 /* l'ingresso della traccia armata */
    atomic_fetch_add(&g_cycles, 1);
    return 0;
}

static void thread_init(void *arg) { (void)arg; eq_set_ftz(); }   /* code dei filtri senza picchi di CPU */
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

/* Ferma il lato audio e aspetta che non tocchi piu' i buffer. */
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
static int g_dirty;                        /* clip aggiunte da saldare */

static void join_all(void) {
    if (!g_dirty) return;
    for (int i = 0; i < TAPE_SLOTS; i++) tape_join(&g_tape, i);
    g_dirty = 0;
}

static void arm(int64_t pos) {
    halt();
    join_all();
    if (g_armed && g_armed_pos == pos) return;
    tape_reset(&g_tape, pos);
    while (tape_fill(&g_tape)) { }
    g_armed = 1;
    g_armed_pos = pos;
}

static void changed(void) { halt(); g_armed = 0; }

static uint32_t latency_frames(void) {
    jack_latency_range_t capture, playback;
    jack_port_get_latency_range(g_in[0], JackCaptureLatency, &capture);
    jack_port_get_latency_range(g_out[0], JackPlaybackLatency, &playback);
    return capture.max + playback.max;
}

/* Fine di una registrazione, con il lato audio fermo. */
static void finish_recording(void) {
    if (!atomic_load(&g_recording)) return;
    atomic_store(&g_recording, 0);
    int bad = rec_close(&g_rec);
    printf("recorded %llu %u %u %.4f %lu\n", bad ? 0ULL : (unsigned long long)g_rec.frames, latency_frames(), g_rate,
           (double)atomic_load(&g_rec.peak), (unsigned long)atomic_load(&g_rec.dropped));
}

static void stop(void) {
    halt();
    finish_recording();
    g_armed = 0;
}

/* Porta i bus di send a `n`, dal thread dei comandi. Salendo si registrano prima le porte e poi si pubblica n; scendendo
 * si pubblica prima n, si aspetta che l'audio giri almeno due volte (non usa piu' le porte) e poi si deregistrano. */
static void set_aux(int n) {
    int cur = atomic_load(&g_aux_n);
    if (n > cur) {
        int ok = n;
        for (int k = cur; k < n && ok == n; k++) {
            char name[24];
            for (int c = 0; c < 2; c++) {
                snprintf(name, sizeof name, "aux%d_%c", k, c ? 'R' : 'L');
                g_aux[k][c] = jack_port_register(g_client, name, JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
            }
            if (!g_aux[k][0] || !g_aux[k][1]) {
                if (g_aux[k][0]) jack_port_unregister(g_client, g_aux[k][0]);
                if (g_aux[k][1]) jack_port_unregister(g_client, g_aux[k][1]);
                g_aux[k][0] = g_aux[k][1] = NULL;
                printf("error aux: porte JACK non registrate\n");
                ok = k;
            }
        }
        atomic_store(&g_aux_n, ok);
    } else if (n < cur) {
        unsigned long seen = atomic_load(&g_cycles);
        atomic_store(&g_aux_n, n);
        for (int w = 0; w < 200 && !atomic_load(&g_shutdown) && atomic_load(&g_cycles) < seen + 2; w++) nap_ms(2);
        for (int k = n; k < cur; k++)
            for (int c = 0; c < 2; c++) {
                jack_port_unregister(g_client, g_aux[k][c]);
                g_aux[k][c] = NULL;
            }
    }
}

/* Porta le tracce con uscita propria a `mask`, dal thread dei comandi: prima si registrano le porte nuove e si
 * pubblica la maschera; per quelle tolte si pubblica prima la maschera, si aspetta che l'audio giri due volte e si
 * deregistrano. Se una porta non si registra la traccia resta nel mix. */
static void set_direct(int mask) {
    int cur = atomic_load(&g_dir_mask);
    mask &= (1 << TAPE_SLOTS) - 1;
    int add = mask & ~cur, drop = cur & ~mask;
    for (int i = 0; i < TAPE_SLOTS; i++) {
        if (!(add >> i & 1)) continue;
        char name[24];
        for (int c = 0; c < 2; c++) {
            snprintf(name, sizeof name, "t%d_%c", i, c ? 'R' : 'L');
            g_dir[i][c] = jack_port_register(g_client, name, JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
        }
        if (!g_dir[i][0] || !g_dir[i][1]) {
            if (g_dir[i][0]) jack_port_unregister(g_client, g_dir[i][0]);
            if (g_dir[i][1]) jack_port_unregister(g_client, g_dir[i][1]);
            g_dir[i][0] = g_dir[i][1] = NULL;
            printf("error direct: porte JACK non registrate\n");
            mask &= ~(1 << i);
        }
    }
    atomic_store(&g_dir_mask, mask);                                 /* = quelle che c'erano e restano + le nuove riuscite */
    if (drop) {
        unsigned long seen = atomic_load(&g_cycles);
        for (int w = 0; w < 200 && !atomic_load(&g_shutdown) && atomic_load(&g_cycles) < seen + 2; w++) nap_ms(2);
        for (int i = 0; i < TAPE_SLOTS; i++)
            if (drop >> i & 1)
                for (int c = 0; c < 2; c++) {
                    jack_port_unregister(g_client, g_dir[i][c]);
                    g_dir[i][c] = NULL;
                }
    }
}

static void command(char *line) {
    char verb[12] = { 0 };
    int used = 0, i = -1;
    double a = 0, b = 0, c = 0;
    if (sscanf(line, "%11s%n", verb, &used) != 1) return;
    char *rest = line + used;
    if (!strcmp(verb, "clip")) {
        int path_at = 0;
        if (sscanf(rest, "%d %lf %lf %lf %n", &i, &a, &b, &c, &path_at) != 4 || i < 0 || i >= TAPE_SLOTS || !rest[path_at])
            return;
        changed();
        const char *why = tape_add_clip(&g_tape, i, rest + path_at, frames_of(a), frames_of(b), frames_of(c), g_rate);
        if (why) printf("error traccia %d: %s\n", i, why);
        g_dirty = 1;
    } else if (!strcmp(verb, "clear")) {
        if (sscanf(rest, "%d", &i) != 1 || i < 0 || i >= TAPE_SLOTS) return;
        changed();
        tape_clear(&g_tape, i);
    } else if (!strcmp(verb, "gain")) {
        if (sscanf(rest, "%d %lf", &i, &a) != 2 || i < 0 || i >= TAPE_SLOTS || !(a >= 0 && a <= 4)) return;
        atomic_store(&g_tape.gain[i], (float)a);
    } else if (!strcmp(verb, "send")) {
        int k = -1;
        if (sscanf(rest, "%d %d %lf", &i, &k, &a) != 3 || i < 0 || i >= TAPE_SLOTS || k < 0 || k >= TAPE_AUX
            || !(a >= 0 && a <= 1)) return;
        atomic_store(&g_tape.send[i][k], (float)a);
    } else if (!strcmp(verb, "aux")) {
        if (sscanf(rest, "%d", &i) != 1 || i < 0 || i > TAPE_AUX) return;
        set_aux(i);
        printf("aux %d\n", atomic_load(&g_aux_n));
    } else if (!strcmp(verb, "direct")) {
        if (sscanf(rest, "%d", &i) != 1 || i < 0 || i >= 1 << TAPE_SLOTS) return;
        set_direct(i);
        printf("direct %d\n", atomic_load(&g_dir_mask));
    } else if (!strcmp(verb, "eq")) {
        if (sscanf(rest, "%d %lf %lf %lf", &i, &a, &b, &c) != 4 || i < 0 || i >= TAPE_SLOTS) return;
        peq_set_legacy(&g_tape.eq[i], (double)g_rate, a, b, c);
        peq_set_legacy(&g_tape.in_eq[i], (double)g_rate, a, b, c);
    } else if (!strcmp(verb, "peq")) {
        double v[PEQ_NP];
        int np = 0, at = 0;
        if (sscanf(rest, "%d%n", &i, &at) != 1 || i < 0 || i >= TAPE_SLOTS) return;
        for (const char *q = rest + at; np < PEQ_NP;) {
            char *e2;
            double x = strtod(q, &e2);
            if (e2 == q) break;
            v[np++] = x;
            q = e2;
        }
        tape_set_peq(&g_tape, i, (double)g_rate, v, np);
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
    } else if (!strcmp(verb, "monitor")) {
        int slot = -1, ch = 1;
        int got = sscanf(rest, "%d %d %d", &i, &slot, &ch);
        if (got < 1) return;
        if (got < 2 || i == 0 || slot < 0 || slot >= TAPE_SLOTS) slot = -1;
        atomic_store(&g_level, 0.0f);
        atomic_store(&g_tape.in_stereo, ch == 2);
        atomic_store(&g_tape.in_slot, slot);
        atomic_store(&g_monitor, i != 0);
    } else if (!strcmp(verb, "rec")) {
        int path_at = 0;
        if (sscanf(rest, "%d %n", &i, &path_at) != 1 || (i != 1 && i != 2) || !rest[path_at]) return;
        stop();
        if (rec_open(&g_rec, rest + path_at, i, g_rate)) printf("error registrazione: %s\n", strerror(errno));
        else atomic_store(&g_recording, 1);                          /* scrive solo mentre suona */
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
        stop();
    } else if (!strcmp(verb, "click")) {
        if (sscanf(rest, "%lf %d", &a, &i) != 2 || i < 0 || i > 2) return;
        click_add(&g_click, llround(a * 1e6) - clock_offset_us(), i);
    } else if (!strcmp(verb, "clickclear")) {
        click_flush(&g_click);
    } else if (!strcmp(verb, "clickgain")) {
        if (sscanf(rest, "%lf", &a) != 1 || !(a >= 0 && a <= 2)) return;
        atomic_store(&g_click.gain, (float)a);
    } else if (!strcmp(verb, "clicksound")) {
        if (sscanf(rest, "%d", &i) != 1 || i < 0 || i >= CLICK_N_SOUNDS) return;
        atomic_store(&g_click.sound, i);
    }
}

int main(int argc, char **argv) {
    const char *name = "matape";
    if (argc == 4 && !strcmp(argv[1], "--peaks")) return tape_peaks(argv[2], argv[3]) ? 1 : 0;
    if (argc == 3 && !strcmp(argv[1], "--name")) name = argv[2];
    else if (argc != 1) { fprintf(stderr, "uso: matape [--name NOME] | --peaks FILE.wav FILE.peaks\n"); return 1; }

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);
    setvbuf(stdout, NULL, _IOLBF, 0);

    jack_status_t status;
    g_client = jack_client_open(name, JackNoStartServer, &status);
    if (!g_client) { fprintf(stderr, "matape: JACK non raggiungibile (stato %d)\n", (int)status); return 1; }
    g_rate = jack_get_sample_rate(g_client);
    if (tape_init(&g_tape) || rec_init(&g_rec)) { fprintf(stderr, "matape: memoria insufficiente\n"); return 1; }
    if (mlock(g_tape.ring, (size_t)TAPE_RING_FRAMES * TAPE_WIDTH * sizeof(int16_t))
        || mlock(g_rec.ring, (size_t)REC_FRAMES * 2 * sizeof(int16_t))) perror("matape: mlock");
    g_out[0] = jack_port_register(g_client, "out_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_click_out = jack_port_register(g_client, "click", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);   /* dopo out_L/R */
    click_init(&g_click);
    g_in[0] = jack_port_register(g_client, "in_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    g_in[1] = jack_port_register(g_client, "in_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    if (!g_out[0] || !g_out[1] || !g_click_out || !g_in[0] || !g_in[1]) {
        fprintf(stderr, "matape: porte JACK non registrate (limite di porte di jackd raggiunto?)\n");
        return 1;
    }
    jack_set_thread_init_callback(g_client, thread_init, NULL);
    jack_set_process_callback(g_client, process, NULL);
    jack_on_shutdown(g_client, on_shutdown, NULL);
    if (jack_activate(g_client)) { fprintf(stderr, "matape: attivazione fallita\n"); return 1; }
    printf("ready %u %lld click\n", g_rate, (long long)clock_offset_us());

    char buf[4096];
    size_t len = 0;
    int quit = 0;
    int64_t last_stat = 0, last_level = 0;
    while (!quit && !g_signal && !atomic_load(&g_shutdown)) {
        int playing = atomic_load(&g_state) != STOPPED;
        /* fermo e con il buffer pronto non c'e' niente da fare: si aspetta un comando senza consumare CPU */
        struct pollfd p = { STDIN_FILENO, POLLIN, 0 };
        if (poll(&p, 1, playing ? 10 : atomic_load(&g_monitor) ? 100 : 250) > 0) {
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
        int64_t now = monotonic_us();
        if (atomic_load(&g_state) != STOPPED) {
            while (tape_fill(&g_tape)) { }
            if (atomic_load(&g_state) == PLAYING && now - last_stat >= 1000000) {
                last_stat = now;
                printf("stat %.6f %lu %lu\n", (double)now / 1e6, (unsigned long)atomic_load(&g_played),
                       (unsigned long)atomic_load(&g_tape.underruns));
            }
        }
        if (atomic_load(&g_recording)) rec_drain(&g_rec);
        if (atomic_load(&g_monitor) && now - last_level >= 200000) {
            last_level = now;
            printf("level %.4f\n", (double)atomic_exchange(&g_level, 0.0f));
        }
    }
    int lost = atomic_load(&g_shutdown);
    if (!lost) {
        stop();                                                      /* chiude il file anche se chi comanda muore */
        jack_deactivate(g_client);
        jack_client_close(g_client);
    } else {
        finish_recording();
    }
    tape_free(&g_tape);
    free(g_rec.ring);
    return lost ? 3 : 0;
}
