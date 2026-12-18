/* flanger.h - flanger: linea di ritardo cortissima (0,3..25 ms) modulata da un LFO, sommata al secco (tacche a pettine
 * che si muovono) con retroazione bipolare.
 *
 * Parametri (0..1): rate (0,05..5 Hz, log), depth (0..1: il ritardo scorre da manual a manual*(1+4*depth)), feedback
 * (0 = -0,9, 0,5 = 0, 1 = +0,9), manual (ritardo base 0,3..5 ms, log), mix (0 = copia esatta; a 1 meta' secco e meta' ritardato).
 * LFO triangolare arrotondato (smoothstep); il canale destro e' sfasato di 90 gradi. Il ritardo si calcola ogni FX_BLK
 * campioni e si interpola dentro il blocco; manual, depth e feedback sono lisciati (30 ms) cosi' un salto non fa click ne'
 * un glissando. Lettura frazionaria lineare. Con |feedback| > 0,7 la retroazione passa da un tanh: sempre stabile.
 * Ingresso mono = una linea sola, uscita uguale su L e R. Alloca in init (flanger_free).
 */
#ifndef MATFX_FLANGER_H
#define MATFX_FLANGER_H
#include "fxcommon.h"

typedef struct {
    double fs;
    _Atomic float rate, depth, feedback, manual, mix;
    float *buf[2];
    uint32_t mask, w;
    float phase, cur_mix;
    float man_s, dep_s, fb_s, d[2];
    int primed, clean;
} flanger_t;

static void flanger_set(flanger_t *f, double rate, double depth, double fb, double manual, double mix) {
    atomic_store_explicit(&f->rate, fxc_clamp01(rate), memory_order_relaxed);
    atomic_store_explicit(&f->depth, fxc_clamp01(depth), memory_order_relaxed);
    atomic_store_explicit(&f->feedback, fxc_clamp01(fb), memory_order_relaxed);
    atomic_store_explicit(&f->manual, fxc_clamp01(manual), memory_order_relaxed);
    atomic_store_explicit(&f->mix, fxc_clamp01(mix), memory_order_relaxed);
}

static int flanger_init(flanger_t *f, double fs) {
    memset(f, 0, sizeof *f);
    f->fs = fs;
    uint32_t sz = 256;
    while ((double)sz < 0.03 * fs + 8.0) sz <<= 1;       /* 30 ms bastano: il massimo e' 25 ms */
    float *m = calloc(2 * (size_t)sz, sizeof(float));
    if (!m) return -1;
    f->buf[0] = m; f->buf[1] = m + sz; f->mask = sz - 1; f->clean = 1;
    flanger_set(f, 0.25, 0.7, 0.6, 0.4, 0.0);
    return 0;
}

static void flanger_free(flanger_t *f) { free(f->buf[0]); f->buf[0] = f->buf[1] = NULL; }

static void flanger_process(flanger_t *f, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&f->mix, memory_order_relaxed);
    if (target < 0.0005f && f->cur_mix < 0.0005f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        if (!f->clean) { memset(f->buf[0], 0, 2 * (size_t)(f->mask + 1) * sizeof(float)); f->clean = 1; }
        f->primed = 0; f->cur_mix = 0;
        return;
    }
    f->clean = 0;
    float fs = (float)f->fs;
    float rate = fxc_log(atomic_load_explicit(&f->rate, memory_order_relaxed), 0.05f, 5.0f);
    float dep_t = atomic_load_explicit(&f->depth, memory_order_relaxed);
    float fb_t = (atomic_load_explicit(&f->feedback, memory_order_relaxed) - 0.5f) * 1.8f;
    float man_t = fxc_log(atomic_load_explicit(&f->manual, memory_order_relaxed), 0.3f, 5.0f) * 0.001f * fs;
    if (!f->primed) { f->man_s = man_t; f->dep_s = dep_t; f->fb_s = fb_t; f->primed = 2; }
    float ks = fxc_slew_k(0.03f, f->fs, FX_BLK);
    float maxd = (float)f->mask - 3.0f;
    int mono = fxc_is_mono(inL, inR, n), nch = mono ? 1 : 2;
    float inc = rate * (float)FX_BLK / fs;
    float m = f->cur_mix, dm = (target - m) / (float)n;
    float ph = f->phase;
    uint32_t w = f->w, mask = f->mask, size = mask + 1;
    const float *in[2] = { inL, inR };
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t cnt = n - b < FX_BLK ? n - b : FX_BLK;
        f->man_s += (man_t - f->man_s) * ks;
        f->dep_s += (dep_t - f->dep_s) * ks;
        f->fb_s += (fb_t - f->fb_s) * ks;
        float fbk = f->fb_s;
        int limit = fabsf(fbk) > 0.7f;
        float dd[2], dc[2];
        for (int ch = 0; ch < nch; ch++) {
            float t = 1.0f - fabsf(2.0f * fxc_phase(ph + 0.25f * (float)ch) - 1.0f);
            float s = t * t * (3.0f - 2.0f * t);
            float d1 = fxc_clampf(f->man_s * (1.0f + 4.0f * f->dep_s * s), 2.0f, maxd);
            if (f->primed == 2) f->d[ch] = d1;
            dc[ch] = f->d[ch];
            dd[ch] = (d1 - dc[ch]) / (float)cnt;
            f->d[ch] = d1;
        }
        f->primed = 1;
        for (uint32_t i = 0; i < cnt; i++) {
            uint32_t k = b + i;
            m += dm;
            float o[2];
            for (int ch = 0; ch < nch; ch++) {
                float x = in[ch][k];
                dc[ch] += dd[ch];
                float pos = (float)(w + size) - dc[ch];
                uint32_t ip = (uint32_t)pos;
                float fr = pos - (float)ip;
                const float *bf = f->buf[ch];
                float a0 = bf[ip & mask], a1 = bf[(ip + 1) & mask];
                float y = a0 + (a1 - a0) * fr;
                float v = x + fbk * y;
                if (limit) v = fxc_tanh(v);
                f->buf[ch][w] = fabsf(v) < 1e-18f ? 0.0f : v;
                o[ch] = x * (1.0f - 0.5f * m) + y * (0.5f * m);
            }
            w = (w + 1) & mask;
            outL[k] = o[0];
            outR[k] = mono ? o[0] : o[1];
        }
        ph = fxc_phase(ph + inc);
    }
    f->w = w; f->phase = ph; f->cur_mix = target;
}

#endif
