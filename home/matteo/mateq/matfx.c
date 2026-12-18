/* matfx - effetti di MatSynth (EQ, riverbero, compressore, drive, cassa, chorus, phaser, tremolo, delay) in un solo client JACK, con piu' istanze liberamente collegabili.
 *
 *   insert: sorgenti -> matfx:<id>_in_L/R    -> matfx:<id>_out_L/R -> uscite della scheda (o un'altra istanza)
 *   send:   sorgenti -> matfx:<id>_<sorgente>_L/R (ognuna col suo livello) -> riverbero (solo coda) -> <id>_out_L/R
 *
 * Un solo programma invece di uno per effetto: a ogni periodo JACK sveglia un client solo. Le istanze (massimo 16) e le
 * loro porte si creano e si tolgono dal thread di controllo; il ciclo audio legge un grafo immutabile pubblicato con
 * un puntatore atomico e non aspetta mai. Le catene fra istanze (l'uscita di una in un'altra) sono interne: un
 * collegamento JACK verso se stessi costerebbe un periodo di ritardo.
 *
 * Controllo: datagrammi UDP su 127.0.0.1:<porta> (formato in fxgraph.h):
 *   "G\nS ...\nN ...\nP ...\n"      grafo completo (idempotente); con un ciclo o un errore non cambia nulla
 *   "p <id> v1 v2 ..."              solo i parametri di un'istanza (manopole)
 *   "l <id> <sorgente> <livello>"   solo il livello di un send
 *   "m <dB> <limitatore 0|1>"       solo volume e limitatore dello stadio Master
 *   "r <id>"                        riduzione di un compressore: risponde "r <id> <dB>" (<= 0)
 *   "c"                             carico reale: risponde al mittente "c <cpu_load %> <xrun dall'avvio>" (jack_cpu_load, %.1f)
 *   "q"                             livelli del Master: risponde al mittente "m <acceso> <picco L> <picco R> <guadagno lim.>"
 *                                   (lineari, da l'ultima "q")
 * Niente connessione; risposta solo a "q", "r" e "c".
 *
 * Stadio Master (riga M del grafo, master.h): volume generale e limitatore prima delle casse. Acceso, matfx apre
 * master_in_L/R (ci arrivano le sorgenti dirette alle uscite 1-2) e master_out_L/R (va alle uscite 1-2); le istanze
 * che uscirebbero su 1-2 ci entrano dentro senza passare da JACK. Spento non ha porte e non costa nulla. Se JACK si ferma o arriva SIGTERM esce (il supervisore ricollega le sorgenti).
 *
 *   matfx [--port 7393] [--name matfx]
 *
 * Il DSP sta in eq.h, rev.h, comp.h, drive.h, cab.h, chorus.h, phaser.h, trem.h, delay.h (tabella in fxtypes.h), il grafo in fxgraph.h (provati offline senza JACK).
 */
#include <arpa/inet.h>
#include <errno.h>
#include <jack/jack.h>
#include <math.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "fxtypes.h"
#include "master.h"

#define FX_T_COMP 2
#define FX_T_GATE 11
#define FX_MAXN 8192                     /* periodo massimo gestito (campioni; il Pi usa 256: le pagine oltre il periodo non si toccano, non occupano RAM) */
#define FX_QUIET 1e-6f                   /* -120 dBFS: sotto e' silenzio */
#define FX_HOLD_S 2.0                    /* silenzio in ingresso E in uscita prima di saltare il DSP: piu' del delay
                                            piu' lungo (1,5 s), o si perderebbero le ripetizioni */
#define FX_SETTLE_S 8.0                  /* in piu' dopo un cambio di parametri: il tempo del delay scivola fino a 7,5 s
                                            e non deve restare a meta' strada */

