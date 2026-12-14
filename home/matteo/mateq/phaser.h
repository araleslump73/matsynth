/* phaser.h - phaser a 4 o 6 stadi passa-tutto del primo ordine, con un LFO sinusoidale che sposta la frequenza
 * da 250 Hz a 3 kHz (scala log) e una retroazione per accentuare le tacche.
 *
 * Parametri (0..1): rate (0,05..5 Hz, log), depth (ampiezza dello spostamento), feedback (0..0,85), stages (<0,5 = 4,
 * altrimenti 6), mix (a mix 1: meta' secco e meta' trattato, le tacche piu' profonde; il livello e' compensato di +2 dB). La frequenza (e la tangente del
 * coefficiente) si calcola ogni FX_BLK campioni; dentro il blocco il coefficiente e' costante. Ingresso mono = una
 * catena sola, uscita uguale su L e R; ingresso stereo = due catene con LFO sfasati di un quarto di giro.
 */
#ifndef MATFX_PHASER_H
#define MATFX_PHASER_H
#include "fxcommon.h"

#define PH_MAXST 6

typedef struct {
    double fs;
    _Atomic float rate, depth, feedback, stages, mix;
    float phase;
    float z[2][PH_MAXST];
    float fb[2];
    float cur_mix;
} phaser_t;

static void phaser_set(phaser_t *p, double rate, double depth, double fb, double stages, double mix) {
    atomic_store_explicit(&p->rate, fxc_clamp01(rate), memory_order_relaxed);
    atomic_store_explicit(&p->depth, fxc_clamp01(depth), memory_order_relaxed);
    atomic_store_explicit(&p->feedback, fxc_clamp01(fb), memory_order_relaxed);
    atomic_store_explicit(&p->stages, fxc_clamp01(stages), memory_order_relaxed);
    atomic_store_explicit(&p->mix, fxc_clamp01(mix), memory_order_relaxed);
}

static int phaser_init(phaser_t *p, double fs) {
    memset(p, 0, sizeof *p);
    p->fs = fs;
    phaser_set(p, 0.3, 0.7, 0.4, 0.0, 0.0);
    return 0;
}

static inline float ph_coef(float f, float fs) {
    float t = tanf(3.14159265f * f / fs);
    return (t - 1.0f) / (t + 1.0f);
}

static void phaser_process(phaser_t *p, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&p->mix, memory_order_relaxed);
    if (target < 0.0005f && p->cur_mix < 0.0005f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        memset(p->z, 0, sizeof p->z); p->fb[0] = p->fb[1] = 0;
        return;
    }
    float rate = fxc_log(atomic_load_explicit(&p->rate, memory_order_relaxed), 0.05f, 5.0f);
    float depth = atomic_load_explicit(&p->depth, memory_order_relaxed);
    float fbk = 0.85f * atomic_load_explicit(&p->feedback, memory_order_relaxed);
    int ns = atomic_load_explicit(&p->stages, memory_order_relaxed) < 0.5f ? 4 : 6;
    int mono = fxc_is_mono(inL, inR, n), nch = mono ? 1 : 2;
    float inc = rate * (float)FX_BLK / (float)p->fs, fs = (float)p->fs;
    float m = p->cur_mix, dm = (target - m) / (float)n;
    float ph = p->phase;
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t cnt = n - b < FX_BLK ? n - b : FX_BLK;
        float a[2];
        for (int ch = 0; ch < nch; ch++) {
            float s = 0.5f + 0.5f * depth * fxc_sin01(fxc_phase(ph + 0.25f * (float)ch));
            a[ch] = ph_coef(fxc_log(s, 250.0f, 3000.0f), fs);
        }
        for (uint32_t i = 0; i < cnt; i++) {
            uint32_t k = b + i;
            m += dm;
            float o[2];
            for (int ch = 0; ch < nch; ch++) {
                float x = (ch ? inR : inL)[k];
                float y = x + fbk * p->fb[ch];
                float *z = p->z[ch];
                for (int s = 0; s < ns; s++) {
                    float v = a[ch] * y + z[s];
                    z[s] = y - a[ch] * v;
                    y = v;
                }
                p->fb[ch] = y;
                o[ch] = (x * (1.0f - 0.5f * m) + y * (0.5f * m)) * (1.0f + 0.25f * m);
            }
            outL[k] = o[0];
            outR[k] = mono ? o[0] : o[1];
        }
        ph = fxc_phase(ph + inc);
    }
    p->phase = ph;
    p->cur_mix = target;
}

#endif
