/* fxgraph_selftest - prova offline di fxgraph.h (nessun JACK). Esce con 0 solo se tutto passa. */
#include <stdio.h>
#include <string.h>

#include "fxgraph.h"

static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { fails++; printf("FALLITO: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

static int parse(const char *t, fx_graph_t *g, char *err) {
    char buf[2048];
    snprintf(buf, sizeof buf, "%s", t);
    err[0] = 0;
    return fx_parse(buf, g, err, 128);
}

int main(void) {
    fx_graph_t g;
    char err[128];
    int order[FX_MAXSLOT], next[FX_MAXSLOT];

    /* grafo normale: eq1 -> rev1 (catena), rev2 send con due sorgenti */
    CHECK(parse("G\nS eq1 eq insert 1 rev1\nS rev1 rev insert 1 -\nS rev2 rev send 1 -\nN rev2 epiano 0.4\nN rev2 solina 0.7\n"
                "P eq1 0 3 -2\nP rev1 0.2 0.5 0.5 0.25 0.55\nP rev2 0.5 0.5 0.5 0\n", &g, err) == 0, "grafo valido rifiutato: %s", err);
    CHECK(g.n == 3, "istanze lette: %d", g.n);
    CHECK(g.s[2].nsend == 2 && g.s[2].snd[1].lvl > 0.69f && g.s[2].snd[1].lvl < 0.71f, "send letti male");
    CHECK(g.s[0].np == 3 && g.s[0].p[2] == -2, "parametri eq letti male");
    CHECK(g.s[1].np == 5 && g.s[2].np == 4, "numero di parametri rev letto male");
    CHECK(fx_order(&g, order, next) == 0, "ordine rifiutato");
    CHECK(next[0] == 1 && next[1] == -1 && next[2] == -1, "next sbagliato");
    int pos_eq = -1, pos_rev = -1;
    for (int k = 0; k < g.n; k++) { if (order[k] == 0) pos_eq = k; if (order[k] == 1) pos_rev = k; }
    CHECK(pos_eq >= 0 && pos_rev >= 0 && pos_eq < pos_rev, "eq1 deve venire prima di rev1 (%d, %d)", pos_eq, pos_rev);

    /* ordine con la catena scritta al contrario */
    CHECK(parse("G\nS c rev insert 1 -\nS b eq insert 1 c\nS a eq insert 1 b\n", &g, err) == 0, "catena rifiutata");
    CHECK(fx_order(&g, order, next) == 0 && order[0] == 2 && order[1] == 1 && order[2] == 0, "catena a->b->c ordinata male: %d %d %d", order[0], order[1], order[2]);

    /* cicli */
    CHECK(parse("G\nS a eq insert 1 b\nS b eq insert 1 a\n", &g, err) == 0 && fx_order(&g, order, next) == -1, "ciclo a<->b non visto");
    CHECK(parse("G\nS a eq insert 1 a\n", &g, err) == 0 && fx_order(&g, order, next) == -1, "ciclo su se stesso non visto");

    /* id ignoto come uscita = uscita fisica */
    CHECK(parse("G\nS a eq insert 1 zz\n", &g, err) == 0 && fx_order(&g, order, next) == 0 && next[0] == -1, "uscita ignota non trattata come fisica");

    /* errori */
    CHECK(parse("S a eq insert 1 -\n", &g, err) == -1, "manca G");
    CHECK(parse("G\nS a eq send 1 -\n", &g, err) == -1, "EQ send accettato");
    CHECK(parse("G\nS a eq insert 1 -\nS a rev insert 1 -\n", &g, err) == -1, "id doppio accettato");
    CHECK(parse("G\nS A eq insert 1 -\n", &g, err) == -1, "id con maiuscola accettato");
    CHECK(parse("G\nS a rev insert 1 -\nN a x 1\n", &g, err) == -1, "N su un insert accettato");
    CHECK(parse("G\nS a rev send 1 -\nN b x 1\n", &g, err) == -1, "N su istanza ignota accettato");
    CHECK(parse("G\nS a rev insert 1 -\nP a 1 2\n", &g, err) == -1, "P con 2 numeri accettato");
    CHECK(parse("G\nX\n", &g, err) == -1, "riga ignota accettata");
    char many[1024] = "G\n";
    for (int i = 0; i <= FX_MAXSLOT; i++) { char l[40]; snprintf(l, sizeof l, "S s%d eq insert 1 -\n", i); strcat(many, l); }
    CHECK(parse(many, &g, err) == -1, "troppe istanze accettate");

    /* livelli fuori scala e NaN */
    CHECK(parse("G\nS a rev send 1 -\nN a x 7\nN a y nan\nN a z -3\n", &g, err) == 0, "send fuori scala rifiutato");
    CHECK(g.s[0].snd[0].lvl == 1.0f && g.s[0].snd[1].lvl == 0.0f && g.s[0].snd[2].lvl == 0.0f, "livelli non limitati");

    /* stadio Master: riga M e uscita "^" */
    CHECK(parse("G\nS eq1 eq insert 1 ^\nS rev1 rev send 1 ^\nM 1 6.5 1\n", &g, err) == 0, "grafo col Master rifiutato: %s", err);
    CHECK(g.master == 1 && g.master_db == 6.5 && g.master_limit == 1, "riga M letta male");
    CHECK(g.s[0].tomaster && g.s[1].tomaster && g.s[0].out[0] == 0, "uscita ^ letta male");
    CHECK(fx_order(&g, order, next) == 0 && next[0] == -1 && next[1] == -1, "uscita ^ non e' una catena");
    CHECK(parse("G\nS eq1 eq insert 1 -\n", &g, err) == 0 && !g.master && !g.s[0].tomaster, "senza M il Master deve essere spento");
    CHECK(parse("G\nS eq1 eq insert 1 ^\n", &g, err) == -1, "uscita ^ col Master spento accettata");
    CHECK(parse("G\nM 1 0\n", &g, err) == -1, "riga M corta accettata");
    CHECK(parse("G\nM 0 0 1\n", &g, err) == 0 && g.n == 0 && !g.master, "riga M spenta rifiutata");

    if (fails) { printf("%d controlli falliti\n", fails); return 1; }
    printf("fxgraph_selftest: tutto ok\n");
    return 0;
}
