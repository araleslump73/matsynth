/* cab.h - simulatore di cassa (cabinet) per chitarra, senza convoluzione: una catena di biquad che imita la risposta
 * di un altoparlante da chitarra (taglio dei bassi, corpo, picco di presenza 2-3 kHz, crollo oltre 5 kHz a ~24 dB/ott).
 * Costo: al piu' 8 biquad (5 operazioni l'una) per campione, un solo canale se l'ingresso e' mono.
 *
 * Parametri (0..1): model (0 = 1x12 aperto, 1 = 2x12, 2 = 4x12, 3 = 1x10 brillante; si sceglie il piu' vicino),
 * low (shelf a 150 Hz, +-6 dB, 0,5 = neutro), presence (shelf a 3,5 kHz, +-6 dB, 0,5 = neutro), mix (secco/trattato).
 * I coefficienti si ricalcolano nel ciclo audio solo quando un parametro cambia (poche chiamate trigonometriche).
 */
#ifndef MATFX_CAB_H
#define MATFX_CAB_H
#include "fxcommon.h"

#define CAB_MAXST 8
#define CAB_MODELS 4

typedef struct { int kind; double f, Q, db; } cab_stage_t;      /* kind come fxc_bq_design; -1 = non usato */

static const cab_stage_t CAB_MODEL[CAB_MODELS][6] = {
    { {1, 85, .75, 0}, {2, 180, .9, 2.5}, {2, 2400, 1.1, 4.5}, {0, 5200, .6, 0}, {0, 5800, .9, 0}, {-1, 0, 0, 0} },
    { {1, 85, .85, 0}, {2, 150, .9, 3}, {2, 700, 1.0, -2.5}, {2, 2800, 1.2, 5}, {0, 4800, .6, 0}, {0, 5400, 1.0, 0} },
    { {1, 90, .9, 0}, {2, 110, .9, 3.5}, {2, 600, 1.0, -3.5}, {2, 3000, 1.3, 4.5}, {0, 4300, .6, 0}, {0, 4900, .9, 0} },
    { {1, 100, .75, 0}, {2, 1200, 1.0, -1.5}, {2, 3500, 1.4, 6}, {0, 6500, .6, 0}, {0, 7500, .9, 0}, {-1, 0, 0, 0} },
};

typedef struct {
    double fs;
    _Atomic float model, low, presence, mix;
    float k_model, k_low, k_pres;                  /* valori con cui sono calcolati i coefficienti */
    int nst;
    fxc_bq_t q[2][CAB_MAXST];
    float cur_mix;
} cab_t;

static void cab_set(cab_t *c, double model, double low, double presence, double mix) {
    atomic_store_explicit(&c->model, fxc_clamp01(model), memory_order_relaxed);
    atomic_store_explicit(&c->low, fxc_clamp01(low), memory_order_relaxed);
    atomic_store_explicit(&c->presence, fxc_clamp01(presence), memory_order_relaxed);
    atomic_store_explicit(&c->mix, fxc_clamp01(mix), memory_order_relaxed);
}

static int cab_init(cab_t *c, double fs) {
    memset(c, 0, sizeof *c);
    c->fs = fs;
    cab_set(c, 0.0, 0.5, 0.5, 1.0);
    c->k_model = -1.0f;                            /* forza il primo calcolo */
    c->cur_mix = 1.0f;
    return 0;
}

static void cab_design(cab_t *c, float model, float low, float pres) {
    int m = (int)(model * (CAB_MODELS - 1) + 0.5f);
    int n = 0;
    fxc_bq_t tmp[CAB_MAXST];
    for (int i = 0; i < 6 && CAB_MODEL[m][i].kind >= 0; i++, n++)
        fxc_bq_design(&tmp[n], CAB_MODEL[m][i].kind, c->fs, CAB_MODEL[m][i].f, CAB_MODEL[m][i].Q, CAB_MODEL[m][i].db);
    if (fabsf(low - 0.5f) > 0.01f) fxc_bq_design(&tmp[n++], 3, c->fs, 150, 0.7, (low - 0.5f) * 12.0f);
    if (fabsf(pres - 0.5f) > 0.01f) fxc_bq_design(&tmp[n++], 4, c->fs, 3500, 0.7, (pres - 0.5f) * 12.0f);
    for (int ch = 0; ch < 2; ch++)
        for (int i = 0; i < n; i++) memcpy(c->q[ch][i].c, tmp[i].c, sizeof tmp[i].c);     /* gli stati restano: niente scatto */
    c->nst = n;
    c->k_model = model; c->k_low = low; c->k_pres = pres;
}

static void cab_process(cab_t *c, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float mo = atomic_load_explicit(&c->model, memory_order_relaxed);
    float lo = atomic_load_explicit(&c->low, memory_order_relaxed);
    float pr = atomic_load_explicit(&c->presence, memory_order_relaxed);
    float mt = atomic_load_explicit(&c->mix, memory_order_relaxed);
    if (mt < 0.0005f && c->cur_mix < 0.0005f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        return;
    }
    if (mo != c->k_model || lo != c->k_low || pr != c->k_pres) cab_design(c, mo, lo, pr);
    int mono = fxc_is_mono(inL, inR, n), nst = c->nst;
    float m = c->cur_mix, dm = (mt - m) / (float)n;
    for (uint32_t i = 0; i < n; i++) {
        m += dm;
        float x = inL[i], y = x;
        for (int s = 0; s < nst; s++) y = fxc_bq(&c->q[0][s], y);
        float l = x + (y - x) * m, r = l;
        if (!mono) {
            float x2 = inR[i], y2 = x2;
            for (int s = 0; s < nst; s++) y2 = fxc_bq(&c->q[1][s], y2);
            r = x2 + (y2 - x2) * m;
        }
        outL[i] = l; outR[i] = r;
    }
    c->cur_mix = mt;
}

#endif
