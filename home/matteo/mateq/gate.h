/* gate.h - noise gate (da mettere prima di drive/amp): tace il fruscio e il ronzio fra le note.
 *
 * Parametri (0..1): thresh (-80..-20 dBFS, lineare in dB), attack (0,1..20 ms, log), hold (0..300 ms), release (5..800 ms,
 * log: tempo per scendere di 80 dB), range (attenuazione a gate chiuso: 0 = 0 dB cioe' nessun effetto, 1 = -80 dB).
 * Rilevatore: picco di max(|L|,|R|) per blocco di FX_BLK campioni, con decadimento di 30 ms; isteresi di 6 dB (apre alla
 * soglia, chiude a soglia - 6 dB) piu' il tempo di hold, cosi' una nota che svanisce non fa avanti e indietro. Il guadagno
 * sale in modo esponenziale (attack) e scende a dB costanti al secondo (release), interpolato dentro il blocco: niente
 * click. Con range = 0 e guadagno a 1 e' una copia senza calcoli. gr_db = guadagno dell'ultimo blocco in dB (<= 0).
 */
#ifndef MATFX_GATE_H
#define MATFX_GATE_H
#include "fxcommon.h"

typedef struct {
    double fs;
    _Atomic float thresh, attack, hold, release, range;
    _Atomic float gr_db;           /* guadagno dell'ultimo blocco (<= 0), per il meter */
    float env, gain, hold_left;
    int open;
} gate_t;

static void gate_set(gate_t *g, double thresh, double attack, double hold, double release, double range) {
    atomic_store_explicit(&g->thresh, fxc_clamp01(thresh), memory_order_relaxed);
    atomic_store_explicit(&g->attack, fxc_clamp01(attack), memory_order_relaxed);
    atomic_store_explicit(&g->hold, fxc_clamp01(hold), memory_order_relaxed);
    atomic_store_explicit(&g->release, fxc_clamp01(release), memory_order_relaxed);
    atomic_store_explicit(&g->range, fxc_clamp01(range), memory_order_relaxed);
}

static int gate_init(gate_t *g, double fs) {
    memset(g, 0, sizeof *g);
    g->fs = fs;
    gate_set(g, 0.4, 0.3, 0.3, 0.3, 0.0);
    g->gain = 1.0f;
    return 0;
}

static void gate_process(gate_t *t, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float range = atomic_load_explicit(&t->range, memory_order_relaxed);
    if (range < 0.0005f && t->gain >= 1.0f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        t->env = 0; t->open = 0; t->hold_left = 0;
        atomic_store_explicit(&t->gr_db, 0.0f, memory_order_relaxed);
        return;
    }
    float fs = (float)t->fs;
    float thr_o = powf(10.0f, (-80.0f + 60.0f * atomic_load_explicit(&t->thresh, memory_order_relaxed)) * 0.05f);
    float thr_c = 0.5f * thr_o;
    float hold_s = 0.3f * atomic_load_explicit(&t->hold, memory_order_relaxed) * fs;
    float att = fxc_log(atomic_load_explicit(&t->attack, memory_order_relaxed), 0.1f, 20.0f) * 0.001f;
    float rel = fxc_log(atomic_load_explicit(&t->release, memory_order_relaxed), 5.0f, 800.0f) * 0.001f;
    float ka = fxc_slew_k(att, t->fs, FX_BLK);
    float rb = powf(1e-4f, (float)FX_BLK / (rel * fs));         /* -80 dB in `rel` secondi */
    float rd = expf(-(float)FX_BLK / (0.03f * fs));
    float floor_g = range < 0.0005f ? 1.0f : powf(10.0f, -4.0f * range);
    float env = t->env, g0 = t->gain, hl = t->hold_left;
    int open = t->open;
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t cnt = n - b < FX_BLK ? n - b : FX_BLK;
        float pk = 0.0f;
        for (uint32_t i = 0; i < cnt; i++) {
            float a = fabsf(inL[b + i]), c = fabsf(inR[b + i]);
            a = a > c ? a : c;
            pk = a > pk ? a : pk;
        }
        env *= rd;
        if (pk > env) env = pk;
        if (env < 1e-9f) env = 0.0f;
        if (!open) {
            if (env >= thr_o) { open = 1; hl = hold_s; }
        } else if (env >= thr_c) {
            hl = hold_s;
        } else {
            hl -= (float)cnt;
            if (hl <= 0.0f) open = 0;
        }
        float tgt = open ? 1.0f : floor_g, g1;
        if (tgt > g0) g1 = g0 + (tgt - g0) * ka;
        else { g1 = g0 * rb; if (g1 < tgt) g1 = tgt; }
        if (g1 > 0.99999f) g1 = 1.0f;
        float s = (g1 - g0) / (float)cnt, g = g0;
        for (uint32_t i = 0; i < cnt; i++) {
            float l = inL[b + i], r = inR[b + i];
            g += s;
            outL[b + i] = l * g;
            outR[b + i] = r * g;
        }
        g0 = g1;
    }
    t->env = env; t->gain = g0; t->hold_left = hl; t->open = open;
    atomic_store_explicit(&t->gr_db, 8.685889638f * logf(g0 > 1e-6f ? g0 : 1e-6f) , memory_order_relaxed);
}

#endif
