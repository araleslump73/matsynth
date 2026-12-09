/* rev.h - riverbero stereo semplice e leggero (schema Freeverb: 8 filtri a pettine con smorzamento + 4 passa-tutto
 * per canale), pensato per il Pi Zero 2 W: circa 25 operazioni per campione e canale, memoria fissa (circa 110 KB
 * a 48 kHz) allocata in rev_init, niente lock, niente printf nel ciclo audio.
 *
 * Parametri (tutti da 0 a 1): `mix` = quanto riverbero si sente (0 = nessuno), `decay` = durata della coda,
 * `damp` = quanto la coda perde acuti, `pre` = ritardo prima che il riverbero parta (0 - 100 ms). Il suono diretto
 * resta quasi pieno (cala al massimo di 3 dB a mix 1): il riverbero si aggiunge sotto, come un sottofondo. Con mix = 0 l'uscita e' una copia dell'ingresso (bit per bit) e il
 * riverbero non costa niente. Un cambio di mix si distribuisce su un periodo, cosi' girare la manopola non scatta.
 *
 * La coda ha un high-pass in ingresso, `lowcut` (da 0 a 1 = 20 - 500 Hz, logaritmico, rev_set_lowcut): toglie i bassi dal
 * riverbero senza toccare il diretto. Se non lo imposti vale REV_HP_DEFAULT.
 *
 * Parametri dal thread di controllo al ciclo audio: float atomici (relaxed); il ciclo audio non aspetta mai.
 */
#ifndef MATREV_REV_H
#define MATREV_REV_H

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#if defined(__SSE__)
#include <xmmintrin.h>
#endif

#define REV_COMBS 8
#define REV_ALLPASS 4
#define REV_SPREAD 23                      /* campioni (a 44.1 kHz) di scarto fra canale destro e sinistro */
#define REV_INPUT_GAIN 0.015f
#define REV_WET_GAIN 3.0f
#define REV_DRY_DROP 0.3f                  /* il diretto cala al massimo del 30% a mix 1 */
#define REV_PRE_MAX_S 0.1                  /* pre-delay massimo: 100 ms */
#define REV_PRE_SLEW 0.02f                 /* al massimo quanti campioni di ritardo cambiano per campione */
#define REV_ALLPASS_FB 0.5f
#define REV_HP_MIN_HZ 20.0                 /* high-pass sull'ingresso della coda (`lowcut` 0 - 1, scala logaritmica) */
#define REV_HP_MAX_HZ 500.0
#define REV_HP_DEFAULT 0.55f               /* circa 117 Hz */
#define REV_IDLE_MIX 0.0005f               /* sotto questa soglia il riverbero e' spento */

static const int REV_COMB_LEN[REV_COMBS] = { 1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617 };      /* a 44.1 kHz */
static const int REV_ALLPASS_LEN[REV_ALLPASS] = { 556, 441, 341, 225 };

typedef struct {
    float *buf;
    int len, idx;
    float store;                           /* stato del filtro di smorzamento (solo pettine) */
} rev_line_t;

typedef struct {
    rev_line_t comb[2][REV_COMBS];
    rev_line_t ap[2][REV_ALLPASS];
    float *mem;
    float *pre_buf;                        /* linea del pre-delay (ingresso sommato in mono) */
    int pre_len, pre_idx;
    float pre_cur;                         /* ritardo in uso, in campioni (si avvicina al voluto senza salti) */
    double fs;
    float hp_lp;                           /* high-pass d'ingresso: stato del passa-basso */
    float cur_mix;                         /* thread audio */
    int idle;                              /* uscita = copia dell'ingresso e memoria azzerata */
    _Atomic float mix, decay, damp, pre, lowcut;   /* voluti, dal thread di controllo */
    _Atomic int wet_only;                  /* 1 = send: esce solo la coda (il diretto non c'e'), `mix` e' il livello di ritorno */
} rev_t;

