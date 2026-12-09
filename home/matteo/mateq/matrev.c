/* matrev - riverbero stereo semplice di MatSynth (client JACK stereo), da mettere dove serve nel grafo audio.
 *
 *   sorgenti (o mateq) -> matrev:in_L/in_R -> matrev:out_L/out_R -> uscite della scheda (o un altro modulo)
 *
 * Porte: in_L, in_R, out_L, out_R. I collegamenti li fa jack_routes.py (matrice audio di MatSynth).
 * Controllo: un datagramma UDP su 127.0.0.1:<porta> con cinque numeri da 0 a 1: mix, decay, damp, pre, lowcut
 * ("0.15 0.5 0.5 0.25 0.55\n"; pre = pre-delay, 0 - 100 ms; lowcut = taglio dei bassi della coda, 20 - 500 Hz; con meno
 * numeri (almeno tre) i parametri mancanti restano come sono). Niente connessione, niente risposta: se un datagramma va perso il successivo lo corregge.
 * Se JACK si ferma o arriva SIGTERM esce (il supervisore di startfluid.sh ricollega le sorgenti).
 *
 *   matrev [--mix 0.15] [--decay 0.5] [--damp 0.5] [--pre 0.25] [--lowcut 0.55] [--port 7392] [--name matrev]
 *
 * Il DSP sta in rev.h (provato offline da rev_selftest.c senza JACK).
 */
#include <arpa/inet.h>
#include <errno.h>
#include <jack/jack.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "rev.h"

static rev_t g_rev;
static jack_client_t *g_client;
static jack_port_t *g_in[2], *g_out[2];
static volatile sig_atomic_t g_quit;
static int g_ftz_done;

static int process(jack_nframes_t n, void *arg) {
    (void)arg;
    if (!g_ftz_done) { rev_set_ftz(); g_ftz_done = 1; }       /* il registro FPCR e' del thread audio di JACK */
    const float *inL = jack_port_get_buffer(g_in[0], n), *inR = jack_port_get_buffer(g_in[1], n);
    float *outL = jack_port_get_buffer(g_out[0], n), *outR = jack_port_get_buffer(g_out[1], n);
    rev_process(&g_rev, inL, inR, outL, outR, n);
    return 0;
}

static void on_shutdown(void *arg) { (void)arg; g_quit = 1; }
static void on_signal(int s) { (void)s; g_quit = 1; }

int main(int argc, char **argv) {
    double mix = 0.15, decay = 0.5, damp = 0.5, pre = 0.25, lowcut = REV_HP_DEFAULT;
    int port = 7392;
    const char *name = "matrev";
    for (int i = 1; i + 1 < argc; i += 2) {
        if (!strcmp(argv[i], "--mix")) mix = atof(argv[i + 1]);
        else if (!strcmp(argv[i], "--decay")) decay = atof(argv[i + 1]);
        else if (!strcmp(argv[i], "--damp")) damp = atof(argv[i + 1]);
        else if (!strcmp(argv[i], "--pre")) pre = atof(argv[i + 1]);
        else if (!strcmp(argv[i], "--lowcut")) lowcut = atof(argv[i + 1]);
        else if (!strcmp(argv[i], "--port")) port = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--name")) name = argv[i + 1];
        else { fprintf(stderr, "argomento sconosciuto: %s\n", argv[i]); return 2; }
    }
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);

    jack_status_t st;
    g_client = jack_client_open(name, JackNoStartServer, &st);
    if (!g_client) { fprintf(stderr, "matrev: JACK non raggiungibile (stato %d)\n", (int)st); return 1; }
    double fs = jack_get_sample_rate(g_client);
    if (rev_init(&g_rev, fs, mix, decay, damp, pre)) { fprintf(stderr, "matrev: memoria esaurita\n"); return 1; }
    rev_set_lowcut(&g_rev, lowcut);

    g_in[0] = jack_port_register(g_client, "in_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    g_in[1] = jack_port_register(g_client, "in_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
    g_out[0] = jack_port_register(g_client, "out_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    g_out[1] = jack_port_register(g_client, "out_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    if (!g_in[0] || !g_in[1] || !g_out[0] || !g_out[1]) { fprintf(stderr, "matrev: porte non registrate\n"); return 1; }
    jack_set_process_callback(g_client, process, NULL);
    jack_on_shutdown(g_client, on_shutdown, NULL);

    int sock = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (sock < 0 || bind(sock, (struct sockaddr *)&a, sizeof a) != 0) {
        fprintf(stderr, "matrev: porta UDP %d non disponibile: %s\n", port, strerror(errno));
        return 1;
    }
    struct timeval tv = { 1, 0 };                              /* sveglia ogni secondo per controllare g_quit */
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);

    if (jack_activate(g_client)) { fprintf(stderr, "matrev: attivazione fallita\n"); return 1; }
    printf("matrev: %s a %.0f Hz, mix %.2f decay %.2f damp %.2f pre %.2f lowcut %.2f, UDP %d\n", name, fs, mix, decay, damp, pre, lowcut, port);
    fflush(stdout);

    char buf[128];
    while (!g_quit) {
        ssize_t r = recv(sock, buf, sizeof buf - 1, 0);
        if (r <= 0) continue;                                   /* timeout o segnale */
        buf[r] = 0;
        double v[5] = { 0, 0, 0, pre, lowcut };
        char *p = buf, *end;
        int k = 0;
        for (; k < 5; k++) {
            v[k] = strtod(p, &end);
            if (end == p) break;
            p = end;
        }
        if (k >= 3) {                                           /* messaggi incompleti si scartano */
            if (k >= 4) pre = v[3];
            if (k == 5) lowcut = v[4];
            rev_set(&g_rev, v[0], v[1], v[2], pre);
            rev_set_lowcut(&g_rev, lowcut);
        }
    }
    jack_client_close(g_client);
    rev_free(&g_rev);
    close(sock);
    return 0;
}
