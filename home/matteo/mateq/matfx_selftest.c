/* matfx_selftest.c - matfx.c intero contro un JACK finto con poche porte: un grafo che non ci sta deve essere
 * rifiutato (mai un crash, mai porte NULL nel ciclo audio) e quello di prima deve restare. I messaggi di matfx vanno
 * su stderr, l'esito su stdout. */
#include <math.h>
#define main matfx_main
#include "matfx.c"
#undef main

#define NPORTS 300
struct _jack_port { char name[64]; float buf[256]; int live; };
static struct _jack_port P[NPORTS];
static int limit = NPORTS, fails;

jack_port_t *jack_port_register(jack_client_t *c, const char *name, const char *type, unsigned long flags, unsigned long bs) {
    (void)c; (void)type; (void)flags; (void)bs;
    int used = 0, spare = -1;
    for (int i = 0; i < NPORTS; i++) { if (P[i].live) used++; else if (spare < 0) spare = i; }
    if (used >= limit || spare < 0) return NULL;
    P[spare].live = 1;
    snprintf(P[spare].name, sizeof P[spare].name, "%s", name);
    return &P[spare];
}
int jack_port_unregister(jack_client_t *c, jack_port_t *p) { (void)c; p->live = 0; return 0; }
void *jack_port_get_buffer(jack_port_t *p, jack_nframes_t n) {
    (void)n;
    if (!p || !p->live) { printf("FALLITO: il ciclo audio usa una porta che non c'e'\n"); exit(1); }
    return p->buf;
}
jack_client_t *jack_client_open(const char *n, jack_options_t o, jack_status_t *s, ...) { (void)n; (void)o; (void)s; return NULL; }
jack_nframes_t jack_get_sample_rate(jack_client_t *c) { (void)c; return 48000; }
int jack_set_process_callback(jack_client_t *c, JackProcessCallback cb, void *a) { (void)c; (void)cb; (void)a; return 0; }
void jack_on_shutdown(jack_client_t *c, JackShutdownCallback cb, void *a) { (void)c; (void)cb; (void)a; }
int jack_set_xrun_callback(jack_client_t *c, JackXRunCallback cb, void *a) { (void)c; (void)cb; (void)a; return 0; }
float jack_cpu_load(jack_client_t *c) { (void)c; return 12.34f; }
int jack_activate(jack_client_t *c) { (void)c; return 0; }
int jack_client_close(jack_client_t *c) { (void)c; return 0; }

#define CHECK(x, ...) do { if (!(x)) { fails++; printf("FALLITO: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

static void send_graph(const char *text) {
    char buf[8192];
    snprintf(buf, sizeof buf, "%s", text);
    struct sockaddr_in from = { 0 };
    handle(buf, -1, &from);
    process(256, NULL);
}

static int ports(void) { int n = 0; for (int i = 0; i < NPORTS; i++) n += P[i].live; return n; }
static int dsps(void) { int n = 0; for (size_t i = 0; i < sizeof g_dsp / sizeof g_dsp[0]; i++) n += g_dsp[i] != NULL; return n; }
static int has_port(const char *name) { for (int i = 0; i < NPORTS; i++) if (P[i].live && !strcmp(P[i].name, name)) return 1; return 0; }

#define EQ2 "G\nS eq1 eq insert 1 -\nS eq2 eq insert 1 -\n"                          /* 8 porte */
#define CHAIN "G\nS eq1 eq insert 1 -\nS eq2 eq insert 1 -\nS comp1 comp insert 1 drive1\nS drive1 drive insert 1 cab1\n" \
              "S cab1 cab insert 1 delay1\nS delay1 delay insert 1 -\n"              /* 24 porte */
#define OTHER "G\nS comp1 comp insert 1 -\nS drive1 drive insert 1 -\n"              /* 8 porte, tutte diverse da EQ2 */

static float *buf_of(const char *name) {
    for (int i = 0; i < NPORTS; i++) if (P[i].live && !strcmp(P[i].name, name)) return P[i].buf;
    printf("FALLITO: manca la porta %s\n", name); exit(1);
}

/* Silenzio saltato: l'uscita deve essere quella di un DSP che gira sempre (errore < -100 dB), l'istanza deve addormentarsi
 * e risvegliarsi al primo campione. `lfo` = effetti con modulazione: dopo il sonno la fase non si confronta. */
