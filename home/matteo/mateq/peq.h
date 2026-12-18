/* peq.h - equalizzatore parametrico stile XR18: low cut + 4 bande con tipo, frequenza, guadagno e Q a scelta, stereo.
 * Lo usano matape (uno per traccia audio, al posto di eq.h) e matfx (tipo `peq`, per le strisce strumento e i bus).
 *
 * Parametri normalizzati 0..1 (18, in quest'ordine; li calcolano uguali la pagina, peq_curve.js, e il Python):
 *   0 lc_on (>= 0,5 = acceso)   1 lc_freq (20..400 Hz, log; passa-alto 12 dB/ott)
 *   poi per ogni banda b = 0..3, a partire da 2 + 4b:
 *   type (si sceglie il piu' vicino: 0 low cut, 0,25 shelf basso, 0,5 campana, 0,75 shelf alto, 1 high cut),
 *   freq (20 Hz..20 kHz, log), gain (+-15 dB, 0,5 = 0), q (0,3..10, log; negli shelf e nei tagli e' la risonanza).
 * Una banda campana/shelf a 0 dB e il low cut spento sono "piatti" e si saltano; tutto piatto = copia bit per bit.
 * I tagli (tipo 0 e 1) non sono mai piatti: sono sempre attivi.
 *
 * Passaggio dei parametri e regole di tempo reale come eq.h: coefficienti calcolati nel thread di controllo (double),
 * seqlock con float atomici, rampa lineare dei coefficienti su un periodo (niente scatti), ciclo audio senza attese
 * e senza chiamate di libreria. Costo: al piu' 5 biquad per canale.
 */
#ifndef MATEQ_PEQ_H
#define MATEQ_PEQ_H

#include "eq.h"

#define PEQ_SECT 5                 /* low cut + 4 bande */
#define PEQ_NP 18
#define PEQ_MAX_DB 15.0

enum { PEQ_LCUT, PEQ_LSHELF, PEQ_BELL, PEQ_HSHELF, PEQ_HCUT };

/* Valori di fabbrica (normalizzati): low cut spento a 80 Hz, shelf 100 Hz, campane 500 Hz e 2,5 kHz, shelf 8 kHz,
 * tutto a 0 dB. Le frequenze: v = log(f/20)/log(1000). */
static const double PEQ_DEFAULT[PEQ_NP] = {
    0.0, 0.4628,                                   /* lc spento, 80 Hz */
    0.25, 0.2311, 0.5, 0.3333,                     /* shelf basso 100 Hz, Q 0,97 (~ S = 1) */
    0.5, 0.4659, 0.5, 0.4,                         /* campana 500 Hz, Q 1,2 */
    0.5, 0.6990, 0.5, 0.4,                         /* campana 2,5 kHz, Q 1,2 */
    0.75, 0.8004, 0.5, 0.3333,                     /* shelf alto 8 kHz */
};

static inline double peq_freq(double v) { return 20.0 * pow(1000.0, v); }
static inline double peq_lcfreq(double v) { return 20.0 * pow(20.0, v); }
static inline double peq_gain(double v) { return (v - 0.5) * 2.0 * PEQ_MAX_DB; }
static inline double peq_q(double v) { return 0.3 * pow(10.0 / 0.3, v); }
static inline int peq_type(double v) { return (int)(v * 4.0 + 0.5); }
static inline double peq_c01(double v) { return v != v ? 0.0 : v < 0 ? 0.0 : v > 1 ? 1.0 : v; }

typedef struct {
    /* thread audio */
    float cur[PEQ_SECT][EQ_NCOEF];
    float tgt[PEQ_SECT][EQ_NCOEF];
    float step[PEQ_SECT][EQ_NCOEF];
    float z[2][PEQ_SECT][2];
    int ramping;
    int tgt_flat[PEQ_SECT];
    int cur_flat[PEQ_SECT];
    uint32_t seen;
    /* thread di controllo */
    _Atomic uint32_t seq;
    _Atomic float pend[PEQ_SECT][EQ_NCOEF];
    _Atomic int pend_flat[PEQ_SECT];
} peq_t;