static inline void rev_set_ftz(void) {
#if defined(__aarch64__)
    uint64_t f;
    __asm__ volatile("mrs %0, fpcr" : "=r"(f));
    f |= (1ULL << 24);
    __asm__ volatile("msr fpcr, %0" : : "r"(f));
#elif defined(__arm__)
    uint32_t f;
    __asm__ volatile("vmrs %0, fpscr" : "=r"(f));
    f |= (1u << 24);
    __asm__ volatile("vmsr fpscr, %0" : : "r"(f));
#elif defined(__SSE__)
    _mm_setcsr(_mm_getcsr() | 0x8040);
#endif
}

static inline float rev_clamp01(double v) { return v != v ? 0.0f : v < 0 ? 0.0f : v > 1 ? 1.0f : (float)v; }

static void rev_set(rev_t *r, double mix, double decay, double damp, double pre) {
    atomic_store_explicit(&r->mix, rev_clamp01(mix), memory_order_relaxed);
    atomic_store_explicit(&r->decay, rev_clamp01(decay), memory_order_relaxed);
    atomic_store_explicit(&r->damp, rev_clamp01(damp), memory_order_relaxed);
    atomic_store_explicit(&r->pre, rev_clamp01(pre), memory_order_relaxed);
}

static void rev_set_wet_only(rev_t *r, int on) { atomic_store_explicit(&r->wet_only, on ? 1 : 0, memory_order_relaxed); }

static void rev_set_lowcut(rev_t *r, double lowcut) {
    atomic_store_explicit(&r->lowcut, rev_clamp01(lowcut), memory_order_relaxed);
}

/* Prepara le linee di ritardo per la frequenza di campionamento `fs`. 0 = ok, -1 = memoria esaurita. */
static int rev_init(rev_t *r, double fs, double mix, double decay, double damp, double pre) {
    memset(r, 0, sizeof *r);
    r->fs = fs;
    double k = fs / 44100.0;
    int lens[2][REV_COMBS + REV_ALLPASS];
    size_t total = 0;
    for (int c = 0; c < 2; c++)
        for (int i = 0; i < REV_COMBS + REV_ALLPASS; i++) {
            int base = i < REV_COMBS ? REV_COMB_LEN[i] : REV_ALLPASS_LEN[i - REV_COMBS];
            int n = (int)(base * k + 0.5) + (c ? (int)(REV_SPREAD * k + 0.5) : 0);
            lens[c][i] = n < 1 ? 1 : n;
            total += (size_t)lens[c][i];
        }
    r->pre_len = (int)(REV_PRE_MAX_S * fs) + 3;
    r->mem = calloc(total, sizeof(float));
    r->pre_buf = calloc((size_t)r->pre_len, sizeof(float));
    if (!r->mem || !r->pre_buf) { free(r->mem); free(r->pre_buf); r->mem = r->pre_buf = NULL; return -1; }
    float *p = r->mem;
    for (int c = 0; c < 2; c++)
        for (int i = 0; i < REV_COMBS + REV_ALLPASS; i++) {
            rev_line_t *l = i < REV_COMBS ? &r->comb[c][i] : &r->ap[c][i - REV_COMBS];
            l->buf = p; l->len = lens[c][i];
            p += l->len;
        }
    rev_set(r, mix, decay, damp, pre);
    r->pre_cur = (float)(rev_clamp01(pre) * REV_PRE_MAX_S * fs);
    rev_set_lowcut(r, REV_HP_DEFAULT);
    r->cur_mix = 0;
    r->idle = 1;
    return 0;
}

static void rev_free(rev_t *r) { free(r->mem); free(r->pre_buf); r->mem = r->pre_buf = NULL; }

static void rev_clear(rev_t *r) {
    memset(r->pre_buf, 0, sizeof(float) * (size_t)r->pre_len);
    r->pre_idx = 0;
    r->hp_lp = 0;
    for (int c = 0; c < 2; c++) {
        for (int i = 0; i < REV_COMBS; i++) { memset(r->comb[c][i].buf, 0, sizeof(float) * (size_t)r->comb[c][i].len); r->comb[c][i].store = 0; r->comb[c][i].idx = 0; }
        for (int i = 0; i < REV_ALLPASS; i++) { memset(r->ap[c][i].buf, 0, sizeof(float) * (size_t)r->ap[c][i].len); r->ap[c][i].idx = 0; }
    }
}

