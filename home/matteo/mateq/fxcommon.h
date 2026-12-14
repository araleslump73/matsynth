/* fxcommon.h - pezzi in comune dei DSP da chitarra di matfx (comp, drive, cab, chorus, phaser, trem, delay).
 *
 * Regole per tutti: parametri dal thread di controllo come float atomici (relaxed), tutti normalizzati 0..1 (l'unita'
 * vera, dB o ms o Hz, la sceglie il DSP); il ciclo audio non aspetta, non alloca, non chiama sin/exp/pow per campione
 * (coefficienti e LFO per blocco di FX_BLK campioni con interpolazione lineare); ingresso mono (L == R) calcolato una
 * volta sola; spento o inattivo = copia dell'ingresso senza calcoli.
 */
#ifndef MATFX_FXCOMMON_H
#define MATFX_FXCOMMON_H

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define FX_BLK 16                          /* campioni fra un ricalcolo dei coefficienti e il successivo */
#define FX_PI 3.14159265358979323846

static inline float fxc_clamp01(double v) { return v != v ? 0.0f : v < 0 ? 0.0f : v > 1 ? 1.0f : (float)v; }
static inline float fxc_clampf(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }
static inline float fxc_lerp(float a, float b, float t) { return a + (b - a) * t; }

/* Scala logaritmica: v 0..1 -> lo..hi. */
static inline float fxc_log(float v, float lo, float hi) { return lo * powf(hi / lo, v); }

/* Passo di un filtro a un polo che arriva al 63% in `tau` secondi, applicato a un blocco di n campioni. */
static inline float fxc_slew_k(float tau, double fs, uint32_t n) { return 1.0f - expf(-(float)n / (tau * (float)fs)); }

/* tanh razionale (Pade'), errore < 2% fino a |x| = 3, poi satura: niente chiamate alla libreria nel ciclo. */
static inline float fxc_tanh(float x) {
    if (x > 3.0f) return 1.0f;
    if (x < -3.0f) return -1.0f;
    float x2 = x * x;
    return x * (27.0f + x2) / (27.0f + 9.0f * x2);
}

/* sin(2 pi p) per p in [0,1): parabola raffinata, errore < 0,1% (basta per un LFO). */
static inline float fxc_sin01(float p) {
    float x = p < 0.5f ? p * 2.0f : p * 2.0f - 2.0f;           /* -1..1 */
    float y = 4.0f * x - 4.0f * x * fabsf(x);
    return 0.225f * (y * fabsf(y) - y) + y;
}

/* Fase che avanza di `inc` per blocco e resta in [0,1). */
static inline float fxc_phase(float p) { return p - floorf(p); }

/* Ingresso mono: i due canali identici (la Classica esce cosi'). Costa una memcmp per blocco. */
static inline int fxc_is_mono(const float *l, const float *r, uint32_t n) { return l == r || !memcmp(l, r, n * sizeof(float)); }

/* Biquad RBJ in forma trasposta II. coef = {b0,b1,b2,a1,a2} gia' divisi per a0. */
typedef struct { float c[5]; float z[2]; } fxc_bq_t;

static inline void fxc_bq_design(fxc_bq_t *q, int kind, double fs, double f, double Q, double dbgain) {
    double w = 2.0 * FX_PI * f / fs, cw = cos(w), sw = sin(w);
    double A = pow(10.0, dbgain / 40.0), al = sw / (2.0 * Q);
    double b0, b1, b2, a0, a1, a2;
    switch (kind) {
    case 0: /* passa-basso */
        b0 = (1 - cw) / 2; b1 = 1 - cw; b2 = b0; a0 = 1 + al; a1 = -2 * cw; a2 = 1 - al; break;
    case 1: /* passa-alto */
        b0 = (1 + cw) / 2; b1 = -(1 + cw); b2 = b0; a0 = 1 + al; a1 = -2 * cw; a2 = 1 - al; break;
    case 2: /* campana */
        b0 = 1 + al * A; b1 = -2 * cw; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * cw; a2 = 1 - al / A; break;
    case 3: { /* shelf basso */
        double s = 2 * sqrt(A) * al;
        b0 = A * ((A + 1) - (A - 1) * cw + s); b1 = 2 * A * ((A - 1) - (A + 1) * cw); b2 = A * ((A + 1) - (A - 1) * cw - s);
        a0 = (A + 1) + (A - 1) * cw + s; a1 = -2 * ((A - 1) + (A + 1) * cw); a2 = (A + 1) + (A - 1) * cw - s; break; }
    default: { /* 4: shelf alto */
        double s = 2 * sqrt(A) * al;
        b0 = A * ((A + 1) + (A - 1) * cw + s); b1 = -2 * A * ((A - 1) + (A + 1) * cw); b2 = A * ((A + 1) + (A - 1) * cw - s);
        a0 = (A + 1) - (A - 1) * cw + s; a1 = 2 * ((A - 1) - (A + 1) * cw); a2 = (A + 1) - (A - 1) * cw - s; break; }
    }
    q->c[0] = (float)(b0 / a0); q->c[1] = (float)(b1 / a0); q->c[2] = (float)(b2 / a0);
    q->c[3] = (float)(a1 / a0); q->c[4] = (float)(a2 / a0);
}

static inline float fxc_bq(fxc_bq_t *q, float x) {
    float y = q->c[0] * x + q->z[0];
    q->z[0] = q->c[1] * x - q->c[3] * y + q->z[1];
    q->z[1] = q->c[2] * x - q->c[4] * y;
    return y;
}

#endif