/* Coefficienti RBJ di una sezione (kind come enum, f in Hz, db, Q). -> 1 se piatta (identita'). */
static int peq_design(int kind, double fs, double f, double db, double Q, double c[EQ_NCOEF]) {
    if ((kind == PEQ_LSHELF || kind == PEQ_BELL || kind == PEQ_HSHELF) && fabs(db) < EQ_FLAT_DB) {
        c[0] = 1; c[1] = c[2] = c[3] = c[4] = 0;
        return 1;
    }
    const double PI = 3.14159265358979323846;
    if (f > fs * 0.45) f = fs * 0.45;
    if (f < 10.0) f = 10.0;
    double A = pow(10.0, db / 40.0), w0 = 2.0 * PI * f / fs, cs = cos(w0), sn = sin(w0), al = sn / (2.0 * Q);
    double b0, b1, b2, a0, a1, a2;
    switch (kind) {
    case PEQ_LCUT:
        b0 = (1 + cs) / 2; b1 = -(1 + cs); b2 = b0; a0 = 1 + al; a1 = -2 * cs; a2 = 1 - al; break;
    case PEQ_HCUT:
        b0 = (1 - cs) / 2; b1 = 1 - cs; b2 = b0; a0 = 1 + al; a1 = -2 * cs; a2 = 1 - al; break;
    case PEQ_BELL:
        b0 = 1 + al * A; b1 = -2 * cs; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * cs; a2 = 1 - al / A; break;
    case PEQ_LSHELF: {
        double s = 2 * sqrt(A) * al;
        b0 = A * ((A + 1) - (A - 1) * cs + s); b1 = 2 * A * ((A - 1) - (A + 1) * cs); b2 = A * ((A + 1) - (A - 1) * cs - s);
        a0 = (A + 1) + (A - 1) * cs + s; a1 = -2 * ((A - 1) + (A + 1) * cs); a2 = (A + 1) + (A - 1) * cs - s; break; }
    default: { /* PEQ_HSHELF */
        double s = 2 * sqrt(A) * al;
        b0 = A * ((A + 1) + (A - 1) * cs + s); b1 = -2 * A * ((A - 1) + (A + 1) * cs); b2 = A * ((A + 1) + (A - 1) * cs - s);
        a0 = (A + 1) - (A - 1) * cs + s; a1 = 2 * ((A - 1) - (A + 1) * cs); a2 = (A + 1) - (A - 1) * cs - s; break; }
    }
    c[0] = b0 / a0; c[1] = b1 / a0; c[2] = b2 / a0; c[3] = a1 / a0; c[4] = a2 / a0;
    return 0;
}

static void peq_init(peq_t *e) {
    memset(e, 0, sizeof *e);
    for (int s = 0; s < PEQ_SECT; s++) {
        e->cur[s][0] = e->tgt[s][0] = 1.0f;
        e->tgt_flat[s] = e->cur_flat[s] = 1;
        atomic_store_explicit(&e->pend[s][0], 1.0f, memory_order_relaxed);
        atomic_store_explicit(&e->pend_flat[s], 1, memory_order_relaxed);
    }
}

static void peq_publish(peq_t *e, double c[PEQ_SECT][EQ_NCOEF], const int flat[PEQ_SECT]) {
    uint32_t s = atomic_load_explicit(&e->seq, memory_order_relaxed);
    atomic_store_explicit(&e->seq, s + 1, memory_order_release);          /* dispari: aggiornamento in corso */
    for (int b = 0; b < PEQ_SECT; b++) {
        for (int k = 0; k < EQ_NCOEF; k++) atomic_store_explicit(&e->pend[b][k], (float)c[b][k], memory_order_relaxed);
        atomic_store_explicit(&e->pend_flat[b], flat[b], memory_order_relaxed);
    }
    atomic_store_explicit(&e->seq, s + 2, memory_order_release);
}

/* Thread di controllo: np valori normalizzati (quelli mancanti prendono PEQ_DEFAULT). */
static void peq_set(peq_t *e, double fs, const double *p, int np) {
    double v[PEQ_NP], c[PEQ_SECT][EQ_NCOEF];
    int flat[PEQ_SECT];
    for (int i = 0; i < PEQ_NP; i++) v[i] = peq_c01(i < np ? p[i] : PEQ_DEFAULT[i]);
    if (v[0] >= 0.5) flat[0] = peq_design(PEQ_LCUT, fs, peq_lcfreq(v[1]), 0, 0.7071, c[0]);
    else { flat[0] = 1; c[0][0] = 1; c[0][1] = c[0][2] = c[0][3] = c[0][4] = 0; }
    for (int b = 0; b < 4; b++) {
        const double *w = v + 2 + 4 * b;
        flat[b + 1] = peq_design(peq_type(w[0]), fs, peq_freq(w[1]), peq_gain(w[2]), peq_q(w[3]), c[b + 1]);
    }
    peq_publish(e, c, flat);
}

/* Thread di controllo: il vecchio EQ a 3 bande (dB) sulle stesse frequenze e pendenze di eq.h (shelf 100 Hz,
 * campana 1 kHz Q 0,7, shelf 8 kHz; S = 1 equivale a Q 0,7071): i progetti salvati suonano uguale. */