typedef struct {                         /* stato del DSP di un'istanza: sopravvive ai cambi di grafo */
    char id[FX_IDLEN];
    int type;
    void *st;                            /* stato del DSP (FX_DSP[type].size byte) */
    char sname[FX_MAXSRC][FX_IDLEN];     /* livelli di send per nome di sorgente (solo thread di controllo li crea) */
    _Atomic float slvl[FX_MAXSRC];
    int nsname;
    _Atomic int32_t quiet;               /* campioni di silenzio di fila; negativo dopo un cambio di parametri */
} dsp_t;

typedef struct {
    dsp_t *d;
    int mode, on, next;                  /* next = posizione (in questo grafo) dell'istanza che riceve l'uscita, -1 = no */
    int tomaster;                        /* l'uscita entra nel Master */
    jack_port_t *in[2], *out[2];
    int nsend;
    struct { jack_port_t *p[2]; _Atomic float *lvl; } snd[FX_MAXSRC];
} cslot_t;

typedef struct {
    int n;
    cslot_t s[FX_MAXSLOT];               /* gia' in ordine di calcolo */
    int master;                          /* stadio Master acceso */
    jack_port_t *min[2], *mout[2];
} cfg_t;

typedef struct { char name[64]; jack_port_t *p; int used; } preg_t;

static jack_client_t *g_client;
static jack_port_t *g_alive;                          /* sempre presente: dice a jack_routes.py che matfx gira */
static _Atomic(cfg_t *) g_cfg;
static volatile sig_atomic_t g_quit;
static int g_ftz_done;
static double g_fs;
static float g_acc[FX_MAXSLOT][2][FX_MAXN];          /* ingresso di ogni istanza (sorgenti + istanze che la alimentano) */
static float g_tmp[2][FX_MAXN];
static float g_macc[2][FX_MAXN];                      /* ingresso del Master */
static master_t g_master;
static dsp_t *g_dsp[2 * FX_MAXSLOT];                  /* istanze vive (anche quelle di un grafo vecchio in attesa di liberarsi) */
static preg_t g_ports[256];                           /* quante ne da' jackd (startfluid.sh): il caso peggiore e' 148 + grafo uscente */
static int g_nports;

/* ═══════════ thread audio ═══════════ */

static int fx_silent(const float *a, const float *b, uint32_t n) {
    float m = 0.0f;                                  /* senza uscite anticipate: cosi' il compilatore vettorizza */
    for (uint32_t k = 0; k < n; k++) {
        float x = fabsf(a[k]), y = fabsf(b[k]);
        m = x > m ? x : m;
        m = y > m ? y : m;
    }
    return m <= FX_QUIET;
}