/* Un canale: ingresso (gia' scalato) -> coda riverberata. */
static inline float rev_channel(rev_line_t *comb, rev_line_t *ap, float in, float fb, float d1, float d2) {
    float sum = 0;
    for (int i = 0; i < REV_COMBS; i++) {
        rev_line_t *l = &comb[i];
        float o = l->buf[l->idx];
        l->store = o * d2 + l->store * d1;
        l->buf[l->idx] = in + l->store * fb;
        if (++l->idx >= l->len) l->idx = 0;
        sum += o;
    }
    for (int i = 0; i < REV_ALLPASS; i++) {
        rev_line_t *l = &ap[i];
        float b = l->buf[l->idx];
        float o = b - sum;
        l->buf[l->idx] = sum + b * REV_ALLPASS_FB;
        if (++l->idx >= l->len) l->idx = 0;
        sum = o;
    }
    return sum;
}

/* Buffer in/out possono coincidere (in place). */
static void rev_process(rev_t *r, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float target = atomic_load_explicit(&r->mix, memory_order_relaxed);
    if (target < REV_IDLE_MIX && r->cur_mix < REV_IDLE_MIX) {
        if (!r->idle) { rev_clear(r); r->idle = 1; r->cur_mix = 0; }
        if (atomic_load_explicit(&r->wet_only, memory_order_relaxed)) {        /* send: niente da restituire */
            memset(outL, 0, sizeof(float) * n);
            memset(outR, 0, sizeof(float) * n);
            return;
        }
        if (outL != inL) memcpy(outL, inL, sizeof(float) * n);
        if (outR != inR) memcpy(outR, inR, sizeof(float) * n);
        return;
    }
    r->idle = 0;
    float decay = atomic_load_explicit(&r->decay, memory_order_relaxed);
    float damp = atomic_load_explicit(&r->damp, memory_order_relaxed);
    float fb = 0.7f + 0.28f * decay;
    float d1 = 0.4f * damp, d2 = 1.0f - d1;
    float lc = atomic_load_explicit(&r->lowcut, memory_order_relaxed);
    float hp_a = (float)(1.0 - exp(-6.283185307179586 * REV_HP_MIN_HZ * pow(REV_HP_MAX_HZ / REV_HP_MIN_HZ, lc) / r->fs));
    float pre_t = atomic_load_explicit(&r->pre, memory_order_relaxed) * (float)(REV_PRE_MAX_S * r->fs);
    float m = r->cur_mix, dm = n ? (target - m) / (float)n : 0;
    int wet_only = atomic_load_explicit(&r->wet_only, memory_order_relaxed);
    for (uint32_t i = 0; i < n; i++) {
        float l = inL[i], rr = inR[i];
        float in = (l + rr) * REV_INPUT_GAIN;
        r->hp_lp += hp_a * (in - r->hp_lp);                       /* solo la coda: il diretto resta intero */
        in -= r->hp_lp;
        if (r->pre_cur != pre_t) {                                   /* il ritardo si sposta piano: niente scatti */
            float d = pre_t - r->pre_cur;
            r->pre_cur += d > REV_PRE_SLEW ? REV_PRE_SLEW : d < -REV_PRE_SLEW ? -REV_PRE_SLEW : d;
        }
        r->pre_buf[r->pre_idx] = in;
        float pos = (float)r->pre_idx - r->pre_cur;                  /* lettura con interpolazione lineare */
        if (pos < 0) pos += (float)r->pre_len;
        int i0 = (int)pos;
        float fr = pos - (float)i0;
        int i1 = i0 + 1 >= r->pre_len ? 0 : i0 + 1;
        in = r->pre_buf[i0] + (r->pre_buf[i1] - r->pre_buf[i0]) * fr;
        if (++r->pre_idx >= r->pre_len) r->pre_idx = 0;
        float wl = rev_channel(r->comb[0], r->ap[0], in, fb, d1, d2);
        float wr = rev_channel(r->comb[1], r->ap[1], in, fb, d1, d2);
        m += dm;
        float dry = wet_only ? 0.0f : 1.0f - REV_DRY_DROP * m, wet = m * REV_WET_GAIN;
        outL[i] = l * dry + wl * wet;
        outR[i] = rr * dry + wr * wet;
    }
    r->cur_mix = target;
}

#endif
