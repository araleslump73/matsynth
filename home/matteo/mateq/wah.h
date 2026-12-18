/* wah.h - wah a tre modi, filtro a variabili di stato TPT (Zavalishin) passa-banda: stabile anche se la frequenza si
 * muove ad ogni blocco.
 *
 * Parametri (0..1): mode (il piu' vicino fra 0 = pedale/manuale, 0,5 = auto-wah a LFO, 1 = auto-wah a inviluppo), freq
 * (manuale: posizione del pedale 350..2200 Hz log; LFO: velocita' 0,2..6 Hz log; inviluppo: frequenza di base 200..1200 Hz log),
 * q (risonanza 1..10, log), sens (inviluppo: sensibilita', fino a +3 ottave; LFO: profondita'), mix (0 = copia esatta).
 * Uscita = passa-banda a picco unitario + un po' di passa-basso (0,4/Q): vicino a guadagno 1 alla frequenza di taglio.
 * Inviluppo: segue il picco di ogni blocco, attacco 5 ms, rilascio 120 ms. La frequenza (e Q) si lisciano in 4 ms e
 * i coefficienti (una tanf) si ricalcolano ogni FX_BLK campioni. Ingresso mono = un filtro solo, uscita uguale su L e R.
 */
#ifndef MATFX_WAH_H
#define MATFX_WAH_H
#include "fxcommon.h"

typedef struct {
    double fs;
    _Atomic float mode, freq, q, sens, mix;
    float ic1[2], ic2[2];
    float env, phase, cur_mix;
    float fcs, ks_q;
    int primed;
} wah_t;

static void wah_set(wah_t *w, double mode, double freq, double q, double sens, double mix) {
    atomic_store_explicit(&w->mode, fxc_clamp01(mode), memory_order_relaxed);
    atomic_store_explicit(&w->freq, fxc_clamp01(freq), memory_order_relaxed);
    atomic_store_explicit(&w->q, fxc_clamp01(q), memory_order_relaxed);
    atomic_store_explicit(&w->sens, fxc_clamp01(sens), memory_order_relaxed);
    atomic_store_explicit(&w->mix, fxc_clamp01(mix), memory_order_relaxed);
}

static int wah_init(wah_t *w, double fs) {
    memset(w, 0, sizeof *w);
    w->fs = fs;
    wah_set(w, 0.0, 0.5, 0.45, 0.5, 0.0);
    return 0;
}

static inline float wah_fl(float v) { return fabsf(v) < 1e-18f ? 0.0f : v; }

static void wah_process(wah_t *w, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&w->mix, memory_order_relaxed);
    if (target < 0.0005f && w->cur_mix < 0.0005f) {
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        memset(w->ic1, 0, sizeof w->ic1); memset(w->ic2, 0, sizeof w->ic2);
        w->env = 0; w->primed = 0; w->cur_mix = 0;
        return;
    }
    float fs = (float)w->fs;
    int mode = (int)(atomic_load_explicit(&w->mode, memory_order_relaxed) * 2.0f + 0.5f);
    float freq = atomic_load_explicit(&w->freq, memory_order_relaxed);
    float sens = atomic_load_explicit(&w->sens, memory_order_relaxed);
    float k_t = 1.0f / fxc_log(atomic_load_explicit(&w->q, memory_order_relaxed), 1.0f, 10.0f);
    float inc = fxc_log(freq, 0.2f, 6.0f) * (float)FX_BLK / fs;
    float ks = fxc_slew_k(0.004f, w->fs, FX_BLK);
    float ke_a = fxc_slew_k(0.005f, w->fs, FX_BLK), ke_r = fxc_slew_k(0.12f, w->fs, FX_BLK);
    float fmax_ = fminf(8000.0f, 0.4f * fs);
    int mono = fxc_is_mono(inL, inR, n), nch = mono ? 1 : 2;
    float m = w->cur_mix, dm = (target - m) / (float)n;
    float env = w->env, ph = w->phase, fcs = w->fcs, kq = w->ks_q;
    const float *in[2] = { inL, inR };
    for (uint32_t b = 0; b < n; b += FX_BLK) {
        uint32_t cnt = n - b < FX_BLK ? n - b : FX_BLK;
        float fc;
        if (mode == 0) {
            fc = fxc_log(freq, 350.0f, 2200.0f);
        } else if (mode == 1) {
            ph = fxc_phase(ph + inc);
            fc = fxc_log(0.5f + 0.5f * sens * fxc_sin01(ph), 350.0f, 2200.0f);
        } else {
            float pk = 0.0f;
            for (uint32_t i = 0; i < cnt; i++) {
                float a = fabsf(inL[b + i]), c = fabsf(inR[b + i]);
                a = a > c ? a : c;
                pk = a > pk ? a : pk;
            }
            env += (pk - env) * (pk > env ? ke_a : ke_r);
            fc = fxc_log(freq, 200.0f, 1200.0f) * exp2f(3.0f * sens * fxc_clamp01(env * 8.0f));
        }
        fc = fxc_clampf(fc, 20.0f, fmax_);
        if (!w->primed) { fcs = fc; kq = k_t; w->primed = 1; }
        fcs += (fc - fcs) * ks;
        kq += (k_t - kq) * ks;
        float g = tanf(3.14159265f * fcs / fs);
        float a1 = 1.0f / (1.0f + g * (g + kq)), a2 = g * a1, a3 = g * a2;
        float c1 = kq, c2 = 0.4f * kq;
        for (uint32_t i = 0; i < cnt; i++) {
            uint32_t k = b + i;
            m += dm;
            float o[2];
            for (int ch = 0; ch < nch; ch++) {
                float x = in[ch][k];
                float v3 = x - w->ic2[ch];
                float v1 = a1 * w->ic1[ch] + a2 * v3;
                float v2 = w->ic2[ch] + a2 * w->ic1[ch] + a3 * v3;
                w->ic1[ch] = 2.0f * v1 - w->ic1[ch];
                w->ic2[ch] = 2.0f * v2 - w->ic2[ch];
                o[ch] = x * (1.0f - m) + (c1 * v1 + c2 * v2) * m;
            }
            outL[k] = o[0];
            outR[k] = mono ? o[0] : o[1];
        }
        for (int ch = 0; ch < nch; ch++) { w->ic1[ch] = wah_fl(w->ic1[ch]); w->ic2[ch] = wah_fl(w->ic2[ch]); }
    }
    w->env = env < 1e-9f ? 0.0f : env; w->phase = ph; w->fcs = fcs; w->ks_q = kq; w->cur_mix = target;
}

#endif
