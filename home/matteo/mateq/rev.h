/* rev.h - riverbero stereo semplice e leggero (schema Freeverb: 8 filtri a pettine con smorzamento + 4 passa-tutto
 * per canale), pensato per il Pi Zero 2 W: circa 25 operazioni per campione e canale, memoria fissa (circa 110 KB
 * a 48 kHz) allocata in rev_init, niente lock, niente printf nel ciclo audio.
 *
 * Parametri (tutti da 0 a 1): `mix` = quanto riverbero si sente (0 = nessuno), `decay` = durata della coda,
 * `damp` = quanto la coda perde acuti. Con mix = 0 l'uscita e' una copia dell'ingresso (bit per bit) e il
 * riverbero non costa niente. Un cambio di mix si distribuisce su un periodo, cosi' girare la manopola non scatta.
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
#define REV_ALLPASS_FB 0.5f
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
    float cur_mix;                         /* thread audio */
    int idle;                              /* uscita = copia dell'ingresso e memoria azzerata */
    _Atomic float mix, decay, damp;        /* voluti, dal thread di controllo */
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

static void rev_set(rev_t *r, double mix, double decay, double damp) {
    atomic_store_explicit(&r->mix, rev_clamp01(mix), memory_order_relaxed);
    atomic_store_explicit(&r->decay, rev_clamp01(decay), memory_order_relaxed);
    atomic_store_explicit(&r->damp, rev_clamp01(damp), memory_order_relaxed);
}

/* Prepara le linee di ritardo per la frequenza di campionamento `fs`. 0 = ok, -1 = memoria esaurita. */
static int rev_init(rev_t *r, double fs, double mix, double decay, double damp) {
    memset(r, 0, sizeof *r);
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
    r->mem = calloc(total, sizeof(float));
    if (!r->mem) return -1;
    float *p = r->mem;
    for (int c = 0; c < 2; c++)
        for (int i = 0; i < REV_COMBS + REV_ALLPASS; i++) {
            rev_line_t *l = i < REV_COMBS ? &r->comb[c][i] : &r->ap[c][i - REV_COMBS];
            l->buf = p; l->len = lens[c][i];
            p += l->len;
        }
    rev_set(r, mix, decay, damp);
    r->cur_mix = 0;
    r->idle = 1;
    return 0;
}

static void rev_free(rev_t *r) { free(r->mem); r->mem = NULL; }

static void rev_clear(rev_t *r) {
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
        if (outL != inL) memcpy(outL, inL, sizeof(float) * n);
        if (outR != inR) memcpy(outR, inR, sizeof(float) * n);
        return;
    }
    r->idle = 0;
    float decay = atomic_load_explicit(&r->decay, memory_order_relaxed);
    float damp = atomic_load_explicit(&r->damp, memory_order_relaxed);
    float fb = 0.7f + 0.28f * decay;
    float d1 = 0.4f * damp, d2 = 1.0f - d1;
    float m = r->cur_mix, dm = n ? (target - m) / (float)n : 0;
    for (uint32_t i = 0; i < n; i++) {
        float l = inL[i], rr = inR[i];
        float in = (l + rr) * REV_INPUT_GAIN;
        float wl = rev_channel(r->comb[0], r->ap[0], in, fb, d1, d2);
        float wr = rev_channel(r->comb[1], r->ap[1], in, fb, d1, d2);
        m += dm;
        float dry = 1.0f - m, wet = m * REV_WET_GAIN;
        outL[i] = l * dry + wl * wet;
        outR[i] = rr * dry + wr * wet;
    }
    r->cur_mix = target;
}

#endif
