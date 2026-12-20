/* fxgraph.h - descrizione del grafo degli effetti di matfx: lettura del testo ricevuto per UDP, controlli e ordine
 * di calcolo. Solo C puro, niente JACK: lo prova fxgraph_selftest.c.
 *
 * Formato (un datagramma, righe separate da '\n'; la prima riga e' "G"):
 *   G
 *   S <id> <tipo> <insert|send> <0|1> <uscita>        uno per istanza; tipo = uno di FX_TYPES (eq rev comp drive cab chorus
 *                                                       phaser trem delay); send solo per i tipi con send_ok (rev chorus delay);
 *                                                       uscita = "-" (le uscite fisiche le collega
 *                                                       jack_routes.py) oppure l'id di un'altra istanza
 *   N <id> <sorgente> <livello>                       send: una riga per sorgente, livello 0..1
 *   P <id> v1 v2 ...                                  da np_min a FX_MAXP numeri; eq e peq: 18 valori 0..1 (peq.h); gli altri 0..1,
 *                                                       nell'ordine di FX_TYPES.par (rev: mix decay damp pre lowcut; comp: thresh
 *                                                       ratio attack release makeup; drive: gain tone level type; cab: model low
 *                                                       presence mix; chorus: rate depth mix voices; phaser: rate depth feedback
 *                                                       stages mix; trem: rate depth shape stereo; delay: time feedback tone mix pingpong)
 *   M <0|1> <dB> <limitatore 0|1>                     stadio Master (master.h): con 1 matfx apre master_in/master_out;
 *                                                       un'istanza con uscita "^" esce dentro il Master (senza JACK)
 * Limiti: FX_MAXSLOT (16) istanze, FX_MAXP (20) numeri per riga P; un datagramma "p" porta al massimo 22 token (letti fino a 28).
 * L'insieme e' lo stato completo: cio' che non e' elencato sparisce.
 * Se non ci sta (porte JACK o memoria) matfx lo rifiuta per intero e tiene quello di prima.
 */
#ifndef MATFX_FXGRAPH_H
#define MATFX_FXGRAPH_H

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FX_MAXSLOT 16                    /* istanze massime (Python: fx_link.MAX_INSTANCES) */
#define FX_MAXSRC 8
#define FX_IDLEN 16
#define FX_MAXP 20                       /* numeri massimi di una riga P: la riga ha fino a 22 token (P, id, 20 numeri) */

/* Tipi di effetto: l'indice e' il campo `type`. Stesso ordine di FX_DSP (fxtypes.h). np_min = numero minimo di
 * parametri in una riga P (e in un "p"); send_ok = puo' essere un send. */
typedef struct { const char *name; int np_min, np_max, send_ok; } fx_typemeta_t;
static const fx_typemeta_t FX_TYPES[] = {
    { "eq", 1, 18, 0 }, { "rev", 3, 5, 1 }, { "comp", 1, 6, 0 }, { "drive", 1, 6, 0 }, { "cab", 1, 4, 0 },
    { "chorus", 1, 4, 1 }, { "phaser", 1, 5, 0 }, { "trem", 1, 4, 0 }, { "delay", 1, 5, 1 },
    { "amp", 1, 8, 0 }, { "peq", 1, 18, 0 }, { "gate", 1, 5, 0 }, { "flanger", 1, 5, 0 }, { "wah", 1, 5, 0 },
};
#define FX_NTYPES ((int)(sizeof FX_TYPES / sizeof FX_TYPES[0]))

typedef struct {
    char id[FX_IDLEN];
    int type;                       /* indice in FX_TYPES */
    int mode;                       /* 0 = insert, 1 = send (solo i tipi con send_ok) */
    int on;
    char out[FX_IDLEN];             /* "" = uscita fisica, altrimenti id di un'altra istanza */
    int tomaster;                   /* uscita "^": dentro lo stadio Master (out resta "") */
    int nsend;
    struct { char src[FX_IDLEN]; float lvl; } snd[FX_MAXSRC];
    int np;                         /* quanti parametri sono stati dati */
    double p[FX_MAXP];
} fx_spec_t;

typedef struct {
    int n;
    fx_spec_t s[FX_MAXSLOT];
    int master;                     /* riga M: stadio Master acceso */
    double master_db;
    int master_limit;
} fx_graph_t;

static int fx_valid_name(const char *s) {
    size_t n = strlen(s);
    if (n < 1 || n >= FX_IDLEN) return 0;
    for (size_t i = 0; i < n; i++) if (!(islower((unsigned char)s[i]) || isdigit((unsigned char)s[i]) || s[i] == '_')) return 0;
    return 1;
}

static int fx_find(const fx_graph_t *g, const char *id) {
    for (int i = 0; i < g->n; i++) if (!strcmp(g->s[i].id, id)) return i;
    return -1;
}

static float fx_clamp01f(double v) { return v != v ? 0.0f : v < 0 ? 0.0f : v > 1 ? 1.0f : (float)v; }