static int process(jack_nframes_t n, void *arg) {
    (void)arg;
    if (!g_ftz_done) { rev_set_ftz(); g_ftz_done = 1; }       /* il registro FPCR e' del thread audio di JACK */
    memset(jack_port_get_buffer(g_alive, n), 0, n * sizeof(float));
    cfg_t *c = atomic_load_explicit(&g_cfg, memory_order_acquire);
    if (!c || n > FX_MAXN) return 0;
    for (int i = 0; i < c->n; i++) { memset(g_acc[i][0], 0, n * sizeof(float)); memset(g_acc[i][1], 0, n * sizeof(float)); }
    if (c->master) {
        memcpy(g_macc[0], jack_port_get_buffer(c->min[0], n), n * sizeof(float));
        memcpy(g_macc[1], jack_port_get_buffer(c->min[1], n), n * sizeof(float));
    }
    for (int i = 0; i < c->n; i++) {
        cslot_t *s = &c->s[i];
        float *in0 = g_acc[i][0], *in1 = g_acc[i][1];
        if (s->mode == 0) {
            const float *a = jack_port_get_buffer(s->in[0], n), *b = jack_port_get_buffer(s->in[1], n);
            for (uint32_t k = 0; k < n; k++) { in0[k] += a[k]; in1[k] += b[k]; }
        } else {
            for (int j = 0; j < s->nsend; j++) {
                float lv = atomic_load_explicit(s->snd[j].lvl, memory_order_relaxed);
                if (lv <= 0.0f) continue;
                const float *a = jack_port_get_buffer(s->snd[j].p[0], n), *b = jack_port_get_buffer(s->snd[j].p[1], n);
                for (uint32_t k = 0; k < n; k++) { in0[k] += lv * a[k]; in1[k] += lv * b[k]; }
            }
        }
        float *p0 = jack_port_get_buffer(s->out[0], n), *p1 = jack_port_get_buffer(s->out[1], n);
        float *o0 = p0, *o1 = p1;
        int inner = s->next >= 0 || s->tomaster;
        if (inner) { o0 = g_tmp[0]; o1 = g_tmp[1]; memset(p0, 0, n * sizeof(float)); memset(p1, 0, n * sizeof(float)); }
        dsp_t *d = s->d;
        int quiet_in = s->on && fx_silent(in0, in1, n);
        int32_t hold = (int32_t)(FX_HOLD_S * g_fs), quiet = atomic_load_explicit(&d->quiet, memory_order_relaxed);
        if (!s->on || (quiet_in && quiet >= hold)) {         /* spento, o fermo da un pezzo: la coda e' finita */
            memset(o0, 0, n * sizeof(float)); memset(o1, 0, n * sizeof(float));
        } else {
            FX_DSP[d->type].proc(d->st, in0, in1, o0, o1, n);
            if (quiet < 0) quiet += (int32_t)n;                        /* assestamento: passa col tempo */
            else if (!(quiet_in && fx_silent(o0, o1, n))) quiet = 0;
            else if (quiet < hold) quiet += (int32_t)n;
            atomic_store_explicit(&d->quiet, quiet, memory_order_relaxed);
        }
        if (inner) {
            float *t0 = s->next >= 0 ? g_acc[s->next][0] : g_macc[0], *t1 = s->next >= 0 ? g_acc[s->next][1] : g_macc[1];
            for (uint32_t k = 0; k < n; k++) { t0[k] += o0[k]; t1[k] += o1[k]; }
        }
    }
    if (c->master)
        master_process(&g_master, g_macc[0], g_macc[1], jack_port_get_buffer(c->mout[0], n), jack_port_get_buffer(c->mout[1], n), n);
    return 0;
}

static void on_shutdown(void *arg) { (void)arg; g_quit = 1; }
static atomic_int g_xruns;                                     /* xrun dall'avvio (conta il callback di JACK) */
static int on_xrun(void *arg) { (void)arg; atomic_fetch_add_explicit(&g_xruns, 1, memory_order_relaxed); return 0; }
static void on_signal(int s) { (void)s; g_quit = 1; }

/* ═══════════ thread di controllo ═══════════ */

static jack_port_t *get_port(const char *name, unsigned long flags) {
    for (int i = 0; i < g_nports; i++)
        if (!strcmp(g_ports[i].name, name)) { g_ports[i].used = 1; return g_ports[i].p; }
    if (g_nports >= (int)(sizeof g_ports / sizeof g_ports[0])) return NULL;
    jack_port_t *p = jack_port_register(g_client, name, JACK_DEFAULT_AUDIO_TYPE, flags, 0);
    if (!p) return NULL;
    snprintf(g_ports[g_nports].name, sizeof g_ports[0].name, "%s", name);
    g_ports[g_nports].p = p;
    g_ports[g_nports].used = 1;
    g_nports++;
    return p;
}

static int port_pair(jack_port_t *out[2], const char *base, unsigned long flags) {
    char nm[64];
    snprintf(nm, sizeof nm, "%s_L", base); out[0] = get_port(nm, flags);
    snprintf(nm, sizeof nm, "%s_R", base); out[1] = get_port(nm, flags);
    return out[0] && out[1];
}

