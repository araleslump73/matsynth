/* trem.h - tremolo: modulazione del volume con un LFO, forma da sinusoide (0) a quasi quadra (1) e sfasamento
 * fra i canali (autopan) per allargare una sorgente mono.
 *
 * Parametri (0..1): rate (0,5..12 Hz, log), depth, shape, stereo (0 = canali in fase, 1 = in opposizione). Il guadagno
 * si calcola ogni FX_BLK campioni e si interpola dentro il blocco; il livello medio e' compensato (+35% della profondita').
 * A depth 0 e' una copia. Costo: due moltiplicazioni per campione.
 */
#ifndef MATFX_TREM_H
#define MATFX_TREM_H
#include "fxcommon.h"

typedef struct {
    double fs;
    _Atomic float rate, depth, shape, stereo;
    float phase, gl, gr;
    float cur_depth;
} trem_t;

static void trem_set(trem_t *t, double rate, double depth, double shape, double stereo) {
    atomic_store_explicit(&t->rate, fxc_clamp01(rate), memory_order_relaxed);
    atomic_store_explicit(&t->depth, fxc_clamp01(depth), memory_order_relaxed);
    atomic_store_explicit(&t->shape, fxc_clamp01(shape), memory_order_relaxed);
    atomic_store_explicit(&t->stereo, fxc_clamp01(stereo), memory_order_relaxed);
}

static int trem_init(trem_t *t, double fs) {
    memset(t, 0, sizeof *t);
    t->fs = fs;
    trem_set(t, 0.4, 0.0, 0.0, 0.0);
    t->gl = t->gr = 1.0f;
    return 0;
}

static void trem_process(trem_t *t, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&t->depth, memory_order_relaxed);
    if (target < 0.001f && t->cur_depth < 0.001f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        t->gl = t->gr = 1.0f;
        return;
    }
    float rate = fxc_log(atomic_load_explicit(&t->rate, memory_order_relaxed), 0.5f, 12.0f);
    float shape = atomic_load_explicit(&t->shape, memory_order_relaxed);
    float off = 0.5f * atomic_load_explicit(&t->stereo, memory_order_relaxed);
    float k = 0.1f + 8.0f * shape, inv_t = 1.0f / fxc_tanh(k);
    float inc = rate * (float)FX_BLK / (float)t->fs;
    float d = t->cur_depth, dd = (target - d) / (float)(n / FX_BLK + 1);
    float ph = t->phase, gl0 = t->gl, gr0 = t->gr;
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t cnt = n - b < FX_BLK ? n - b : FX_BLK;
        ph = fxc_phase(ph + inc);
        d += dd;
        float ll = fxc_tanh(k * fxc_sin01(ph)) * inv_t, lr = fxc_tanh(k * fxc_sin01(fxc_phase(ph + off))) * inv_t;
        float comp = 1.0f + 0.35f * d;
        float gl1 = (1.0f - d * (0.5f + 0.5f * ll)) * comp, gr1 = (1.0f - d * (0.5f + 0.5f * lr)) * comp;
        float sl = (gl1 - gl0) / (float)cnt, sr = (gr1 - gr0) / (float)cnt, gl = gl0, gr = gr0;
        for (uint32_t i = 0; i < cnt; i++) {
            gl += sl; gr += sr;
            outL[b + i] = inL[b + i] * gl;
            outR[b + i] = inR[b + i] * gr;
        }
        gl0 = gl1; gr0 = gr1;
    }
    t->phase = ph; t->gl = gl0; t->gr = gr0; t->cur_depth = target;
}

#endif
