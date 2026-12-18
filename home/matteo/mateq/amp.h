/* amp.h - testata valvolare per chitarra, con cassa opzionale incorporata (un solo posto nel rack).
 *
 * Parametri (0..1): gain, bass, mid, treble (tone stack, 0,5 = piatto, +-12 dB), presence (shelf 4,5 kHz dopo il
 * finale, +-8 dB), master (spinta e volume del finale: piu' master = piu' saturazione e "sag"), voice (si sceglie il
 * piu' vicino fra 0 pulito, 0,5 crunch, 1 lead), cab (0 = nessuna cassa, poi i 4 modelli di cab.h: 0,25 1x12 aperto,
 * 0,5 2x12, 0,75 4x12, 1 1x10 brillante).
 *
 * Catena (mono, come una testata vera: un ingresso stereo si somma):
 *   passa-alto d'ingresso 70 Hz (+ "bright" per il pulito) -> preamp a 2x: stadio triodo 1 (tanh con bias: asimmetrico,
 *   armoniche pari), accoppiamento fra gli stadi (passa-alto + passa-basso "Miller"), stadio triodo 2 -> ritorno a 1x
 *   -> blocco DC -> tone stack (shelf 120 Hz, campana 650 Hz, shelf 2,8 kHz) -> finale push-pull (tanh simmetrico:
 *   armoniche dispari) con sag (un inviluppo abbassa la spinta quando si suona forte) -> presence -> master -> cassa.
 * Il bias del primo stadio si sposta con l'inviluppo (piu' forte = piu' asimmetrico): l'amp "risponde alla pennata".
 * Il sovracampionamento usa lo stesso mezza banda di drive.h. Costo stimato: un drive a 2x + 4 biquad + la cassa.
 */
#ifndef MATFX_AMP_H
#define MATFX_AMP_H
#include "cab.h"
#include "drive.h"
#include "fxcommon.h"

#define AMP_VOICES 3

typedef struct {
    float pre_lo, pre_hi;          /* gain totale del preamp: da pre_lo (gain 0) a pre_hi (gain 1), scala log */
    float bias1, bias2;            /* bias dei due stadi (asimmetria) */
    float hp_inter, lp_inter;      /* accoppiamento fra gli stadi (Hz) */
    float bright_db;               /* shelf alto d'ingresso (canale pulito) */
    float lp_plate;                /* passa-basso dopo il secondo stadio (Hz) */
    float split;                   /* quota del gain sul primo stadio (0..1, in esponente) */
    float out;                     /* livello d'uscita del preamp, per compensare */
    float cexp;                    /* compensazione del gain: uscita / pre^cexp (satura = meno compensazione) */
} amp_voice_t;

static const amp_voice_t AMP_VOICE[AMP_VOICES] = {
    { 0.6f, 6.0f, 0.15f, 0.10f, 30.0f, 12000.0f, 4.0f, 14000.0f, 0.5f, 1.0f, 0.5f },     /* pulito: quasi lineare, brillante */
    { 2.0f, 60.0f, 0.30f, 0.20f, 320.0f, 7500.0f, 1.5f, 9000.0f, 0.45f, 0.8f, 0.5f },  /* crunch: inglese */
    { 6.0f, 400.0f, 0.35f, 0.25f, 450.0f, 4500.0f, 0.0f, 7000.0f, 0.42f, 0.48f, 0.3f }, /* lead: due stadi pieni */
};

typedef struct {
    float hp_in;                   /* passa-alto d'ingresso (1x) */
    fxc_bq_t bright;
    float xh[7], zh[6], z0h[2];    /* sovracampionamento */
    float ih, il;                  /* accoppiamento fra gli stadi (2x) */
    float p1, p2;                  /* passa-basso a 2 poli dopo il secondo stadio */
    float u4[4], d4[4], d4e;       /* da 2x a 4x e ritorno (crunch e lead) */
    float dc_x, dc_y;
    fxc_bq_t ts[3];                /* tone stack */
    fxc_bq_t pres;
} amp_ch_t;

