/* matfx_selftest.c - matfx.c intero contro un JACK finto con poche porte: un grafo che non ci sta deve essere
 * rifiutato (mai un crash, mai porte NULL nel ciclo audio) e quello di prima deve restare. I messaggi di matfx vanno
 * su stderr, l'esito su stdout. */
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

int main(void) {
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

    printf(fails ? "matfx_selftest: %d prove fallite\n" : "matfx_selftest: tutto ok\n", fails);
    return fails != 0;
}
