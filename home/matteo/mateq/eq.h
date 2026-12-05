/* eq.h - equalizzatore a 3 bande (shelf basso 100 Hz, campana 1 kHz, shelf alto 8 kHz, +-12 dB), stereo.
 *
 * Pensato per il Pi Zero 2 W: tre biquad in float per canale (circa 15 operazioni per campione), niente
 * allocazioni, niente lock, niente printf nel ciclo audio. A impostazioni piatte il segnale e' una copia
 * (bit per bit). Le sezioni piatte si saltano da sole (mid piatto = 2 biquad invece di 3).
 *
 * Passaggio dei parametri dal thread di controllo al ciclo audio: seqlock con float atomici (relaxed) e
 * contatore acquire/release. Il ciclo audio non aspetta mai: se un aggiornamento e' in corso lo prende
 * al periodo dopo. Un cambio di coefficienti si distribuisce su un periodo (interpolazione lineare) cosi'
 * girare una manopola non produce scatti.
 */
#ifndef MATEQ_EQ_H
#define MATEQ_EQ_H

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#if defined(__SSE__)
#include <xmmintrin.h>
#endif

#define EQ_SECTIONS 3
#define EQ_NCOEF 5
#define EQ_LOW_HZ 100.0
#define EQ_MID_HZ 1000.0
#define EQ_MID_Q 0.7
#define EQ_HIGH_HZ 8000.0
#define EQ_MAX_DB 12.0
#define EQ_FLAT_DB 0.05          /* sotto questa soglia la banda e' piatta */

typedef struct {
    /* thread audio */
    float cur[EQ_SECTIONS][EQ_NCOEF];      /* coefficienti in uso: b0 b1 b2 a1 a2 (a0 = 1) */
    float tgt[EQ_SECTIONS][EQ_NCOEF];      /* coefficienti voluti */
    float step[EQ_SECTIONS][EQ_NCOEF];     /* incremento per campione durante la rampa */
    float z[2][EQ_SECTIONS][2];            /* stato (canale, sezione, z1/z2) */
    int ramping;                           /* campioni di rampa ancora da fare */
    int tgt_flat[EQ_SECTIONS];             /* la sezione voluta e' piatta */
    int cur_flat[EQ_SECTIONS];             /* la sezione in uso e' l'identita' esatta */
    uint32_t seen;
    /* thread di controllo */
    _Atomic uint32_t seq;
    _Atomic float pend[EQ_SECTIONS][EQ_NCOEF];
    _Atomic int pend_flat[EQ_SECTIONS];
} eq_t;

/* Denormali a zero: niente picchi di CPU nelle code dei filtri. Va chiamata dal thread audio. */
static inline void eq_set_ftz(void) {
#if defined(__aarch64__)
    uint64_t f;
    __asm__ volatile("mrs %0, fpcr" : "=r"(f));
    f |= (1ULL << 24);
    __asm__ volatile("msr fpcr, %0" : : "r"(f));
#elif defined(__arm__)
    uint32_t f;
    __asm__ volatile("vmrs %0, fpscr" : "=r"(f));
    f |= (1u << 24);
    __asm__ volatile("vmsr fpscr, %0" : : "r"(f));
#elif defined(__SSE__)
    _mm_setcsr(_mm_getcsr() | 0x8040);
#endif
}

static inline int eq_is_flat(double db) { return fabs(db) < EQ_FLAT_DB; }
static inline double eq_clampdb(double db) {
    if (!(db == db)) return 0.0;
    return db > EQ_MAX_DB ? EQ_MAX_DB : (db < -EQ_MAX_DB ? -EQ_MAX_DB : db);
}

/* Ricette di Robert Bristow-Johnson (Audio EQ Cookbook), shelf con pendenza S = 1.
 * band: 0 = shelf basso, 1 = campana, 2 = shelf alto. */