static dsp_t *find_dsp(const char *id, int type) {
    for (size_t i = 0; i < sizeof g_dsp / sizeof g_dsp[0]; i++)
        if (g_dsp[i] && !strcmp(g_dsp[i]->id, id) && g_dsp[i]->type == type) return g_dsp[i];
    return NULL;
}

static dsp_t *new_dsp(const char *id, int type) {
    dsp_t *d = calloc(1, sizeof *d);
    if (!d) return NULL;
    snprintf(d->id, sizeof d->id, "%s", id);
    d->type = type;
    d->st = calloc(1, FX_DSP[type].size);
    if (!d->st || FX_DSP[type].init(d->st, g_fs)) { free(d->st); free(d); return NULL; }
    for (size_t i = 0; i < sizeof g_dsp / sizeof g_dsp[0]; i++) if (!g_dsp[i]) { g_dsp[i] = d; return d; }
    if (FX_DSP[type].done) FX_DSP[type].done(d->st);
    free(d->st);
    free(d);
    return NULL;
}

static void free_dsp(dsp_t *d) {
    for (size_t i = 0; i < sizeof g_dsp / sizeof g_dsp[0]; i++) if (g_dsp[i] == d) g_dsp[i] = NULL;
    if (FX_DSP[d->type].done) FX_DSP[d->type].done(d->st);
    free(d->st);
    free(d);
}

static int sname_index(dsp_t *d, const char *src) {
    for (int i = 0; i < d->nsname; i++) if (!strcmp(d->sname[i], src)) return i;
    if (d->nsname >= FX_MAXSRC) return -1;
    snprintf(d->sname[d->nsname], FX_IDLEN, "%s", src);
    atomic_store_explicit(&d->slvl[d->nsname], 0.0f, memory_order_relaxed);
    return d->nsname++;
}

static void set_params(dsp_t *d, const double *p, int np) {
    if (np < FX_TYPES[d->type].np_min) return;
    FX_DSP[d->type].set(d->st, g_fs, p, np > FX_MAXP ? FX_MAXP : np);
    atomic_store_explicit(&d->quiet, -(int32_t)(FX_SETTLE_S * g_fs), memory_order_relaxed);
}

static cfg_t *g_live;                                   /* grafo in uso (solo thread di controllo) */
static fx_graph_t g_live_spec;

static int find_live(const char *id) {
    for (int i = 0; g_live && i < g_live->n; i++) if (!strcmp(g_live->s[i].d->id, id)) return i;
    return -1;
}

/* Stessa struttura del grafo in uso (istanze, tipi, modi, uscite, sorgenti dei send)? Allora basta aggiornare livelli
 * e parametri: niente porte da toccare e nessuna attesa. */
static int same_structure(const fx_graph_t *a, const fx_graph_t *b) {
    if (a->n != b->n || a->master != b->master) return 0;
    for (int i = 0; i < a->n; i++) {
        const fx_spec_t *x = &a->s[i], *y = &b->s[i];
        if (strcmp(x->id, y->id) || x->type != y->type || x->mode != y->mode || x->on != y->on || strcmp(x->out, y->out)
            || x->nsend != y->nsend || x->tomaster != y->tomaster) return 0;
        for (int k = 0; k < x->nsend; k++) if (strcmp(x->snd[k].src, y->snd[k].src)) return 0;
    }
    return 1;
}

/* Porte e istanze del grafo `g` dentro `c`, senza pubblicarlo. -1 = manca qualcosa (porte JACK o memoria): `c` non va
 * usato, ma il giro si finisce lo stesso, cosi' restano segnate (`used`) tutte le porte vecchie che servono ancora. */
