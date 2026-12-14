/* chorus.h - chorus stereo: una linea di ritardo di ~60 ms con una o due voci modulate da un LFO, sfasate fra
 * canale sinistro e destro (allargano anche una chitarra mono).
 *
 * Parametri (0..1): rate (0,1..5 Hz, log), depth (modulazione fino a +-3,5 ms), mix, voices (<0,5 = 1 voce, altrimenti 2).
 * Ritardo base 9 ms (13 ms per la seconda voce). Il ritardo si calcola ogni FX_BLK campioni e si interpola dentro il
 * blocco; lettura con interpolazione lineare. Mix 0 = copia e linea azzerata. wet_only (send): esce solo il trattato.
 * Costo: 2-4 letture interpolate per campione.
 */
#ifndef MATFX_CHORUS_H
#define MATFX_CHORUS_H
#include "fxcommon.h"

typedef struct {
    double fs;
    float *buf;
    uint32_t mask, widx;
    float phase;
    _Atomic float rate, depth, mix, voices;
    _Atomic int wet_only;
    float cur_mix;
    int idle;
} chorus_t;

static void chorus_set(chorus_t *c, double rate, double depth, double mix, double voices) {
    atomic_store_explicit(&c->rate, fxc_clamp01(rate), memory_order_relaxed);
    atomic_store_explicit(&c->depth, fxc_clamp01(depth), memory_order_relaxed);
    atomic_store_explicit(&c->mix, fxc_clamp01(mix), memory_order_relaxed);
    atomic_store_explicit(&c->voices, fxc_clamp01(voices), memory_order_relaxed);
}
static void chorus_set_wet_only(chorus_t *c, int on) { atomic_store_explicit(&c->wet_only, on ? 1 : 0, memory_order_relaxed); }

static int chorus_init(chorus_t *c, double fs) {
    memset(c, 0, sizeof *c);
    c->fs = fs;
    uint32_t len = 1;
    while (len < (uint32_t)(0.06 * fs) + 8) len <<= 1;
    c->buf = calloc(len, sizeof(float));
    if (!c->buf) return -1;
    c->mask = len - 1;
    chorus_set(c, 0.25, 0.5, 0.0, 0.0);
    c->idle = 1;
    return 0;
}

static void chorus_free(chorus_t *c) { free(c->buf); c->buf = NULL; }

static inline float chorus_tap(const chorus_t *c, uint32_t widx, float d) {      /* d = ritardo in campioni (>= 1) */
    float pos = (float)widx - d;
    float fl = floorf(pos);
    float fr = pos - fl;
    uint32_t i0 = (uint32_t)(int32_t)fl & c->mask, i1 = (i0 + 1) & c->mask;
    return c->buf[i0] + (c->buf[i1] - c->buf[i0]) * fr;
}

static void chorus_process(chorus_t *c, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&c->mix, memory_order_relaxed);
    int wet_only = atomic_load_explicit(&c->wet_only, memory_order_relaxed);
    if (target < 0.0005f && c->cur_mix < 0.0005f) {
        if (!c->idle) { memset(c->buf, 0, (size_t)(c->mask + 1) * sizeof(float)); c->idle = 1; c->cur_mix = 0; }
        if (wet_only) { memset(outL, 0, n * sizeof(float)); memset(outR, 0, n * sizeof(float)); return; }
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        return;
    }
    c->idle = 0;
    float rate = fxc_log(atomic_load_explicit(&c->rate, memory_order_relaxed), 0.1f, 5.0f);
    float depth = 3.5e-3f * atomic_load_explicit(&c->depth, memory_order_relaxed) * (float)c->fs;
    int two = atomic_load_explicit(&c->voices, memory_order_relaxed) >= 0.5f;
    float base1 = 9e-3f * (float)c->fs, base2 = 13e-3f * (float)c->fs;
    float inc = rate * (float)FX_BLK / (float)c->fs;
    float m = c->cur_mix, dm = (target - m) / (float)n;
    float wet_gain = two ? 0.6f : 0.8f;
    uint32_t w = c->widx;
    float ph = c->phase;
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t cnt = n - b < FX_BLK ? n - b : FX_BLK;
        /* ritardi all'inizio e alla fine del blocco: sinistra fase 0, destra fase 0,25; seconda voce +0,5 */
        float p1 = ph, p2 = fxc_phase(ph + inc);
        float dl0 = base1 + depth * fxc_sin01(p1), dl1 = base1 + depth * fxc_sin01(p2);
        float dr0 = base1 + depth * fxc_sin01(fxc_phase(p1 + 0.25f)), dr1 = base1 + depth * fxc_sin01(fxc_phase(p2 + 0.25f));
        float el0 = base2 + depth * fxc_sin01(fxc_phase(p1 + 0.5f)), el1 = base2 + depth * fxc_sin01(fxc_phase(p2 + 0.5f));
        float er0 = base2 + depth * fxc_sin01(fxc_phase(p1 + 0.75f)), er1 = base2 + depth * fxc_sin01(fxc_phase(p2 + 0.75f));
        float inv = 1.0f / (float)cnt;
        for (uint32_t i = 0; i < cnt; i++) {
            float t = (float)i * inv;
            uint32_t k = b + i;
            c->buf[w & c->mask] = 0.5f * (inL[k] + inR[k]);
            w++;
            float wl = chorus_tap(c, w, fxc_lerp(dl0, dl1, t));
            float wr = chorus_tap(c, w, fxc_lerp(dr0, dr1, t));
            if (two) {
                wl = 0.5f * (wl + chorus_tap(c, w, fxc_lerp(el0, el1, t)));
                wr = 0.5f * (wr + chorus_tap(c, w, fxc_lerp(er0, er1, t)));
            }
            m += dm;
            if (wet_only) { outL[k] = wl * m * 1.2f; outR[k] = wr * m * 1.2f; }
            else {
                float dry = 1.0f - 0.3f * m, wg = wet_gain * m * (two ? 1.25f : 1.0f);
                outL[k] = inL[k] * dry + wl * wg;
                outR[k] = inR[k] * dry + wr * wg;
            }
        }
        ph = p2;
    }
    c->widx = w;
    c->phase = ph;
    c->cur_mix = target;
}
#endif
