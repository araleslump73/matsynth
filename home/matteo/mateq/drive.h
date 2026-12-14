/* drive.h - overdrive / distorsione / fuzz per chitarra.
 *
 * Parametri (0..1): gain (quanta saturazione), tone (passa-basso dopo il clip, 1,2..8 kHz), level (volume d'uscita),
 * type (0 = overdrive morbido asimmetrico, 0,5 = distorsione, 1 = fuzz; si sceglie il piu' vicino).
 * Catena: passa-alto prima del clip (OD 400 Hz: il basso non impasta; dist 120 Hz; fuzz 60 Hz) -> gain -> clip ->
 * passa-basso a due poli (tone) -> level. La compensazione automatica del livello (1/sqrt del gain) fa si' che
 * girare il gain cambi la saturazione piu' che il volume. Overdrive: senza sovracampionamento (clip morbido +
 * passa-basso). Distorsione e fuzz: sovracampionamento 2x con un passa-basso a mezza banda a 11 prese, per non fare
 * aliasing. Ingresso mono: un canale solo. Con level 0 non c'e' uscita; non c'e' stato "neutro": se non lo vuoi, spegnilo.
 */
#ifndef MATFX_DRIVE_H
#define MATFX_DRIVE_H
#include "fxcommon.h"

#define DRV_H1 0.2970f
#define DRV_H3 (-0.0531f)
#define DRV_H5 0.0043f

typedef struct {
    float hp, lp1, lp2, low;       /* stati dei filtri a un polo */
    float xh[7], zh[6], z0h[2];    /* sovracampionamento */
    float dc_x, dc_y;              /* blocco DC (il fuzz sposta il centro) */
} drive_ch_t;

typedef struct {
    double fs;
    _Atomic float gain, tone, level, type;
    drive_ch_t ch[2];
    float cur_gain, cur_tone, cur_level;
} drive_t;

static void drive_set(drive_t *d, double gain, double tone, double level, double type) {
    atomic_store_explicit(&d->gain, fxc_clamp01(gain), memory_order_relaxed);
    atomic_store_explicit(&d->tone, fxc_clamp01(tone), memory_order_relaxed);
    atomic_store_explicit(&d->level, fxc_clamp01(level), memory_order_relaxed);
    atomic_store_explicit(&d->type, fxc_clamp01(type), memory_order_relaxed);
}

static int drive_init(drive_t *d, double fs) {
    memset(d, 0, sizeof *d);
    d->fs = fs;
    drive_set(d, 0.4, 0.5, 0.5, 0.0);
    d->cur_gain = 0.4f; d->cur_tone = 0.5f; d->cur_level = 0.5f;
    return 0;
}

/* Un canale: tutti i parametri di blocco gia' calcolati. */
static inline float drv_sample(drive_ch_t *c, int type, float x, float hpk, float pre, float lpk, float lowk, float lowmix) {
    c->low += lowk * (x - c->low);                         /* grave da riaggiungere (solo overdrive) */
    c->hp += hpk * (x - c->hp);
    float v = (x - c->hp) * pre;
    float y;
    if (type == 0) {
        y = v >= 0 ? fxc_tanh(v) : 0.8f * fxc_tanh(1.25f * v);
        y += lowmix * c->low;
    } else {
        /* sovracampionamento 2x */
        memmove(c->xh, c->xh + 1, 6 * sizeof(float));
        c->xh[6] = v;
        float ye = c->xh[3];
        float yo = 2.0f * (DRV_H1 * (c->xh[3] + c->xh[4]) + DRV_H3 * (c->xh[2] + c->xh[5]) + DRV_H5 * (c->xh[1] + c->xh[6]));
        float z0, z1;
        if (type == 1) {                                                          /* distorsione: cubica, tetto a +-0,9 */
            float a = fxc_clampf(ye, -1.0f, 1.0f), b = fxc_clampf(yo, -1.0f, 1.0f);
            z0 = 1.35f * (a - a * a * a * 0.33333333f);                        /* 1,5 * (a - a^3/3) * 0,9 */
            z1 = 1.35f * (b - b * b * b * 0.33333333f);
        } else {                                                                  /* fuzz: tanh stretto con offset */
            z0 = fxc_tanh(3.0f * ye + 0.6f) - 0.5370f;
            z1 = fxc_tanh(3.0f * yo + 0.6f) - 0.5370f;
        }
        memmove(c->zh, c->zh + 1, 5 * sizeof(float));
        c->zh[5] = z1;
        y = 0.5f * c->z0h[1] + DRV_H1 * (c->zh[2] + c->zh[3]) + DRV_H3 * (c->zh[1] + c->zh[4]) + DRV_H5 * (c->zh[0] + c->zh[5]);
        c->z0h[1] = c->z0h[0];
        c->z0h[0] = z0;
    }
    c->lp1 += lpk * (y - c->lp1);                           /* tone: due poli */
    c->lp2 += lpk * (c->lp1 - c->lp2);
    float o = c->lp2;
    if (type == 2) { float t = o - c->dc_x + 0.995f * c->dc_y; c->dc_x = o; c->dc_y = t; o = t; }
    return o;
}

static void drive_process(drive_t *d, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float tg = atomic_load_explicit(&d->gain, memory_order_relaxed);
    float tt = atomic_load_explicit(&d->tone, memory_order_relaxed);
    float tl = atomic_load_explicit(&d->level, memory_order_relaxed);
    float tp = atomic_load_explicit(&d->type, memory_order_relaxed);
    int type = tp < 0.25f ? 0 : tp < 0.75f ? 1 : 2;
    int mono = fxc_is_mono(inL, inR, n);
    float hpfc = type == 0 ? 400.0f : type == 1 ? 120.0f : 60.0f;
    float hpk = 1.0f - expf(-6.2831853f * hpfc / (float)d->fs);
    float lowk = 1.0f - expf(-6.2831853f * 250.0f / (float)d->fs);
    float k = fxc_slew_k(0.015f, d->fs, n);
    d->cur_gain += (tg - d->cur_gain) * k;
    d->cur_tone += (tt - d->cur_tone) * k;
    d->cur_level += (tl - d->cur_level) * k;
    float pre = (type == 0 ? 1.0f + 24.0f * d->cur_gain * d->cur_gain : type == 1 ? 3.0f + 60.0f * d->cur_gain * d->cur_gain : 4.0f + 80.0f * d->cur_gain * d->cur_gain);
    float lpk = 1.0f - expf(-6.2831853f * fxc_log(d->cur_tone, 1200.0f, 8000.0f) / (float)d->fs);
    float comp = 1.8f / sqrtf(pre);                                    /* livello compensato */
    float out_gain = comp * (0.15f + 1.7f * d->cur_level * d->cur_level);
    float lowmix = type == 0 ? 0.35f / sqrtf(pre) : 0.0f;
    for (uint32_t i = 0; i < n; i++) {
        float l = drv_sample(&d->ch[0], type, inL[i], hpk, pre, lpk, lowk, lowmix) * out_gain;
        outL[i] = l;
        if (mono) outR[i] = l;
        else outR[i] = drv_sample(&d->ch[1], type, inR[i], hpk, pre, lpk, lowk, lowmix) * out_gain;
    }
}

#endif