static int build_cfg(const fx_graph_t *g, cfg_t *c) {
    int order[FX_MAXSLOT], next[FX_MAXSLOT], pos[FX_MAXSLOT], ret = 0;
    if (fx_order(g, order, next)) return -1;
    for (int k = 0; k < g->n; k++) pos[order[k]] = k;
    c->n = g->n;
    if (g->master) {
        if (!g_live || !g_live->master) {               /* appena acceso: si riparte senza code del limitatore */
            master_init(&g_master, g_fs);
            master_set(&g_master, g->master_db, g->master_limit);
        }
        if (port_pair(c->min, "master_in", JackPortIsInput) && port_pair(c->mout, "master_out", JackPortIsOutput)) c->master = 1;
        else { fprintf(stderr, "matfx: porte del Master non registrate\n"); ret = -1; }
    }
    for (int k = 0; k < g->n; k++) {
        const fx_spec_t *sp = &g->s[order[k]];
        cslot_t *s = &c->s[k];
        dsp_t *d = find_dsp(sp->id, sp->type);
        if (!d) d = new_dsp(sp->id, sp->type);
        if (!d) { fprintf(stderr, "matfx: memoria esaurita per %s\n", sp->id); ret = -1; continue; }
        s->d = d;
        s->mode = sp->mode;
        s->on = sp->on;
        s->next = next[order[k]] >= 0 ? pos[next[order[k]]] : -1;
        s->tomaster = sp->tomaster && c->master;
        char base[64];
        int ok = 1;
        snprintf(base, sizeof base, "%s_out", sp->id);
        ok &= port_pair(s->out, base, JackPortIsOutput);
        if (sp->mode == 0) {
            snprintf(base, sizeof base, "%s_in", sp->id);
            ok &= port_pair(s->in, base, JackPortIsInput);
        } else {
            if (FX_DSP[sp->type].wet) FX_DSP[sp->type].wet(d->st, 1);
            for (int j = 0; j < sp->nsend; j++) {
                int idx = sname_index(d, sp->snd[j].src);
                if (idx < 0) continue;
                atomic_store_explicit(&d->slvl[idx], sp->snd[j].lvl, memory_order_relaxed);
                snprintf(base, sizeof base, "%s_%s", sp->id, sp->snd[j].src);
                if (!port_pair(s->snd[s->nsend].p, base, JackPortIsInput)) { ok = 0; continue; }
                s->snd[s->nsend].lvl = &d->slvl[idx];
                s->nsend++;
            }
        }
        if (sp->mode == 0 && FX_DSP[sp->type].wet) FX_DSP[sp->type].wet(d->st, 0);
        if (!ok) { fprintf(stderr, "matfx: porte non registrate per %s\n", sp->id); ret = -1; }
        if (sp->np) set_params(d, sp->p, sp->np);
    }
    return ret;
}

static void publish(cfg_t *c) {
    cfg_t *old = atomic_exchange_explicit(&g_cfg, c, memory_order_acq_rel);
    g_live = c;
    usleep(250000);                                      /* alcuni periodi: il thread audio non usa piu' il grafo vecchio */
    free(old);
}

static void drop_unused_ports(void) {
    for (int i = 0; i < g_nports;) {
        if (!g_ports[i].used) {
            jack_port_unregister(g_client, g_ports[i].p);
            g_ports[i] = g_ports[--g_nports];
        } else i++;
    }
}

static void drop_unused_dsp(void) {                      /* quelle che il grafo in uso non cita */
    for (size_t i = 0; i < sizeof g_dsp / sizeof g_dsp[0]; i++) {
        dsp_t *d = g_dsp[i];
        if (!d) continue;
        int in_use = 0;
        for (int k = 0; g_live && k < g_live->n; k++) if (g_live->s[k].d == d) in_use = 1;
        if (!in_use) free_dsp(d);
    }
}

