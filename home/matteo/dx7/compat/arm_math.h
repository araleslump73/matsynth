// Sostituto minimo di CMSIS-DSP arm_math.h per compilare Synth_Dexed su Linux (Pi e PC).
// Solo le funzioni che Synth_Dexed usa (dexed.cpp, compressor.h), in C semplice: il compilatore le vettorizza.
#ifndef MATSYNTH_ARM_MATH_COMPAT_H
#define MATSYNTH_ARM_MATH_COMPAT_H

#include <math.h>
#include <stdint.h>
#include <string.h>

typedef float float32_t;
typedef int16_t q15_t;
typedef bool boolean;

// Funzioni dell'ambiente Arduino/Teensy che Synth_Dexed si aspetta (come le definisce MiniDexed).
#define constrain(amt, low, high) ((amt) < (low) ? (low) : ((amt) > (high) ? (high) : (amt)))
// (val >> rshift) saturato a `bits` bit con segno, come __SSAT del Cortex-M
static inline int32_t signed_saturate_rshift(int32_t val, int bits, int rshift) {
    int32_t v = val >> rshift, hi = (1 << (bits - 1)) - 1, lo = -(1 << (bits - 1));
    return v > hi ? hi : (v < lo ? lo : v);
}
#include <time.h>
static inline uint32_t millis(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000u + ts.tv_nsec / 1000000u);
}

static inline void arm_fill_f32(float32_t v, float32_t *dst, uint32_t n) { for (uint32_t i = 0; i < n; i++) dst[i] = v; }
static inline void arm_scale_f32(const float32_t *src, float32_t k, float32_t *dst, uint32_t n) { for (uint32_t i = 0; i < n; i++) dst[i] = src[i] * k; }
static inline void arm_mult_f32(const float32_t *a, const float32_t *b, float32_t *dst, uint32_t n) { for (uint32_t i = 0; i < n; i++) dst[i] = a[i] * b[i]; }
static inline void arm_offset_f32(const float32_t *src, float32_t k, float32_t *dst, uint32_t n) { for (uint32_t i = 0; i < n; i++) dst[i] = src[i] + k; }
static inline void arm_sub_f32(const float32_t *a, const float32_t *b, float32_t *dst, uint32_t n) { for (uint32_t i = 0; i < n; i++) dst[i] = a[i] - b[i]; }
static inline float32_t arm_sin_f32(float32_t x) { return sinf(x); }
static inline float32_t arm_cos_f32(float32_t x) { return cosf(x); }
static inline int arm_sqrt_f32(float32_t x, float32_t *out) { *out = x > 0.f ? sqrtf(x) : 0.f; return 0; }

static inline void arm_float_to_q15(const float32_t *src, q15_t *dst, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        float v = src[i] * 32768.f;
        dst[i] = (q15_t)(v > 32767.f ? 32767.f : (v < -32768.f ? -32768.f : v));
    }
}

// biquad in cascata, forma diretta I (coefficienti b0 b1 b2 a1 a2 per stadio, a con il segno di CMSIS)
typedef struct {
    uint32_t numStages;
    float32_t *pState;
    const float32_t *pCoeffs;
} arm_biquad_casd_df1_inst_f32;

static inline void arm_biquad_cascade_df1_init_f32(arm_biquad_casd_df1_inst_f32 *s, uint8_t numStages,
                                                   const float32_t *pCoeffs, float32_t *pState) {
    s->numStages = numStages;
    s->pCoeffs = pCoeffs;
    s->pState = pState;
    memset(pState, 0, sizeof(float32_t) * 4u * numStages);
}

static inline void arm_biquad_cascade_df1_f32(const arm_biquad_casd_df1_inst_f32 *s, const float32_t *src,
                                              float32_t *dst, uint32_t n) {
    const float32_t *c = s->pCoeffs;
    float32_t *st = s->pState;
    const float32_t *in = src;
    for (uint32_t k = 0; k < s->numStages; k++, c += 5, st += 4) {
        float32_t x1 = st[0], x2 = st[1], y1 = st[2], y2 = st[3];
        for (uint32_t i = 0; i < n; i++) {
            float32_t x0 = in[i];
            float32_t y0 = c[0] * x0 + c[1] * x1 + c[2] * x2 + c[3] * y1 + c[4] * y2;
            x2 = x1; x1 = x0; y2 = y1; y1 = y0;
            dst[i] = y0;
        }
        st[0] = x1; st[1] = x2; st[2] = y1; st[3] = y2;
        in = dst;
    }
}

#endif
