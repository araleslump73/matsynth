/* drive.h - overdrive / TS / distorsione / metal / fuzz per chitarra.
 *
 * Parametri (0..1): gain (quanta saturazione), tone (passa-basso dopo il clip, 1,2..8 kHz), level (volume d'uscita),
 * type (si sceglie il piu' vicino fra 0 overdrive, 0,25 TS, 0,5 distorsione, 0,75 metal, 1 fuzz: i valori storici 0 /
 * 0,5 / 1 restano gli stessi modelli), bass (taglio prima del clip: 0,5 = quello del modello, 0 = piu' bassi nel clip,
 * 1 = "tight", da /2,8 a x2,8 la frequenza), mid (campana a 800 Hz dopo il clip, +-8 dB, 0,5 = piatto).
 * Catena: passa-alto prima del clip -> gain -> clip -> campana mid -> passa-basso a due poli (tone) -> level.
 *   overdrive: clip morbido asimmetrico, passa-alto 400 Hz, il grave pulito si riaggiunge (il basso non impasta);
 *   TS: clip morbido simmetrico, passa-alto 720 Hz (la gobba sui medi del Tube Screamer), grave pulito riaggiunto;
 *   distorsione: cubica, passa-alto 120 Hz;
 *   metal: due stadi (tanh, passa-alto a 250 Hz fra i due, tanh stretto), passa-alto 160 Hz, piu' gain;
 *   fuzz: tanh stretto con offset (armoniche pari), passa-alto 60 Hz, blocco DC.
 * La compensazione automatica del livello (1/sqrt del gain) fa si' che girare il gain cambi la saturazione piu' che il
 * volume. Overdrive e TS: senza sovracampionamento (clip morbido + passa-basso). Gli altri: sovracampionamento 2x con
 * un passa-basso a mezza banda a 11 prese, per non fare aliasing. Ingresso mono: un canale solo. Con level 0 non c'e'
 * uscita; non c'e' stato "neutro": se non lo vuoi, spegnilo.
 */
#ifndef MATFX_DRIVE_H
#define MATFX_DRIVE_H
#include "fxcommon.h"

#define DRV_H1 0.2970f
#define DRV_H3 (-0.0531f)
#define DRV_H5 0.0043f

enum { DRV_OD, DRV_TS, DRV_DIST, DRV_METAL, DRV_FUZZ };

typedef struct {
    float hp, lp1, lp2, low;       /* stati dei filtri a un polo */
    float xh[7], zh[6], z0h[2];    /* sovracampionamento */
    float mh;                      /* passa-alto fra i due stadi del metal (a 2x) */
    float dc_x, dc_y;              /* blocco DC (il fuzz sposta il centro) */
    fxc_bq_t mid;                  /* campana dei medi */
} drive_ch_t;

typedef struct {
    double fs;
    _Atomic float gain, tone, level, type, bass, mid;
    drive_ch_t ch[2];
    float cur_gain, cur_tone, cur_level;
    float k_mid;                   /* valore con cui e' calcolata la campana (-1 = da calcolare) */
    int mid_on;                    /* la campana era in uso al blocco prima */
} drive_t;

static void drive_set(drive_t *d, double gain, double tone, double level, double type, double bass, double mid) {
    atomic_store_explicit(&d->gain, fxc_clamp01(gain), memory_order_relaxed);
    atomic_store_explicit(&d->tone, fxc_clamp01(tone), memory_order_relaxed);
    atomic_store_explicit(&d->level, fxc_clamp01(level), memory_order_relaxed);
    atomic_store_explicit(&d->type, fxc_clamp01(type), memory_order_relaxed);
    atomic_store_explicit(&d->bass, fxc_clamp01(bass), memory_order_relaxed);
    atomic_store_explicit(&d->mid, fxc_clamp01(mid), memory_order_relaxed);
}

static int drive_init(drive_t *d, double fs) {
    memset(d, 0, sizeof *d);
    d->fs = fs;
    drive_set(d, 0.4, 0.5, 0.5, 0.0, 0.5, 0.5);
    d->cur_gain = 0.4f; d->cur_tone = 0.5f; d->cur_level = 0.5f;
    d->k_mid = -1.0f;
    return 0;
}

/* Clip a 2x: un campione sovracampionato. */
static inline float drv_clip2x(drive_ch_t *c, int type, float v, float mhk) {
    if (type == DRV_DIST) {                                       /* cubica, tetto a +-0,9 */
        float a = fxc_clampf(v, -1.0f, 1.0f);
        return 1.35f * (a - a * a * a * 0.33333333f);
    }
    if (type == DRV_METAL) {                                      /* due stadi con passa-alto in mezzo */
        float s = fxc_tanh(v);
        c->mh += mhk * (s - c->mh);
        return fxc_tanh(3.5f * (s - c->mh));
    }
    return fxc_tanh(3.0f * v + 0.6f) - 0.5370f;                   /* fuzz: tanh stretto con offset */
}