/* Passa al grafo `g`; -1 = non ci sta: porte e istanze nate nel tentativo spariscono e quello in uso non cambia. */
static int try_graph(const fx_graph_t *g) {
    int n0 = g_nports;                                   /* le porte nuove si aggiungono in coda */
    for (int i = 0; i < g_nports; i++) g_ports[i].used = 0;
    cfg_t *c = calloc(1, sizeof *c);
    if (!c) return -1;
    if (build_cfg(g, c)) {
        free(c);
        while (g_nports > n0) jack_port_unregister(g_client, g_ports[--g_nports].p);
        drop_unused_dsp();
        return -1;
    }
    publish(c);
    g_live_spec = *g;
    drop_unused_ports();
    drop_unused_dsp();
    return 0;
}

static void apply_graph(const fx_graph_t *g) {
    int order[FX_MAXSLOT], next[FX_MAXSLOT];
    if (fx_order(g, order, next)) { fprintf(stderr, "matfx: grafo con un ciclo, ignorato\n"); return; }
    if (g->master) master_set(&g_master, g->master_db, g->master_limit);
    if (g_live && same_structure(g, &g_live_spec)) {                 /* solo livelli e parametri */
        for (int i = 0; i < g->n; i++) {
            const fx_spec_t *sp = &g->s[i];
            int li = find_live(sp->id);
            if (li < 0) continue;
            dsp_t *d = g_live->s[li].d;
            for (int k = 0; k < sp->nsend; k++) {
                int idx = sname_index(d, sp->snd[k].src);
                if (idx >= 0) atomic_store_explicit(&d->slvl[idx], sp->snd[k].lvl, memory_order_relaxed);
            }
            if (sp->np) set_params(d, sp->p, sp->np);
        }
        g_live_spec = *g;
        return;
    }
    if (!try_graph(g)) return;
    int stale = 0;                                       /* porte che il grafo nuovo non usa e che gli tolgono posto */
    for (int i = 0; i < g_nports; i++) stale += !g_ports[i].used;
    cfg_t *none = stale ? calloc(1, sizeof *none) : NULL;
    if (none) {                                          /* un istante senza effetti per liberarle, poi si riprova */
        fx_graph_t prev = g_live_spec;
        publish(none);
        drop_unused_ports();
        if (!try_graph(g)) return;
        if (try_graph(&prev)) fprintf(stderr, "matfx: grafo di prima non ripristinato\n");
    }
    fprintf(stderr, "matfx: grafo rifiutato: porte JACK o memoria insufficienti\n");
}