static void eq_design(int band, double fs, double db, double c[EQ_NCOEF]) {
    if (eq_is_flat(db)) { c[0] = 1; c[1] = c[2] = c[3] = c[4] = 0; return; }
    const double PI = 3.14159265358979323846;
    double A = pow(10.0, db / 40.0);
    double f0 = band == 0 ? EQ_LOW_HZ : (band == 1 ? EQ_MID_HZ : EQ_HIGH_HZ);
    if (f0 > fs * 0.45) f0 = fs * 0.45;
    double w0 = 2.0 * PI * f0 / fs, cs = cos(w0), sn = sin(w0);
    double b0, b1, b2, a0, a1, a2;
    if (band == 1) {
        double alpha = sn / (2.0 * EQ_MID_Q);
        b0 = 1 + alpha * A; b1 = -2 * cs; b2 = 1 - alpha * A;
        a0 = 1 + alpha / A; a1 = -2 * cs; a2 = 1 - alpha / A;
    } else {
        double alpha = sn / 2.0 * sqrt(2.0);                    /* S = 1 */
        double beta = 2.0 * sqrt(A) * alpha;
        if (band == 0) {
            b0 = A * ((A + 1) - (A - 1) * cs + beta);
            b1 = 2 * A * ((A - 1) - (A + 1) * cs);
            b2 = A * ((A + 1) - (A - 1) * cs - beta);
            a0 = (A + 1) + (A - 1) * cs + beta;
            a1 = -2 * ((A - 1) + (A + 1) * cs);
            a2 = (A + 1) + (A - 1) * cs - beta;
        } else {
            b0 = A * ((A + 1) + (A - 1) * cs + beta);
            b1 = -2 * A * ((A - 1) + (A + 1) * cs);
            b2 = A * ((A + 1) + (A - 1) * cs - beta);
            a0 = (A + 1) - (A - 1) * cs + beta;
            a1 = 2 * ((A - 1) - (A + 1) * cs);
            a2 = (A + 1) - (A - 1) * cs - beta;
        }
    }
    c[0] = b0 / a0; c[1] = b1 / a0; c[2] = b2 / a0; c[3] = a1 / a0; c[4] = a2 / a0;
}

static void eq_init(eq_t *e) {
    memset(e, 0, sizeof *e);
    for (int s = 0; s < EQ_SECTIONS; s++) {
        e->cur[s][0] = e->tgt[s][0] = 1.0f;
        e->tgt_flat[s] = e->cur_flat[s] = 1;
        atomic_store_explicit(&e->pend[s][0], 1.0f, memory_order_relaxed);
        atomic_store_explicit(&e->pend_flat[s], 1, memory_order_relaxed);
    }
}

/* Thread di controllo: nuovi guadagni in dB (basso, medio, alto). */
static void eq_set(eq_t *e, double fs, double low, double mid, double high) {
    double db[EQ_SECTIONS] = { eq_clampdb(low), eq_clampdb(mid), eq_clampdb(high) };
    uint32_t s = atomic_load_explicit(&e->seq, memory_order_relaxed);
    atomic_store_explicit(&e->seq, s + 1, memory_order_release);          /* dispari: aggiornamento in corso */
    for (int b = 0; b < EQ_SECTIONS; b++) {
        double c[EQ_NCOEF];
        eq_design(b, fs, db[b], c);
        for (int k = 0; k < EQ_NCOEF; k++) atomic_store_explicit(&e->pend[b][k], (float)c[k], memory_order_relaxed);
        atomic_store_explicit(&e->pend_flat[b], eq_is_flat(db[b]), memory_order_relaxed);
    }
    atomic_store_explicit(&e->seq, s + 2, memory_order_release);
}

static inline void eq_pickup(eq_t *e, uint32_t n) {
    uint32_t s1 = atomic_load_explicit(&e->seq, memory_order_acquire);
    if ((s1 & 1u) || s1 == e->seen) return;
    float t[EQ_SECTIONS][EQ_NCOEF];
    int fl[EQ_SECTIONS];
    for (int b = 0; b < EQ_SECTIONS; b++) {
        for (int k = 0; k < EQ_NCOEF; k++) t[b][k] = atomic_load_explicit(&e->pend[b][k], memory_order_relaxed);
        fl[b] = atomic_load_explicit(&e->pend_flat[b], memory_order_relaxed);
    }
    atomic_thread_fence(memory_order_acquire);
    if (atomic_load_explicit(&e->seq, memory_order_relaxed) != s1) return;   /* aggiornato mentre leggevo: al prossimo periodo */
    e->seen = s1;
    for (int b = 0; b < EQ_SECTIONS; b++) {
        memcpy(e->tgt[b], t[b], sizeof t[b]);
        e->tgt_flat[b] = fl[b];
        for (int k = 0; k < EQ_NCOEF; k++) e->step[b][k] = (e->tgt[b][k] - e->cur[b][k]) / (float)n;
    }
    e->ramping = (int)n;
}

