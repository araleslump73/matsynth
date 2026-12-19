/* transient.h - transient shaper (attacco e sustain), pensato per i colpi di batteria di Matdrum.
 *
 * Parametri (0..1, 0,5 = neutro): attack (-1..+1 -> fino a -/+ TR_MAX_DB sull'attacco), sustain (idem sulla coda).
 * Quattro inviluppi a un polo sul picco di max(|L|,|R|):
 *   attacco: veloce (0,5 ms) contro lento (20 ms), stesso rilascio (120 ms): il veloce sta sopra solo all'attacco;
 *   coda:    rilascio lento (400 ms) contro veloce (40 ms), stesso attacco (1 ms): il lento sta sopra solo nella coda.
 * Le differenze, divise per l'inviluppo piu' alto (0..1, indipendenti dal livello), danno il guadagno in dB, calcolato
 * ogni FX_BLK campioni (un exp2f) e interpolato: niente click. Nessuna soglia: lavora uguale a ogni dinamica.
 * Costo: ~8 operazioni per campione. Tutti e due a 0,5 = copia senza calcoli.
 */
#ifndef MATFX_TRANSIENT_H
#define MATFX_TRANSIENT_H
#include "fxcommon.h"

#define TR_MAX_DB 15.0f

typedef struct {
    double fs;
    _Atomic float attack, sustain;
    float af, as, rf, rs;           /* inviluppi: attacco veloce/lento, coda veloce/lenta */
    float gain;                     /* guadagno lineare in uso */
} transient_t;

static void transient_set(transient_t *t, double attack, double sustain) {
    atomic_store_explicit(&t->attack, fxc_clamp01(attack), memory_order_relaxed);
    atomic_store_explicit(&t->sustain, fxc_clamp01(sustain), memory_order_relaxed);
}

static int transient_init(transient_t *t, double fs) {
    memset(t, 0, sizeof *t);
    t->fs = fs;
    t->gain = 1.0f;
    transient_set(t, 0.5, 0.5);
    return 0;
}

static inline int transient_idle(transient_t *t) {
    float a = atomic_load_explicit(&t->attack, memory_order_relaxed), s = atomic_load_explicit(&t->sustain, memory_order_relaxed);
    return fabsf(a - 0.5f) < 0.002f && fabsf(s - 0.5f) < 0.002f && t->gain == 1.0f;
}

static void transient_process(transient_t *t, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float a = (atomic_load_explicit(&t->attack, memory_order_relaxed) - 0.5f) * 2.0f;
    float s = (atomic_load_explicit(&t->sustain, memory_order_relaxed) - 0.5f) * 2.0f;
    if (fabsf(a) < 0.004f && fabsf(s) < 0.004f && t->gain == 1.0f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        t->af = t->as = t->rf = t->rs = 0.0f;
        return;
    }
    const float fs = (float)t->fs;
    const float k_fast = 1.0f - expf(-1.0f / (0.0005f * fs)), k_slow = 1.0f - expf(-1.0f / (0.020f * fs));
    const float k_rel = 1.0f - expf(-1.0f / (0.120f * fs));
    const float k_att = 1.0f - expf(-1.0f / (0.001f * fs));
    const float k_rf = 1.0f - expf(-1.0f / (0.040f * fs)), k_rs = 1.0f - expf(-1.0f / (0.400f * fs));
    const float ka_db = a * TR_MAX_DB, ks_db = s * TR_MAX_DB;
    const int mono = fxc_is_mono(inL, inR, n);
    float af = t->af, as = t->as, rf = t->rf, rs = t->rs, g0 = t->gain;
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t m = n - b < FX_BLK ? n - b : FX_BLK;
        for (uint32_t i = 0; i < m; i++) {
            float x = fabsf(inL[b + i]);
            if (!mono) { float r = fabsf(inR[b + i]); if (r > x) x = r; }
            af += (x > af ? k_fast : k_rel) * (x - af);
            as += (x > as ? k_slow : k_rel) * (x - as);
            rf += (x > rf ? k_att : k_rf) * (x - rf);
            rs += (x > rs ? k_att : k_rs) * (x - rs);
        }
        float da = af > 1e-6f ? (af - as) / af : 0.0f;          /* 0..1: quanto siamo nell'attacco */
        float ds = rs > 1e-6f ? (rs - rf) / rs : 0.0f;          /* 0..1: quanto siamo nella coda */
        if (da < 0.0f) da = 0.0f;
        if (ds < 0.0f) ds = 0.0f;
        float g1 = exp2f((ka_db * da + ks_db * ds) * 0.1660964f);
        float step = (g1 - g0) / (float)m, g = g0;
        for (uint32_t i = 0; i < m; i++) { g += step; outL[b + i] = inL[b + i] * g; outR[b + i] = inR[b + i] * g; }
        g0 = g1;
    }
    if (af < 1e-9f) af = 0.0f;
    if (as < 1e-9f) as = 0.0f;
    if (rf < 1e-9f) rf = 0.0f;
    if (rs < 1e-9f) rs = 0.0f;
    t->af = af; t->as = as; t->rf = rf; t->rs = rs;
    t->gain = (fabsf(a) < 0.004f && fabsf(s) < 0.004f && fabsf(g0 - 1.0f) < 1e-4f) ? 1.0f : g0;
}

#endif
