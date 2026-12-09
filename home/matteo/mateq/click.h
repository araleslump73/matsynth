/* Il click di MatSynth: coda degli istanti (un produttore, il thread dei comandi; un consumatore, il thread audio)
 * e suoni sintetizzati, brevi, che si spengono. Nessuna logica musicale: quando e con che accento lo decide
 * beat_click.py. Senza JACK, provato in matape_selftest.c. */
#ifndef MATSYNTH_CLICK_H
#define MATSYNTH_CLICK_H

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>

#define CLICK_QUEUE 64u                 /* potenza di due; il preconteggio piu' lungo sta ampiamente dentro */
#define CLICK_LATE_US 50000             /* un click piu' in ritardo di cosi' non si suona */

/* I suoni, nell'ordine di beat_click.py SOUNDS: due parziali (freq e freq * ratio), un po' di rumore, durata. */
typedef struct { float freq, ratio, second, noise; int ms; } click_sound_t;
static const click_sound_t CLICK_SOUNDS[] = {
    { 1175.0f, 2.00f, 0.00f, 0.00f, 30 },       /* bip */
    {  820.0f, 2.72f, 0.45f, 0.05f, 25 },       /* legno */
    {  560.0f, 1.51f, 0.90f, 0.00f, 70 },       /* campanaccio */
    { 4000.0f, 1.00f, 0.00f, 0.90f,  8 },       /* tic */
    { 1700.0f, 1.43f, 0.50f, 0.40f, 15 },       /* bacchette */
};
#define CLICK_N_SOUNDS ((int)(sizeof CLICK_SOUNDS / sizeof CLICK_SOUNDS[0]))

typedef struct { int64_t at_us; int accent; } click_event_t;

typedef struct {
    click_event_t queue[CLICK_QUEUE];
    atomic_uint head, tail, flush_to;
    _Atomic float gain;
    atomic_int sound;
    uint32_t left, seed;                /* campioni ancora da suonare del click in corso; rumore */
    float phase, step, amp, decay, ratio, second, noise;
} click_t;

static inline void click_init(click_t *c) {
    memset(c, 0, sizeof *c);
    atomic_store(&c->gain, 1.0f);
    c->seed = 1;
}

/* Thread dei comandi. -> 0, o -1 se la coda e' piena (il click si perde). */
static inline int click_add(click_t *c, int64_t at_us, int accent) {
    unsigned head = atomic_load(&c->head);
    if (head - atomic_load(&c->tail) >= CLICK_QUEUE) return -1;
    c->queue[head % CLICK_QUEUE] = (click_event_t){ at_us, accent };
    atomic_store(&c->head, head + 1);
    return 0;
}

/* Thread dei comandi: scarta tutto quello che e' in coda e non e' ancora partito. */
static inline void click_flush(click_t *c) { atomic_store(&c->flush_to, atomic_load(&c->head)); }

/* `accent` come meter.py: 0 inizio battuta (piu' acuto e forte), 1 inizio gruppo, 2 altra pulsazione. */
static inline void click_start(click_t *c, int accent, uint32_t rate) {
    int i = atomic_load(&c->sound);
    const click_sound_t *s = &CLICK_SOUNDS[i >= 0 && i < CLICK_N_SOUNDS ? i : 0];
    c->amp = accent == 0 ? 0.8f : accent == 1 ? 0.6f : 0.35f;
    c->step = 6.2831853f * s->freq * (accent == 0 ? 1.5f : 1.0f) / (float)rate;
    c->phase = 0.0f;
    c->ratio = s->ratio;
    c->second = s->second;
    c->noise = s->noise;
    c->left = rate * (uint32_t)s->ms / 1000;
    c->decay = powf(0.01f, 1.0f / (float)c->left);
}

static inline void click_render(click_t *c, float *out, uint32_t from, uint32_t to, float gain) {
    for (uint32_t k = from; k < to && c->left; k++, c->left--) {
        c->seed = c->seed * 1103515245u + 12345u;
        float white = (float)(int32_t)c->seed * (1.0f / 2147483648.0f);
        float tone = sinf(c->phase) + c->second * sinf(c->phase * c->ratio);
        out[k] = c->amp * gain * ((1.0f - c->noise) * tone / (1.0f + c->second) + c->noise * white);
        c->phase += c->step;
        c->amp *= c->decay;
    }
}

/* Thread audio: scrive `n` campioni; `now_us` e' l'istante del primo. */
static inline void click_process(click_t *c, float *out, uint32_t n, int64_t now_us, uint32_t rate) {
    memset(out, 0, n * sizeof *out);
    float gain = atomic_load(&c->gain);
    unsigned flush = atomic_load(&c->flush_to), tail = atomic_load(&c->tail);
    if ((int)(flush - tail) > 0) tail = flush;
    uint32_t done = 0;
    while (tail != atomic_load(&c->head)) {
        click_event_t e = c->queue[tail % CLICK_QUEUE];
        if (e.at_us < now_us - CLICK_LATE_US) { tail++; continue; }
        int64_t at = llround((double)(e.at_us - now_us) * (double)rate / 1e6);
        if (at >= (int64_t)n) break;
        uint32_t start = at > (int64_t)done ? (uint32_t)at : done;
        click_render(c, out, done, start, gain);            /* coda del click precedente */
        click_start(c, e.accent, rate);
        done = start;
        tail++;
    }
    atomic_store(&c->tail, tail);
    click_render(c, out, done, n, gain);
}

#endif