static void gate_test(const char *type, const double *p, int np, const char *params, int lfo) {
    char g[512];
    snprintf(g, sizeof g, "G\nS g1 %s insert 1 -\nP g1 %s\n", type, params);
    send_graph("G\n");
    send_graph(g);
    int t = g_live->s[0].d->type;
    void *ref = calloc(1, FX_DSP[t].size);
    FX_DSP[t].init(ref, g_fs);
    FX_DSP[t].set(ref, g_fs, p, np);
    float *in[2] = { buf_of("g1_in_L"), buf_of("g1_in_R") }, *out[2] = { buf_of("g1_out_L"), buf_of("g1_out_R") };
    float rl[256], rr[256], il[256], err = 0, woke = 0;
    int slept = 0;
    static const float zero[256];
    FX_DSP[t].proc(ref, zero, zero, rl, rr, 256);        /* send_graph ha gia' fatto girare un periodo */
    const int blocks = 48000 * 16 / 256, second = 48000 * 14 / 256;
    for (int b = 0; b < blocks; b++) {
        for (int k = 0; k < 256; k++)
            il[k] = (b < 40 || (b >= second && b < second + 40)) ? 0.5f * sinf((float)(b * 256 + k) * 0.03f) : 0.0f;
        memcpy(in[0], il, sizeof il); memcpy(in[1], il, sizeof il);
        process(256, NULL);
        FX_DSP[t].proc(ref, il, il, rl, rr, 256);
        int asleep = g_live->s[0].d->quiet >= (int32_t)(FX_HOLD_S * g_fs);
        slept |= asleep;
        for (int k = 0; k < 256; k++) {
            float e = fmaxf(fabsf(out[0][k] - rl[k]), fabsf(out[1][k] - rr[k]));
            if (!lfo || b < second) err = fmaxf(err, e);
            if (b >= second) woke = fmaxf(woke, fabsf(out[0][k]));
        }
    }
    CHECK(err < 1e-5f, "silenzio %s: errore %g", type, err);
    CHECK(slept, "silenzio %s: non si e' mai fermato", type);
    CHECK(woke > 0.05f, "silenzio %s: non si risveglia (%g)", type, woke);
    if (FX_DSP[t].done) FX_DSP[t].done(ref);
    free(ref);
}

int main(void) {
    CHECK(!strcmp(FX_TYPES[FX_T_COMP].name, "comp") && !strcmp(FX_TYPES[FX_T_GATE].name, "gate"), "FX_T_COMP/FX_T_GATE non corrispondono a FX_TYPES");
    g_fs = 48000;
    master_init(&g_master, g_fs);
    g_alive = jack_port_register(NULL, "alive", "", 0, 0);

    limit = 1 + 8;                                               /* alive + due EQ */
    send_graph(EQ2);
    CHECK(g_live && g_live->n == 2 && ports() == 9, "due EQ: %d porte", ports());

    limit = 16;                                                  /* la catena non ci sta */
    send_graph(CHAIN);
    CHECK(g_live && g_live->n == 2 && ports() == 9 && dsps() == 2, "rifiuto: n %d, porte %d, dsp %d", g_live ? g_live->n : -1, ports(), dsps());
    CHECK(has_port("eq1_in_L") && has_port("eq2_out_R") && !has_port("comp1_out_L"), "rifiuto: porte sbagliate");

    limit = 1 + 8;                                               /* ci sta solo se prima si liberano le vecchie */
    send_graph(OTHER);
    CHECK(g_live && g_live->n == 2 && ports() == 9 && dsps() == 2 && has_port("drive1_in_L") && !has_port("eq1_in_L"), "scambio: porte %d", ports());

    send_graph(CHAIN);                                           /* non ci sta comunque: torna quello di prima */
    CHECK(g_live && g_live->n == 2 && has_port("drive1_in_L") && ports() == 9 && dsps() == 2, "ripristino: porte %d, dsp %d", ports(), dsps());

    send_graph("G\n");
    limit = 3;                                                   /* il Master (4 porte) non ci sta */
    send_graph("G\nM 1 0 1\n");
    CHECK(g_live && !g_live->master && ports() == 1, "Master senza porte: %d porte", ports());

    limit = NPORTS;                                              /* il caso peggiore del rack: 8 send da 8 sorgenti + Master */
    char g[8192] = "G\n";
    static const char *T[8] = { "rev", "rev", "rev", "rev", "delay", "delay", "chorus", "chorus" };
    for (int i = 0; i < 8; i++) {
        sprintf(g + strlen(g), "S x%d %s send 1 -\n", i, T[i]);
        for (int k = 0; k < 8; k++) sprintf(g + strlen(g), "N x%d src%d 0.5\n", i, k);
    }
    strcat(g, "M 1 0 1\n");
    send_graph(g);
    CHECK(g_live && g_live->n == 8 && g_live->master && ports() == 1 + 8 * 18 + 4, "caso peggiore: porte %d", ports());

    static const double DLY[] = { 1.0, 0.02, 0.6, 0.8, 0.0 }, REV[] = { 0.5, 0.7, 0.5 }, CHO[] = { 0.3, 0.5, 0.5, 0.0 };
    gate_test("delay", DLY, 5, "1 0.02 0.6 0.8 0", 0);             /* ripetizioni a 1,5 s: non vanno tagliate */
    gate_test("rev", REV, 3, "0.5 0.7 0.5", 0);
    gate_test("chorus", CHO, 4, "0.3 0.5 0.5 0", 1);

    /* comando "c": risponde "c <cpu> <xrun>" al mittente */
    {
        int us = socket(AF_INET, SOCK_DGRAM, 0);
        struct sockaddr_in a = { 0 };
        socklen_t al = sizeof a;
        a.sin_family = AF_INET;
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        struct timeval tv = { 1, 0 };
        setsockopt(us, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
        CHECK(us >= 0 && bind(us, (struct sockaddr *)&a, sizeof a) == 0 && getsockname(us, (struct sockaddr *)&a, &al) == 0, "socket di prova");
        atomic_store(&g_xruns, 3);
        char cmd[] = "c", rep[64] = "";
        handle(cmd, us, &a);
        ssize_t n = recvfrom(us, rep, sizeof rep - 1, 0, NULL, NULL);
        CHECK(n > 0 && !strcmp(rep, "c 12.3 3\n"), "risposta di c: '%s'", rep);
        close(us);
    }

    printf(fails ? "matfx_selftest: %d prove fallite\n" : "matfx_selftest: tutto ok\n", fails);
    return fails != 0;
}
