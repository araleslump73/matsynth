/* comp.h - compressore a feed-forward con ginocchio morbido (6 dB), pensato per uniformare le pennate della chitarra.
 *
 * Parametri (0..1): thresh (-50..0 dB), ratio (1:1..20:1, curva quadratica: meta' corsa ~ 5:1), attack (1..80 ms, log),
 * release (30..800 ms, log), makeup (0..24 dB), blend (compressione parallela: 0 = solo secco, 1 = solo compresso, il
 * valore storico; secco + compresso e' lo stesso segnale per due guadagni, quindi si mescolano i guadagni: costo zero). Rivelatore di picco su max(|L|,|R|) (canali concatenati), inviluppo con
 * attacco/rilascio, guadagno calcolato in dB ogni FX_BLK campioni (un solo log2f e un exp2f per blocco) e interpolato.
 * Costo: ~4 operazioni per campione. Con ratio 1 e makeup 0 e' una copia. A guadagno unitario a ratio 1.
 */
#ifndef MATFX_COMP_H
#define MATFX_COMP_H
#include "fxcommon.h"

typedef struct {
    double fs;
    _Atomic float thresh, ratio, attack, release, makeup, blend;
    float env;                     /* inviluppo lineare */
    float gain;                    /* guadagno lineare in uso */
    _Atomic float gr_db;           /* riduzione dell'ultimo blocco (<= 0), per il meter */
} comp_t;

static void comp_set(comp_t *c, double thresh, double ratio, double attack, double release, double makeup, double blend) {
    atomic_store_explicit(&c->thresh, fxc_clamp01(thresh), memory_order_relaxed);
    atomic_store_explicit(&c->ratio, fxc_clamp01(ratio), memory_order_relaxed);
    atomic_store_explicit(&c->attack, fxc_clamp01(attack), memory_order_relaxed);
    atomic_store_explicit(&c->release, fxc_clamp01(release), memory_order_relaxed);
    atomic_store_explicit(&c->makeup, fxc_clamp01(makeup), memory_order_relaxed);
    atomic_store_explicit(&c->blend, fxc_clamp01(blend), memory_order_relaxed);
}

static int comp_init(comp_t *c, double fs) {
    memset(c, 0, sizeof *c);
    c->fs = fs;
    c->gain = 1.0f;
    comp_set(c, 0.5, 0.0, 0.2, 0.4, 0.0, 1.0);
    return 0;
}

static void comp_process(comp_t *c, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float thr = -50.0f + 50.0f * atomic_load_explicit(&c->thresh, memory_order_relaxed);
    float rv = atomic_load_explicit(&c->ratio, memory_order_relaxed);
    float ratio = 1.0f + 19.0f * rv * rv;
    float mk = 24.0f * atomic_load_explicit(&c->makeup, memory_order_relaxed);
    float bl = atomic_load_explicit(&c->blend, memory_order_relaxed);
    if ((ratio < 1.02f && mk < 0.05f) || bl < 0.0005f) {        /* neutro: copia */
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        c->env = 0; c->gain = 1.0f; atomic_store_explicit(&c->gr_db, 0.0f, memory_order_relaxed);
        return;
    }
    float at = fxc_log(atomic_load_explicit(&c->attack, memory_order_relaxed), 0.001f, 0.08f);
    float re = fxc_log(atomic_load_explicit(&c->release, memory_order_relaxed), 0.03f, 0.8f);
    float ka = 1.0f - expf(-1.0f / (at * (float)c->fs)), kr = 1.0f - expf(-1.0f / (re * (float)c->fs));
    float slope = 1.0f - 1.0f / ratio, mono = fxc_is_mono(inL, inR, n);
    float env = c->env, g0 = c->gain, worst = 0.0f;
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t m = n - b < FX_BLK ? n - b : FX_BLK;
        for (uint32_t i = 0; i < m; i++) {                      /* inviluppo di picco */
            float a = fabsf(inL[b + i]);
            if (!mono) { float r = fabsf(inR[b + i]); if (r > a) a = r; }
            env += (a > env ? ka : kr) * (a - env);
        }
        float lvl = 20.0f * log10f(env + 1e-9f), over = lvl - thr, red;
        if (over < -3.0f) red = 0.0f;
        else if (over > 3.0f) red = over * slope;
        else red = slope * (over + 3.0f) * (over + 3.0f) / 12.0f;       /* ginocchio di 6 dB */
        if (red > worst) worst = red;
        float g1 = exp2f((mk - red) * 0.1660964f);                     /* dB -> lineare: 10^(x/20) = 2^(x*log2(10)/20) */
        g1 = 1.0f - bl + bl * g1;                                         /* parallelo */
        float step = (g1 - g0) / (float)m, g = g0;
        for (uint32_t i = 0; i < m; i++) { g += step; outL[b + i] = inL[b + i] * g; outR[b + i] = inR[b + i] * g; }
        g0 = g1;
    }
    c->env = env;
    c->gain = g0;
    atomic_store_explicit(&c->gr_db, -worst, memory_order_relaxed);
}

#endif