typedef struct {
    double fs;
    _Atomic float gain, bass, mid, treble, presence, master, voice, cab;
    amp_ch_t ch[2];
    float cur_gain, cur_master;
    float env1, sag;               /* inviluppi: bias del primo stadio, sag del finale */
    float k_bass, k_mid, k_treble, k_pres;
    int k_voice, k_cab;
    cab_t cabinet;
} amp_t;

static void amp_set(amp_t *a, double gain, double bass, double mid, double treble, double presence, double master,
                    double voice, double cab) {
    atomic_store_explicit(&a->gain, fxc_clamp01(gain), memory_order_relaxed);
    atomic_store_explicit(&a->bass, fxc_clamp01(bass), memory_order_relaxed);
    atomic_store_explicit(&a->mid, fxc_clamp01(mid), memory_order_relaxed);
    atomic_store_explicit(&a->treble, fxc_clamp01(treble), memory_order_relaxed);
    atomic_store_explicit(&a->presence, fxc_clamp01(presence), memory_order_relaxed);
    atomic_store_explicit(&a->master, fxc_clamp01(master), memory_order_relaxed);
    atomic_store_explicit(&a->voice, fxc_clamp01(voice), memory_order_relaxed);
    atomic_store_explicit(&a->cab, fxc_clamp01(cab), memory_order_relaxed);
}

static int amp_init(amp_t *a, double fs) {
    memset(a, 0, sizeof *a);
    a->fs = fs;
    amp_set(a, 0.4, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.0);
    a->cur_gain = 0.4f; a->cur_master = 0.5f;
    a->k_bass = a->k_mid = a->k_treble = a->k_pres = -1.0f;
    a->k_voice = a->k_cab = -1;
    return cab_init(&a->cabinet, fs);
}

static void amp_design(amp_t *a, int voice, float bass, float mid, float treble, float pres) {
    fxc_bq_t q[5];
    fxc_bq_design(&q[0], 3, a->fs, 120.0, 0.6, (bass - 0.5f) * 24.0f);
    fxc_bq_design(&q[1], 2, a->fs, 650.0, 0.7, (mid - 0.5f) * 24.0f);
    fxc_bq_design(&q[2], 4, a->fs, 2800.0, 0.6, (treble - 0.5f) * 24.0f);
    fxc_bq_design(&q[3], 4, a->fs, 4500.0, 0.7, (pres - 0.5f) * 16.0f);
    fxc_bq_design(&q[4], 4, a->fs, 1500.0, 0.6, AMP_VOICE[voice].bright_db);
    for (int ch = 0; ch < 2; ch++) {                         /* stati tenuti: niente scatto */
        for (int i = 0; i < 3; i++) memcpy(a->ch[ch].ts[i].c, q[i].c, sizeof q[i].c);
        memcpy(a->ch[ch].pres.c, q[3].c, sizeof q[3].c);
        memcpy(a->ch[ch].bright.c, q[4].c, sizeof q[4].c);
    }
    a->k_voice = voice; a->k_bass = bass; a->k_mid = mid; a->k_treble = treble; a->k_pres = pres;
}

/* Parametri di blocco del preamp. */
typedef struct { float g1, g2, b1, o1, b2, o2, ihk, ilk, pk, hpk, pre_out; int bright, x4; } amp_blk_t;

/* Secondo stadio (inverte, come una valvola) + passa-basso di placca, alla frequenza di P->pk. */
static inline float amp_stage2(amp_ch_t *c, float v, const amp_blk_t *P) {
    float y = -(fxc_tanh(P->g2 * v + P->b2) - P->o2);
    c->p1 += P->pk * (y - c->p1);                            /* placca: le capacita' tagliano gli acuti prodotti */
    c->p2 += P->pk * (c->p1 - c->p2);
    return c->p2;
}