static inline float eq_biquad(const float c[EQ_NCOEF], float *z, float x) {   /* forma trasposta II */
    float y = c[0] * x + z[0];
    z[0] = c[1] * x - c[3] * y + z[1];
    z[1] = c[2] * x - c[4] * y;
    return y;
}

/* Un periodo di n campioni, due canali. In e out possono coincidere. */
static void eq_process(eq_t *e, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    eq_pickup(e, n);
    int active = e->ramping > 0;
    for (int b = 0; b < EQ_SECTIONS && !active; b++) if (!e->cur_flat[b]) active = 1;
    if (outL != inL) memcpy(outL, inL, n * sizeof(float));
    if (outR != inR) memcpy(outR, inR, n * sizeof(float));
    if (!active) return;                                                 /* percorso piatto: solo copia */
    if (e->ramping > 0) {
        /* rampa: coefficienti diversi a ogni campione; le sezioni piatte prima e dopo si saltano */
        uint32_t m = n < (uint32_t)e->ramping ? n : (uint32_t)e->ramping;
        for (uint32_t i = 0; i < n; i++) {
            for (int b = 0; b < EQ_SECTIONS; b++) {
                if (e->cur_flat[b] && e->tgt_flat[b]) continue;
                if (i < m) for (int k = 0; k < EQ_NCOEF; k++) e->cur[b][k] += e->step[b][k];
                outL[i] = eq_biquad(e->cur[b], e->z[0][b], outL[i]);
                outR[i] = eq_biquad(e->cur[b], e->z[1][b], outR[i]);
            }
        }
        e->ramping -= (int)m;
        if (e->ramping <= 0) {                                           /* fine rampa: valori esatti */
            e->ramping = 0;
            for (int b = 0; b < EQ_SECTIONS; b++) {
                memcpy(e->cur[b], e->tgt[b], sizeof e->cur[b]);
                e->cur_flat[b] = e->tgt_flat[b];
                if (e->cur_flat[b]) { memset(e->z[0][b], 0, sizeof e->z[0][b]); memset(e->z[1][b], 0, sizeof e->z[1][b]); }
            }
        }
        return;
    }
    for (int b = 0; b < EQ_SECTIONS; b++) {                              /* regime: una sezione alla volta sul buffer */
        if (e->cur_flat[b]) continue;
        const float *c = e->cur[b];
        float *zl = e->z[0][b], *zr = e->z[1][b];
        for (uint32_t i = 0; i < n; i++) {
            outL[i] = eq_biquad(c, zl, outL[i]);
            outR[i] = eq_biquad(c, zr, outR[i]);
        }
    }
}

/* Thread audio: niente da fare (piatto, nessuna rampa, nessun valore nuovo): si puo' non chiamare eq_process. */
static inline int eq_idle(eq_t *e) {
    return !e->ramping && e->cur_flat[0] && e->cur_flat[1] && e->cur_flat[2]
        && atomic_load_explicit(&e->seq, memory_order_acquire) == e->seen;
}

/* Thread audio: dimentica la coda dei filtri (la sorgente tace). */
static inline void eq_clear_state(eq_t *e) { memset(e->z, 0, sizeof e->z); }

/* Solo con il lato audio fermo: i valori voluti valgono dal primo campione, senza rampa e senza code. */
static inline void eq_snap(eq_t *e) {
    eq_pickup(e, 1);
    if (e->ramping) {
        memcpy(e->cur, e->tgt, sizeof e->cur);
        memcpy(e->cur_flat, e->tgt_flat, sizeof e->cur_flat);
        e->ramping = 0;
    }
    eq_clear_state(e);
}

#endif
