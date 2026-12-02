/* wav.h - WAV PCM 16 bit stereo per matrec: intestazione e conversione dei campioni. Niente JACK: la prova
 * offline e' matrec_selftest.c. */
#ifndef MATSYNTH_WAV_H
#define MATSYNTH_WAV_H

#include <math.h>
#include <stdint.h>
#include <string.h>

#define WAV_HEADER_BYTES 44
#define WAV_BYTES_PER_FRAME 4                       /* 2 canali x 16 bit */

typedef struct {
    uint32_t rng;                                   /* stato del rumore di dither */
    uint64_t clipped;                               /* campioni oltre il fondo scala */
    float peak;                                     /* massimo valore assoluto visto */
} wav_stats_t;

static inline void wav_le16(uint8_t *p, uint16_t v) { p[0] = v & 0xff; p[1] = v >> 8; }
static inline void wav_le32(uint8_t *p, uint32_t v) { wav_le16(p, v & 0xffff); wav_le16(p + 2, v >> 16); }

/* Intestazione di 44 byte per `frames` fotogrammi a `rate` Hz. */
static inline void wav_header(uint8_t h[WAV_HEADER_BYTES], uint32_t rate, uint32_t frames) {
    uint32_t data = frames * WAV_BYTES_PER_FRAME;
    memcpy(h, "RIFF", 4);
    wav_le32(h + 4, 36 + data);
    memcpy(h + 8, "WAVEfmt ", 8);
    wav_le32(h + 16, 16);                           /* lunghezza del blocco fmt */
    wav_le16(h + 20, 1);                            /* PCM */
    wav_le16(h + 22, 2);
    wav_le32(h + 24, rate);
    wav_le32(h + 28, rate * WAV_BYTES_PER_FRAME);
    wav_le16(h + 32, WAV_BYTES_PER_FRAME);
    wav_le16(h + 34, 16);
    memcpy(h + 36, "data", 4);
    wav_le32(h + 40, data);
}

static inline float wav_rand(uint32_t *s) {         /* uniforme in [0,1) */
    *s = *s * 1664525u + 1013904223u;
    return (float)(*s >> 8) * (1.0f / 16777216.0f);
}

/* Campione float (-1..1) -> 16 bit con dither triangolare. Il silenzio digitale resta zero. */
static inline int16_t wav_sample(float x, wav_stats_t *st) {
    if (x != x || x == 0.0f) return 0;              /* anche NaN */
    float a = fabsf(x);
    if (a > st->peak) st->peak = a;
    if (a > 1.0f) st->clipped++;
    float v = x * 32767.0f + (wav_rand(&st->rng) - wav_rand(&st->rng));
    if (v > 32767.0f) v = 32767.0f;
    if (v < -32768.0f) v = -32768.0f;
    return (int16_t)lrintf(v);
}

#endif