/* Un campione a 2x: primo stadio e accoppiamento a 2x (l'accoppiamento taglia sopra lp_inter, quindi il segnale per il
 * secondo stadio e' gia' stretto); con x4 il secondo stadio gira a 4x con un mezza banda corto (4 prese, 9/16 e
 * -1/16: a 4x la transizione va da 24 a 72 kHz, basta) e torna a 2x con lo stesso filtro. */
static inline float amp_2x(amp_ch_t *c, float v, const amp_blk_t *P) {
    float s = fxc_tanh(P->g1 * v + P->b1) - P->o1;
    c->ih += P->ihk * (s - c->ih);                           /* accoppiamento: passa-alto ... */
    s -= c->ih;
    c->il += P->ilk * (s - c->il);                           /* ... e passa-basso */
    if (!P->x4) return amp_stage2(c, c->il, P);
    c->u4[0] = c->u4[1]; c->u4[1] = c->u4[2]; c->u4[2] = c->u4[3]; c->u4[3] = c->il;
    float e = c->u4[1], o = (9.0f * (c->u4[1] + c->u4[2]) - (c->u4[0] + c->u4[3])) * 0.0625f;
    float z0 = amp_stage2(c, e, P), z1 = amp_stage2(c, o, P);
    c->d4[0] = c->d4[1]; c->d4[1] = c->d4[2]; c->d4[2] = c->d4[3]; c->d4[3] = z1;
    float y = 0.5f * c->d4e + 0.28125f * (c->d4[1] + c->d4[2]) - 0.03125f * (c->d4[0] + c->d4[3]);
    c->d4e = z0;
    return y;
}

/* Preamp di un canale fino al tone stack compreso; restituisce la somma di |ingresso| per l'inviluppo. */
static float amp_pre(amp_ch_t *c, const float *in, float *out, uint32_t n, const amp_blk_t *P) {
    float acc = 0.0f;
    for (uint32_t i = 0; i < n; i++) {
        float x = in[i];
        c->hp_in += P->hpk * (x - c->hp_in);
        x -= c->hp_in;
        if (P->bright) x = fxc_bq(&c->bright, x);
        acc += fabsf(x);
        memmove(c->xh, c->xh + 1, 6 * sizeof(float));
        c->xh[6] = x;
        float ye = c->xh[3];
        float yo = 2.0f * (DRV_H1 * (c->xh[3] + c->xh[4]) + DRV_H3 * (c->xh[2] + c->xh[5]) + DRV_H5 * (c->xh[1] + c->xh[6]));
        float z0 = amp_2x(c, ye, P);
        float z1 = amp_2x(c, yo, P);
        memmove(c->zh, c->zh + 1, 5 * sizeof(float));
        c->zh[5] = z1;
        float y = 0.5f * c->z0h[1] + DRV_H1 * (c->zh[2] + c->zh[3]) + DRV_H3 * (c->zh[1] + c->zh[4]) + DRV_H5 * (c->zh[0] + c->zh[5]);
        c->z0h[1] = c->z0h[0];
        c->z0h[0] = z0;
        float t = y - c->dc_x + 0.999f * c->dc_y;            /* blocco DC: il bias sposta il centro */
        c->dc_x = y; c->dc_y = t;
        y = t * P->pre_out;
        for (int s = 0; s < 3; s++) y = fxc_bq(&c->ts[s], y);
        out[i] = y;
    }
    return acc;
}