/* Un canale: tutti i parametri di blocco gia' calcolati. */
static inline float drv_sample(drive_ch_t *c, int type, float x, float hpk, float pre, float lpk, float lowk,
                               float lowmix, float mhk, int use_mid) {
    c->low += lowk * (x - c->low);                         /* grave da riaggiungere (overdrive e TS) */
    c->hp += hpk * (x - c->hp);
    float v = (x - c->hp) * pre;
    float y;
    if (type == DRV_OD) {
        y = v >= 0 ? fxc_tanh(v) : 0.8f * fxc_tanh(1.25f * v);
        y += lowmix * c->low;
    } else if (type == DRV_TS) {
        y = fxc_tanh(v) + lowmix * c->low;
    } else {
        /* sovracampionamento 2x */
        memmove(c->xh, c->xh + 1, 6 * sizeof(float));
        c->xh[6] = v;
        float ye = c->xh[3];
        float yo = 2.0f * (DRV_H1 * (c->xh[3] + c->xh[4]) + DRV_H3 * (c->xh[2] + c->xh[5]) + DRV_H5 * (c->xh[1] + c->xh[6]));
        float z0 = drv_clip2x(c, type, ye, mhk);
        float z1 = drv_clip2x(c, type, yo, mhk);
        memmove(c->zh, c->zh + 1, 5 * sizeof(float));
        c->zh[5] = z1;
        y = 0.5f * c->z0h[1] + DRV_H1 * (c->zh[2] + c->zh[3]) + DRV_H3 * (c->zh[1] + c->zh[4]) + DRV_H5 * (c->zh[0] + c->zh[5]);
        c->z0h[1] = c->z0h[0];
        c->z0h[0] = z0;
    }
    if (use_mid) y = fxc_bq(&c->mid, y);
    c->lp1 += lpk * (y - c->lp1);                           /* tone: due poli */
    c->lp2 += lpk * (c->lp1 - c->lp2);
    float o = c->lp2;
    if (type == DRV_FUZZ) { float t = o - c->dc_x + 0.995f * c->dc_y; c->dc_x = o; c->dc_y = t; o = t; }
    return o;
}

static void drive_process(drive_t *d, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    static const float HP_HZ[5] = { 400.0f, 720.0f, 120.0f, 160.0f, 60.0f };
    static const float PRE_LO[5] = { 1.0f, 1.5f, 3.0f, 4.0f, 4.0f };
    static const float PRE_SPAN[5] = { 24.0f, 40.0f, 60.0f, 150.0f, 80.0f };
    float tg = atomic_load_explicit(&d->gain, memory_order_relaxed);
    float tt = atomic_load_explicit(&d->tone, memory_order_relaxed);
    float tl = atomic_load_explicit(&d->level, memory_order_relaxed);
    float tp = atomic_load_explicit(&d->type, memory_order_relaxed);
    float tb = atomic_load_explicit(&d->bass, memory_order_relaxed);
    float tm = atomic_load_explicit(&d->mid, memory_order_relaxed);
    int type = (int)(tp * 4.0f + 0.5f);
    int mono = fxc_is_mono(inL, inR, n);
    float hpfc = HP_HZ[type] * powf(2.8f, 2.0f * (tb - 0.5f));
    float hpk = 1.0f - expf(-6.2831853f * hpfc / (float)d->fs);
    float lowk = 1.0f - expf(-6.2831853f * 250.0f / (float)d->fs);
    float mhk = 1.0f - expf(-6.2831853f * 250.0f / (2.0f * (float)d->fs));
    int use_mid = fabsf(tm - 0.5f) > 0.01f;
    if (use_mid && !d->mid_on) for (int ch = 0; ch < 2; ch++) memset(d->ch[ch].mid.z, 0, sizeof d->ch[ch].mid.z);   /* riparte pulita */
    d->mid_on = use_mid;
    if (use_mid && tm != d->k_mid) {
        fxc_bq_t q;
        fxc_bq_design(&q, 2, d->fs, 800.0, 0.8, (tm - 0.5f) * 16.0f);
        for (int ch = 0; ch < 2; ch++) memcpy(d->ch[ch].mid.c, q.c, sizeof q.c);   /* stati tenuti: niente scatto */
        d->k_mid = tm;
    }
    float k = fxc_slew_k(0.015f, d->fs, n);
    d->cur_gain += (tg - d->cur_gain) * k;
    d->cur_tone += (tt - d->cur_tone) * k;
    d->cur_level += (tl - d->cur_level) * k;
    float pre = PRE_LO[type] + PRE_SPAN[type] * d->cur_gain * d->cur_gain;
    float lpk = 1.0f - expf(-6.2831853f * fxc_log(d->cur_tone, 1200.0f, 8000.0f) / (float)d->fs);
    /* livello compensato: uscita / pre^esponente; chi satura molto (dist, metal, fuzz) ha gia' un'uscita quasi costante
     * e vuole meno compensazione. Tarati su chitarra vera (tools/fxtune.py): i 5 modelli e tutta la corsa del gain
     * allo stesso volume del bypass (+-2 dB). */
    static const float OUT_K[5] = { 2.7f, 3.8f, 0.56f, 0.40f, 0.37f }, OUT_E[5] = { 0.7f, 0.75f, 0.3f, 0.2f, 0.25f };
    float comp = OUT_K[type] / powf(pre, OUT_E[type]);
    float out_gain = comp * (0.15f + 1.7f * d->cur_level * d->cur_level);
    float lowmix = type == DRV_OD ? 0.35f / sqrtf(pre) : type == DRV_TS ? 0.5f / sqrtf(pre) : 0.0f;
    for (uint32_t i = 0; i < n; i++) {
        float l = drv_sample(&d->ch[0], type, inL[i], hpk, pre, lpk, lowk, lowmix, mhk, use_mid) * out_gain;
        outL[i] = l;
        if (mono) outR[i] = l;
        else outR[i] = drv_sample(&d->ch[1], type, inR[i], hpk, pre, lpk, lowk, lowmix, mhk, use_mid) * out_gain;
    }
}

#endif
