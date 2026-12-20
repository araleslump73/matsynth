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
    CHECK(FX_MAXSLOT == 16 && FX_MAXP == 20, "limiti attesi 16 istanze e 20 parametri");
    {   /* esattamente FX_MAXSLOT istanze: accettate; la 17a e' rifiutata (sopra) */
        char ok16[1024] = "G\n";
        for (int i = 0; i < FX_MAXSLOT; i++) { char l[40]; snprintf(l, sizeof l, "S s%d eq insert 1 -\n", i); strcat(ok16, l); }
        CHECK(parse(ok16, &g, err) == 0 && g.n == 16, "16 istanze rifiutate: %s", err);
        /* riga P con 20 numeri (np_min..np_max del tipo permettendo): il tokenizer non deve troncarla */
        char l20[512];
        int off = snprintf(l20, sizeof l20, "G\nS a eq insert 1 -\nP a 1 2 3");
        for (int i = 3; i < 20; i++) off += snprintf(l20 + off, sizeof l20 - off, " 0.5");
        int rc = parse(l20, &g, err);
        CHECK(rc == -1 && strstr(err, "P a"), "P con 20 numeri su eq: atteso rifiuto per np_max, dato '%s'", err);
    }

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

    /* tipi da chitarra: nomi, send ammessi solo a rev/chorus/delay, numero di parametri per tipo */
    CHECK(parse("G\nS c1 comp insert 1 d1\nS d1 drive insert 1 k1\nS k1 cab insert 1 ch1\nS ch1 chorus insert 1 ph1\n"
                "S ph1 phaser insert 1 tr1\nS tr1 trem insert 1 dl1\nS dl1 delay insert 1 -\n"
                "P c1 0.4 0.5 0.2 0.4 0.1\nP d1 0.5 0.5 0.5 0\nP k1 0 0.5 0.5 1\nP ch1 0.3 0.5 0.4 1\n"
                "P ph1 0.3 0.7 0.4 0 0.5\nP tr1 0.4 0.6 0 0.5\nP dl1 0.3 0.4 0.6 0.3 1\n", &g, err) == 0, "catena chitarra rifiutata: %s", err);
    CHECK(g.n == 7 && g.s[0].type == 2 && g.s[1].type == 3 && g.s[2].type == 4 && g.s[3].type == 5 && g.s[4].type == 6 && g.s[5].type == 7 && g.s[6].type == 8, "tipi letti male");
    CHECK(g.s[0].np == 5 && g.s[1].np == 4 && g.s[4].np == 5 && g.s[6].p[4] == 1, "parametri dei tipi nuovi letti male");
    CHECK(fx_order(&g, order, next) == 0 && order[0] == 0 && order[6] == 6, "catena comp->...->delay ordinata male");
    CHECK(parse("G\nS a chorus send 1 -\nN a cguitar 0.5\nS b delay send 1 -\n", &g, err) == 0, "send di chorus/delay rifiutato: %s", err);
    CHECK(parse("G\nS a drive send 1 -\n", &g, err) == -1, "drive send accettato");
    CHECK(parse("G\nS a comp send 1 -\n", &g, err) == -1, "comp send accettato");
    CHECK(parse("G\nS a cab send 1 -\n", &g, err) == -1, "cab send accettato");
    CHECK(parse("G\nS a phaser send 1 -\n", &g, err) == -1, "phaser send accettato");
    CHECK(parse("G\nS a trem send 1 -\n", &g, err) == -1, "trem send accettato");
    CHECK(parse("G\nS a eq insert 1 -\nP a 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19\n", &g, err) == -1, "EQ con 19 numeri accettato");
    CHECK(parse("G\nS a delay insert 1 -\nP a 1 2 3 4 5 6\n", &g, err) == -1, "delay con 6 numeri accettato");
    CHECK(parse("G\nS a delay insert 1 -\nP a\n", &g, err) == -1, "P senza numeri accettato");
    CHECK(parse("G\nS a octaver insert 1 -\n", &g, err) == -1, "tipo sconosciuto accettato");

    if (fails) { printf("%d controlli falliti\n", fails); return 1; }
    printf("fxgraph_selftest: tutto ok\n");
    return 0;
}