static void amp_process(amp_t *a, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float tg = atomic_load_explicit(&a->gain, memory_order_relaxed);
    float tb = atomic_load_explicit(&a->bass, memory_order_relaxed);
    float tmi = atomic_load_explicit(&a->mid, memory_order_relaxed);
    float ttr = atomic_load_explicit(&a->treble, memory_order_relaxed);
    float tpr = atomic_load_explicit(&a->presence, memory_order_relaxed);
    float tma = atomic_load_explicit(&a->master, memory_order_relaxed);
    int voice = (int)(atomic_load_explicit(&a->voice, memory_order_relaxed) * (AMP_VOICES - 1) + 0.5f);
    int cab = (int)(atomic_load_explicit(&a->cab, memory_order_relaxed) * 4.0f + 0.5f);
    if (voice != a->k_voice || tb != a->k_bass || tmi != a->k_mid || ttr != a->k_treble || tpr != a->k_pres)
        amp_design(a, voice, tb, tmi, ttr, tpr);
    if (cab != a->k_cab) {
        if (cab > 0) cab_set(&a->cabinet, (cab - 1) / 3.0, 0.5, 0.5, 1.0);
        a->k_cab = cab;
    }
    const amp_voice_t *V = &AMP_VOICE[voice];
    float fs = (float)a->fs;
    float k = fxc_slew_k(0.015f, a->fs, n);
    a->cur_gain += (tg - a->cur_gain) * k;
    a->cur_master += (tma - a->cur_master) * k;

    /* gain del preamp diviso sui due stadi; bias del primo spostato dall'inviluppo */
    float pre = fxc_log(a->cur_gain, V->pre_lo, V->pre_hi);
    amp_blk_t P;
    P.x4 = voice > 0;                                        /* crunch e lead: stadi a 4x (meno aliasing) */
    float fs2 = 2.0f * fs, fso = (P.x4 ? 4.0f : 2.0f) * fs;
    P.g1 = powf(pre, V->split); P.g2 = pre / P.g1;
    P.b1 = V->bias1 + 0.4f * fxc_clampf(a->env1, 0.0f, 1.0f); P.b2 = V->bias2;
    P.o1 = fxc_tanh(P.b1); P.o2 = fxc_tanh(P.b2);
    P.ihk = 1.0f - expf(-6.2831853f * V->hp_inter / fs2);
    P.ilk = 1.0f - expf(-6.2831853f * V->lp_inter / fs2);
    P.pk = 1.0f - expf(-6.2831853f * V->lp_plate / fso);
    P.hpk = 1.0f - expf(-6.2831853f * 70.0f / fs);
    /* uscita del preamp: a basso gain e' lineare (x * pre), poi satura a ~1: si porta a un livello simile */
    P.pre_out = V->out / (pre < 1.0f ? 1.0f : powf(pre, V->cexp));
    P.bright = V->bright_db > 0.01f;
    /* una testata e' mono: un ingresso stereo si somma (cosi' costa sempre un canale solo) */
    const float *in = inL;
    if (!fxc_is_mono(inL, inR, n)) {
        for (uint32_t i = 0; i < n; i++) outL[i] = 0.5f * (inL[i] + inR[i]);
        in = outL;
    }
    float acc = amp_pre(&a->ch[0], in, outL, n, &P);
    /* inviluppo del bias: sale in ~30 ms, scende in ~300 ms */
    float lvl = acc / (float)n * pre;
    a->env1 += (lvl - a->env1) * fxc_slew_k(lvl > a->env1 ? 0.03f : 0.3f, a->fs, n);

    /* finale push-pull con sag, presence, master */
    float drivep = 0.6f + 3.0f * a->cur_master * a->cur_master;
    float gsag = 1.0f / (1.0f + 0.6f * a->sag * a->cur_master);
    float vol = (0.25f + 1.1f * a->cur_master) / (drivep < 1.0f ? 1.0f : sqrtf(drivep));
    float peak = 0.0f;
    amp_ch_t *c = &a->ch[0];
    for (uint32_t i = 0; i < n; i++) {
        float p = outL[i] * drivep * gsag;
        float ap = fabsf(p);
        if (ap > peak) peak = ap;
        outL[i] = fxc_bq(&c->pres, fxc_tanh(p)) * vol;
    }
    a->sag += (peak - a->sag) * fxc_slew_k(peak > a->sag ? 0.02f : 0.25f, a->fs, n);
    memcpy(outR, outL, n * sizeof(float));
    if (cab > 0) cab_process(&a->cabinet, outL, outR, outL, outR, n);
}

#endif
