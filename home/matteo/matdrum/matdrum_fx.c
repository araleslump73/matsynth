/* matdrum_fx.c - catena di effetti per pezzo di Matdrum: vedi matdrum_fx.h. Riusa i DSP di matfx (../mateq). */
#include "matdrum_fx.h"
#include "peq.h"
#include "gate.h"
#include "comp.h"
#include "drive.h"
#include "transient.h"

#define MD_BLK 256

struct md_chain {
    double fs;
    _Atomic int on[MD_STAGES];
    double p[MD_STAGES][MD_MAXP];       /* ultimi valori, per il clone (thread di controllo) */
    int np[MD_STAGES];
    gate_t gate;
    transient_t tr;
    peq_t eq;
    comp_t comp;
    drive_t drive;
};

static const int NP[MD_STAGES] = {5, 2, PEQ_NP, 6, 6};

int md_chain_nparams(int stage) { return stage >= 0 && stage < MD_STAGES ? NP[stage] : 0; }

md_chain *md_chain_new(double fs) {
    md_chain *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    c->fs = fs;
    gate_init(&c->gate, fs);
    transient_init(&c->tr, fs);
    peq_init(&c->eq);
    comp_init(&c->comp, fs);
    drive_init(&c->drive, fs);
    return c;
}

void md_chain_free(md_chain *c) { free(c); }

void md_chain_set(md_chain *c, int stage, const double *p, int np) {
    if (stage < 0 || stage >= MD_STAGES) return;
    if (np > NP[stage]) np = NP[stage];
    for (int i = 0; i < np; i++) c->p[stage][i] = p[i];
    if (np > c->np[stage]) c->np[stage] = np;
    const double *v = c->p[stage];
    int n = c->np[stage];
#define V(i, d) ((i) < n ? v[i] : (d))
    switch (stage) {
    case MD_GATE: gate_set(&c->gate, V(0, .4), V(1, .3), V(2, .3), V(3, .3), V(4, 0)); break;
    case MD_TRANS: transient_set(&c->tr, V(0, .5), V(1, .5)); break;
    case MD_EQ: peq_set(&c->eq, c->fs, v, n); break;
    case MD_COMP: comp_set(&c->comp, V(0, .5), V(1, 0), V(2, .2), V(3, .4), V(4, 0), V(5, 1)); break;
    case MD_DRIVE: drive_set(&c->drive, V(0, .4), V(1, .5), V(2, .5), V(3, 0), V(4, .5), V(5, .5)); break;
    }
#undef V
}

void md_chain_enable(md_chain *c, int stage, int on) {
    if (stage >= 0 && stage < MD_STAGES) atomic_store_explicit(&c->on[stage], on ? 1 : 0, memory_order_relaxed);
}

int md_chain_enabled(const md_chain *c, int stage) {
    return stage >= 0 && stage < MD_STAGES && atomic_load_explicit(&((md_chain *)c)->on[stage], memory_order_relaxed);
}

int md_chain_active_mask(md_chain *c) {
    int m = 0;
    for (int s = 0; s < MD_STAGES; s++) if (md_chain_enabled(c, s)) m |= 1 << s;
    return m;
}

void md_chain_process(md_chain *c, float *L, float *R, uint32_t n, int skip) {
    int on[MD_STAGES];
    for (int s = 0; s < MD_STAGES; s++) on[s] = atomic_load_explicit(&c->on[s], memory_order_relaxed) && !(skip & (1 << s));
    if (on[MD_EQ]) peq_process(&c->eq, L, R, L, R, n);
    if (on[MD_GATE]) gate_process(&c->gate, L, R, L, R, n);
    if (on[MD_TRANS]) transient_process(&c->tr, L, R, L, R, n);
    if (on[MD_COMP]) comp_process(&c->comp, L, R, L, R, n);
    if (on[MD_DRIVE]) drive_process(&c->drive, L, R, L, R, n);
}

float md_chain_gr(md_chain *c, int stage) {
    if (stage == MD_GATE) return atomic_load_explicit(&c->gate.gr_db, memory_order_relaxed);
    if (stage == MD_COMP) return atomic_load_explicit(&c->comp.gr_db, memory_order_relaxed);
    return 0.0f;
}

void md_chain_snap(md_chain *c) { peq_snap(&c->eq); }

void md_chain_quiet(md_chain *c) {
    if (c->eq.ramping || atomic_load_explicit(&c->eq.seq, memory_order_acquire) != c->eq.seen) peq_snap(&c->eq);
}

md_chain *md_chain_clone(const md_chain *src, double fs) {
    md_chain *c = md_chain_new(fs);
    if (!c) return NULL;
    for (int s = 0; s < MD_STAGES; s++) {
        if (src->np[s]) md_chain_set(c, s, src->p[s], src->np[s]);
        md_chain_enable(c, s, md_chain_enabled(src, s));
    }
    peq_snap(&c->eq);                     /* coefficienti subito al valore finale: niente rampa sul colpo */
    return c;
}

void md_bake(md_chain *c, const float *in, uint32_t n, int ch, float *out, uint32_t outn, int mask) {
    float L[MD_BLK], R[MD_BLK];
    /* stato pulito: ogni colpo come se suonasse da solo */
    gate_init(&c->gate, c->fs);
    transient_init(&c->tr, c->fs);
    peq_clear_state(&c->eq);
    drive_init(&c->drive, c->fs);
    if (c->np[MD_GATE]) md_chain_set(c, MD_GATE, c->p[MD_GATE], c->np[MD_GATE]);
    if (c->np[MD_TRANS]) md_chain_set(c, MD_TRANS, c->p[MD_TRANS], c->np[MD_TRANS]);
    if (c->np[MD_DRIVE]) md_chain_set(c, MD_DRIVE, c->p[MD_DRIVE], c->np[MD_DRIVE]);
    int skip = ~mask;
    for (uint32_t b = 0; b < outn; b += MD_BLK) {
        uint32_t m = outn - b < MD_BLK ? outn - b : MD_BLK;
        for (uint32_t i = 0; i < m; i++) {
            uint32_t k = b + i;
            if (k < n) { L[i] = in[k * ch]; R[i] = ch == 2 ? in[k * 2 + 1] : L[i]; }
            else L[i] = R[i] = 0.0f;
        }
        md_chain_process(c, L, R, m, skip);
        for (uint32_t i = 0; i < m; i++) {
            if (ch == 2) { out[(b + i) * 2] = L[i]; out[(b + i) * 2 + 1] = R[i]; }
            else out[b + i] = L[i];
        }
    }
}