static void peq_set_legacy(peq_t *e, double fs, double low, double mid, double high) {
    double c[PEQ_SECT][EQ_NCOEF];
    int flat[PEQ_SECT];
    flat[0] = flat[3] = 1;
    c[0][0] = c[3][0] = 1; c[0][1] = c[0][2] = c[0][3] = c[0][4] = 0; c[3][1] = c[3][2] = c[3][3] = c[3][4] = 0;
    flat[1] = peq_design(PEQ_LSHELF, fs, EQ_LOW_HZ, eq_clampdb(low), 0.70710678, c[1]);
    flat[2] = peq_design(PEQ_BELL, fs, EQ_MID_HZ, eq_clampdb(mid), EQ_MID_Q, c[2]);
    flat[4] = peq_design(PEQ_HSHELF, fs, EQ_HIGH_HZ, eq_clampdb(high), 0.70710678, c[4]);
    peq_publish(e, c, flat);
}

static inline void peq_pickup(peq_t *e, uint32_t n) {
    uint32_t s1 = atomic_load_explicit(&e->seq, memory_order_acquire);
    if ((s1 & 1u) || s1 == e->seen) return;
    float t[PEQ_SECT][EQ_NCOEF];
    int fl[PEQ_SECT];
    for (int b = 0; b < PEQ_SECT; b++) {
        for (int k = 0; k < EQ_NCOEF; k++) t[b][k] = atomic_load_explicit(&e->pend[b][k], memory_order_relaxed);
        fl[b] = atomic_load_explicit(&e->pend_flat[b], memory_order_relaxed);
    }
    atomic_thread_fence(memory_order_acquire);
    if (atomic_load_explicit(&e->seq, memory_order_relaxed) != s1) return;
    e->seen = s1;
    for (int b = 0; b < PEQ_SECT; b++) {
        memcpy(e->tgt[b], t[b], sizeof t[b]);
        e->tgt_flat[b] = fl[b];
        for (int k = 0; k < EQ_NCOEF; k++) e->step[b][k] = (e->tgt[b][k] - e->cur[b][k]) / (float)n;
    }
    e->ramping = (int)n;
}

/* Un periodo di n campioni, due canali. In e out possono coincidere. */
static void peq_process(peq_t *e, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    peq_pickup(e, n);
    int active = e->ramping > 0;
    for (int b = 0; b < PEQ_SECT && !active; b++) if (!e->cur_flat[b]) active = 1;
    if (outL != inL) memcpy(outL, inL, n * sizeof(float));
    if (outR != inR) memcpy(outR, inR, n * sizeof(float));
    if (!active) return;
    if (e->ramping > 0) {
        uint32_t m = n < (uint32_t)e->ramping ? n : (uint32_t)e->ramping;
        for (uint32_t i = 0; i < n; i++) {
            for (int b = 0; b < PEQ_SECT; b++) {
                if (e->cur_flat[b] && e->tgt_flat[b]) continue;
                if (i < m) for (int k = 0; k < EQ_NCOEF; k++) e->cur[b][k] += e->step[b][k];
                outL[i] = eq_biquad(e->cur[b], e->z[0][b], outL[i]);
                outR[i] = eq_biquad(e->cur[b], e->z[1][b], outR[i]);
            }
        }
        e->ramping -= (int)m;
        if (e->ramping <= 0) {
            e->ramping = 0;
            for (int b = 0; b < PEQ_SECT; b++) {
                memcpy(e->cur[b], e->tgt[b], sizeof e->cur[b]);
                e->cur_flat[b] = e->tgt_flat[b];
                if (e->cur_flat[b]) { memset(e->z[0][b], 0, sizeof e->z[0][b]); memset(e->z[1][b], 0, sizeof e->z[1][b]); }
            }
        }
        return;
    }
    int mono = outL == outR || !memcmp(outL, outR, n * sizeof(float));   /* ingresso mono: un canale solo */
    for (int b = 0; b < PEQ_SECT; b++) {
        if (e->cur_flat[b]) continue;
        const float *c = e->cur[b];
        float *zl = e->z[0][b], *zr = e->z[1][b];
        if (mono) {
            for (uint32_t i = 0; i < n; i++) outL[i] = eq_biquad(c, zl, outL[i]);
            memcpy(zr, zl, sizeof e->z[1][b]);
        } else {
            for (uint32_t i = 0; i < n; i++) {
                outL[i] = eq_biquad(c, zl, outL[i]);
                outR[i] = eq_biquad(c, zr, outR[i]);
            }
        }
    }
    if (mono) memcpy(outR, outL, n * sizeof(float));
}

static inline int peq_idle(peq_t *e) {
    for (int b = 0; b < PEQ_SECT; b++) if (!e->cur_flat[b]) return 0;
    return !e->ramping && atomic_load_explicit(&e->seq, memory_order_acquire) == e->seen;
}

static inline void peq_clear_state(peq_t *e) { memset(e->z, 0, sizeof e->z); }

static inline void peq_snap(peq_t *e) {
    peq_pickup(e, 1);
    if (e->ramping) {
        memcpy(e->cur, e->tgt, sizeof e->cur);
        memcpy(e->cur_flat, e->tgt_flat, sizeof e->cur_flat);
        e->ramping = 0;
    }
    peq_clear_state(e);
}

#endif