/* Legge il testo (che modifica). 0 = ok; -1 = errore, con un messaggio in err. */
static int fx_parse(char *text, fx_graph_t *g, char *err, size_t errlen) {
    memset(g, 0, sizeof *g);
    char *save = NULL;
    int first = 1;
#define FX_FAIL(...) do { snprintf(err, errlen, __VA_ARGS__); return -1; } while (0)
    for (char *line = strtok_r(text, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
        char *sv2 = NULL, *tok[28];
        int nt = 0;
        for (char *t = strtok_r(line, " \t\r", &sv2); t && nt < 28; t = strtok_r(NULL, " \t\r", &sv2)) tok[nt++] = t;
        if (!nt) continue;
        if (first) { first = 0; if (!strcmp(tok[0], "G")) continue; FX_FAIL("manca la riga G"); }
        if (!strcmp(tok[0], "S")) {
            if (nt != 6) FX_FAIL("riga S: servono 5 campi");
            if (g->n >= FX_MAXSLOT) FX_FAIL("troppe istanze (massimo %d)", FX_MAXSLOT);
            if (!fx_valid_name(tok[1])) FX_FAIL("id non valido: %s", tok[1]);
            if (fx_find(g, tok[1]) >= 0) FX_FAIL("id doppio: %s", tok[1]);
            fx_spec_t *s = &g->s[g->n];
            strcpy(s->id, tok[1]);
            s->type = -1;
            for (int t = 0; t < FX_NTYPES; t++) if (!strcmp(tok[2], FX_TYPES[t].name)) s->type = t;
            if (s->type < 0) FX_FAIL("tipo sconosciuto: %s", tok[2]);
            if (!strcmp(tok[3], "insert")) s->mode = 0; else if (!strcmp(tok[3], "send")) s->mode = 1; else FX_FAIL("modo sconosciuto: %s", tok[3]);
            if (s->mode == 1 && !FX_TYPES[s->type].send_ok) FX_FAIL("%s non puo' essere un send", tok[2]);
            s->on = atoi(tok[4]) != 0;
            if (!strcmp(tok[5], "^")) s->tomaster = 1;
            else if (strcmp(tok[5], "-")) {
                if (!fx_valid_name(tok[5])) FX_FAIL("uscita non valida: %s", tok[5]);
                strcpy(s->out, tok[5]);
            }
            g->n++;
        } else if (!strcmp(tok[0], "N")) {
            if (nt != 4) FX_FAIL("riga N: servono 3 campi");
            int i = fx_find(g, tok[1]);
            if (i < 0) FX_FAIL("N: istanza sconosciuta %s", tok[1]);
            fx_spec_t *s = &g->s[i];
            if (s->mode != 1) FX_FAIL("N: %s non e' un send", tok[1]);
            if (!fx_valid_name(tok[2])) FX_FAIL("sorgente non valida: %s", tok[2]);
            int k;
            for (k = 0; k < s->nsend; k++) if (!strcmp(s->snd[k].src, tok[2])) break;
            if (k == s->nsend) {
                if (s->nsend >= FX_MAXSRC) FX_FAIL("troppe sorgenti su %s", tok[1]);
                s->nsend++;
            }
            strcpy(s->snd[k].src, tok[2]);
            s->snd[k].lvl = fx_clamp01f(atof(tok[3]));
        } else if (!strcmp(tok[0], "P")) {
            int i = fx_find(g, tok[1]);
            if (i < 0) FX_FAIL("P: istanza sconosciuta %s", tok[1]);
            fx_spec_t *s = &g->s[i];
            s->np = nt - 2;
            if (s->np < FX_TYPES[s->type].np_min || s->np > FX_TYPES[s->type].np_max)
                FX_FAIL("P %s: da %d a %d numeri", tok[1], FX_TYPES[s->type].np_min, FX_TYPES[s->type].np_max);
            for (int k = 0; k < s->np; k++) s->p[k] = atof(tok[2 + k]);
        } else if (!strcmp(tok[0], "M")) {
            if (nt != 4) FX_FAIL("riga M: servono 3 campi");
            g->master = atoi(tok[1]) != 0;
            g->master_db = atof(tok[2]);
            g->master_limit = atoi(tok[3]) != 0;
        } else FX_FAIL("riga sconosciuta: %s", tok[0]);
    }
    if (first) FX_FAIL("datagramma vuoto");
    for (int i = 0; i < g->n; i++) if (g->s[i].tomaster && !g->master) FX_FAIL("%s esce nel Master, che e' spento", g->s[i].id);
#undef FX_FAIL
    return 0;
}

/* Ordine di calcolo: chi alimenta un altro viene prima. next[i] = indice dell'istanza a cui va l'uscita di i (-1 =
 * uscita fisica); order[k] = indice della k-esima istanza da calcolare. 0 = ok, -1 = c'e' un ciclo. */
static int fx_order(const fx_graph_t *g, int order[FX_MAXSLOT], int next[FX_MAXSLOT]) {
    int hops[FX_MAXSLOT];
    for (int i = 0; i < g->n; i++) next[i] = g->s[i].out[0] ? fx_find(g, g->s[i].out) : -1;   /* id ignoto = uscita fisica */
    for (int i = 0; i < g->n; i++) {
        int h = 0, j = i;
        while (next[j] >= 0) { j = next[j]; if (++h > g->n) return -1; }
        hops[i] = h;
    }
    int k = 0;
    for (int h = g->n; h >= 0; h--)                  /* chi ha piu' passi davanti a se' va per primo */
        for (int i = 0; i < g->n; i++) if (hops[i] == h) order[k++] = i;
    return 0;
}

#endif
