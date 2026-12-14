/* delay.h - eco stereo con retroazione, tono nel feedback (ogni ripetizione piu' scura, come un nastro) e ping-pong.
 *
 * Parametri (0..1): time (20..1500 ms, curva quadratica: la prima meta' corsa copre i tempi corti), feedback (0..0,92),
 * tone (passa-basso nella retroazione, 1,5..12 kHz, log), mix (livello del trattato; il secco resta intero),
 * pingpong (<0,5 = stereo normale, altrimenti le ripetizioni rimbalzano fra i canali).
 * Memoria fissa 1,6 s per canale (circa 600 KB a 48 kHz), allocata in delay_init; il tempo si avvicina al voluto
 * senza scatti (al massimo 0,2 campioni di ritardo per campione: se lo muovi suona come un nastro, non come un click).
 * Solo la retroazione passa da un tanh razionale (l'ingresso resta pulito): a feedback alto non esplode. Mix 0 = copia e memoria azzerata.
 * wet_only (send): esce solo il trattato.
 */
#ifndef MATFX_DELAY_H
#define MATFX_DELAY_H
#include "fxcommon.h"

#define DLY_MAX_S 1.6

typedef struct {
    double fs;
    float *buf[2];
    uint32_t len, widx;
    _Atomic float time, feedback, tone, mix, pingpong;
    _Atomic int wet_only;
    float cur_t, lp[2], cur_mix;
    int idle;
} delay_t;

static void delay_set(delay_t *d, double time, double fb, double tone, double mix, double pp) {
    atomic_store_explicit(&d->time, fxc_clamp01(time), memory_order_relaxed);
    atomic_store_explicit(&d->feedback, fxc_clamp01(fb), memory_order_relaxed);
    atomic_store_explicit(&d->tone, fxc_clamp01(tone), memory_order_relaxed);
    atomic_store_explicit(&d->mix, fxc_clamp01(mix), memory_order_relaxed);
    atomic_store_explicit(&d->pingpong, fxc_clamp01(pp), memory_order_relaxed);
}
static void delay_set_wet_only(delay_t *d, int on) { atomic_store_explicit(&d->wet_only, on ? 1 : 0, memory_order_relaxed); }

static float dly_time_s(float v) { return 0.02f + 1.48f * v * v; }

static int delay_init(delay_t *d, double fs) {
    memset(d, 0, sizeof *d);
    d->fs = fs;
    d->len = (uint32_t)(DLY_MAX_S * fs) + 4;
    d->buf[0] = calloc(d->len, sizeof(float));
    d->buf[1] = calloc(d->len, sizeof(float));
    if (!d->buf[0] || !d->buf[1]) { free(d->buf[0]); free(d->buf[1]); d->buf[0] = d->buf[1] = NULL; return -1; }
    delay_set(d, 0.3, 0.35, 0.6, 0.0, 0.0);
    d->cur_t = dly_time_s(0.3f) * (float)fs;
    d->idle = 1;
    return 0;
}

static void delay_free(delay_t *d) { free(d->buf[0]); free(d->buf[1]); d->buf[0] = d->buf[1] = NULL; }

static inline float dly_read(const delay_t *d, int ch, uint32_t w, float t) {
    float pos = (float)w - t;
    if (pos < 0) pos += (float)d->len;
    uint32_t i0 = (uint32_t)pos;
    float fr = pos - (float)i0;
    uint32_t i1 = i0 + 1 >= d->len ? 0 : i0 + 1;
    if (i0 >= d->len) i0 -= d->len;
    return d->buf[ch][i0] + (d->buf[ch][i1] - d->buf[ch][i0]) * fr;
}

static void delay_process(delay_t *d, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&d->mix, memory_order_relaxed);
    int wet_only = atomic_load_explicit(&d->wet_only, memory_order_relaxed);
    if (target < 0.0005f && d->cur_mix < 0.0005f) {
        if (!d->idle) {
            memset(d->buf[0], 0, d->len * sizeof(float)); memset(d->buf[1], 0, d->len * sizeof(float));
            d->lp[0] = d->lp[1] = 0; d->idle = 1; d->cur_mix = 0;
        }
        if (wet_only) { memset(outL, 0, n * sizeof(float)); memset(outR, 0, n * sizeof(float)); return; }
        if (outL != inL) memcpy(outL, inL, n * sizeof(float));
        if (outR != inR) memcpy(outR, inR, n * sizeof(float));
        return;
    }
    d->idle = 0;
    float tt = dly_time_s(atomic_load_explicit(&d->time, memory_order_relaxed)) * (float)d->fs;
    float fb = 0.92f * atomic_load_explicit(&d->feedback, memory_order_relaxed);
    float lpk = 1.0f - expf(-6.2831853f * fxc_log(atomic_load_explicit(&d->tone, memory_order_relaxed), 1500.0f, 12000.0f) / (float)d->fs);
    int pp = atomic_load_explicit(&d->pingpong, memory_order_relaxed) >= 0.5f;
    float m = d->cur_mix, dm = (target - m) / (float)n;
    uint32_t w = d->widx;
    float ct = d->cur_t, maxt = (float)(d->len - 4);
    if (tt > maxt) tt = maxt;
    for (uint32_t i = 0; i < n; i++) {
        float dif = tt - ct;
        ct += dif > 0.2f ? 0.2f : dif < -0.2f ? -0.2f : dif;
        float dl = dly_read(d, 0, w, ct), dr = dly_read(d, 1, w, ct);
        d->lp[0] += lpk * (dl - d->lp[0]);
        d->lp[1] += lpk * (dr - d->lp[1]);
        float l = inL[i], r = inR[i], wl, wr;
        if (pp) { wl = 0.5f * (l + r) + fxc_tanh(fb * d->lp[1]); wr = fxc_tanh(fb * d->lp[0]); }   /* rimbalzo L -> R -> L */
        else { wl = l + fxc_tanh(fb * d->lp[0]); wr = r + fxc_tanh(fb * d->lp[1]); }
        d->buf[0][w] = wl;
        d->buf[1][w] = wr;
        if (++w >= d->len) w = 0;
        m += dm;
        if (wet_only) { outL[i] = dl * m; outR[i] = dr * m; }
        else { outL[i] = l + dl * m; outR[i] = r + dr * m; }
    }
    d->widx = w; d->cur_t = ct; d->cur_mix = target;
}
#endif