static void handle(char *buf, int sock, const struct sockaddr_in *from) {
    if (buf[0] == 'G') {
        fx_graph_t g;
        char err[128];
        if (fx_parse(buf, &g, err, sizeof err)) { fprintf(stderr, "matfx: grafo rifiutato: %s\n", err); return; }
        apply_graph(&g);
        return;
    }
    char *tok[28], *sv = NULL;
    int nt = 0;
    for (char *t = strtok_r(buf, " \t\r\n", &sv); t && nt < 28; t = strtok_r(NULL, " \t\r\n", &sv)) tok[nt++] = t;
    if (nt >= 3 && !strcmp(tok[0], "p")) {                 /* parametri: l'istanza deve esserci */
        int i = find_live(tok[1]);
        if (i < 0) return;
        double v[FX_MAXP];
        int np = 0;
        for (; np < FX_MAXP && 2 + np < nt; np++) v[np] = atof(tok[2 + np]);
        set_params(g_live->s[i].d, v, np);
    } else if (nt == 3 && !strcmp(tok[0], "m")) {          /* volume e limitatore del Master */
        if (g_live && g_live->master) master_set(&g_master, atof(tok[1]), atoi(tok[2]));
    } else if (nt == 1 && !strcmp(tok[0], "q")) {          /* livelli del Master */
        float l = 0, r = 0, gr = 1;
        int on = g_live && g_live->master;
        if (on) master_read(&g_master, &l, &r, &gr);
        char out[96];
        int len = snprintf(out, sizeof out, "m %d %.5f %.5f %.5f\n", on, l, r, gr);
        sendto(sock, out, (size_t)len, 0, (const struct sockaddr *)from, sizeof *from);
    } else if (nt == 1 && !strcmp(tok[0], "c")) {          /* carico reale: "c <cpu %> <xrun>" */
        char out[64];
        int len = snprintf(out, sizeof out, "c %.1f %d\n", (double)jack_cpu_load(g_client), atomic_load_explicit(&g_xruns, memory_order_relaxed));
        sendto(sock, out, (size_t)len, 0, (const struct sockaddr *)from, sizeof *from);
    } else if (nt == 2 && !strcmp(tok[0], "r")) {          /* riduzione del compressore: "r <id> <dB>" (anche il gate) */
        int i = find_live(tok[1]);
        float gr = 0;
        if (i >= 0 && g_live->s[i].d->type == FX_T_COMP) gr = atomic_load_explicit(&((comp_t *)g_live->s[i].d->st)->gr_db, memory_order_relaxed);
        if (i >= 0 && g_live->s[i].d->type == FX_T_GATE) gr = atomic_load_explicit(&((gate_t *)g_live->s[i].d->st)->gr_db, memory_order_relaxed);
        char out[64];
        int len = snprintf(out, sizeof out, "r %s %.2f\n", tok[1], gr);
        sendto(sock, out, (size_t)len, 0, (const struct sockaddr *)from, sizeof *from);
    } else if (nt == 4 && !strcmp(tok[0], "l")) {          /* livello di un send */
        int i = find_live(tok[1]);
        if (i < 0) return;
        dsp_t *d = g_live->s[i].d;
        for (int k = 0; k < d->nsname; k++)
            if (!strcmp(d->sname[k], tok[2])) atomic_store_explicit(&d->slvl[k], fx_clamp01f(atof(tok[3])), memory_order_relaxed);
    }
}

int main(int argc, char **argv) {
    int port = 7393;
    const char *name = "matfx";
    for (int i = 1; i + 1 < argc; i += 2) {
        if (!strcmp(argv[i], "--port")) port = atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--name")) name = argv[i + 1];
        else { fprintf(stderr, "argomento sconosciuto: %s\n", argv[i]); return 2; }
    }
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);

    jack_status_t st;
    g_client = jack_client_open(name, JackNoStartServer, &st);
    if (!g_client) { fprintf(stderr, "matfx: JACK non raggiungibile (stato %d)\n", (int)st); return 1; }
    g_fs = jack_get_sample_rate(g_client);
    master_init(&g_master, g_fs);
    g_alive = jack_port_register(g_client, "alive", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    if (!g_alive) { fprintf(stderr, "matfx: porta alive non registrata\n"); return 1; }
    jack_set_process_callback(g_client, process, NULL);
    jack_on_shutdown(g_client, on_shutdown, NULL);
    jack_set_xrun_callback(g_client, on_xrun, NULL);

    int sock = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (sock < 0 || bind(sock, (struct sockaddr *)&a, sizeof a) != 0) {
        fprintf(stderr, "matfx: porta UDP %d non disponibile: %s\n", port, strerror(errno));
        return 1;
    }
    struct timeval tv = { 1, 0 };                              /* sveglia ogni secondo per controllare g_quit */
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);

    if (jack_activate(g_client)) { fprintf(stderr, "matfx: attivazione fallita\n"); return 1; }
    printf("matfx: %s a %.0f Hz, UDP %d\n", name, g_fs, port);
    fflush(stdout);

    static char buf[8192];
    while (!g_quit) {
        struct sockaddr_in from;
        socklen_t flen = sizeof from;
        ssize_t r = recvfrom(sock, buf, sizeof buf - 1, 0, (struct sockaddr *)&from, &flen);
        if (r <= 0) continue;                                   /* timeout o segnale */
        buf[r] = 0;
        handle(buf, sock, &from);
    }
    jack_client_close(g_client);
    close(sock);
    return 0;
}
