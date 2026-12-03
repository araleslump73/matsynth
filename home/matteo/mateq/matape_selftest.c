/* Prova offline di tape.h (lettura dei WAV, allineamento, loop, mix, ritardi del disco), senza JACK.
 * La esegue build.sh. Scrive i file di prova nella cartella corrente e li cancella. */
#include <assert.h>
#include <math.h>
#include <stdio.h>

#include "tape.h"
#include "wav.h"

#define RATE 48000u

static void le16(FILE *f, uint32_t v) { fputc(v & 0xff, f); fputc((v >> 8) & 0xff, f); }
static void le32(FILE *f, uint32_t v) { le16(f, v & 0xffff); le16(f, v >> 16); }

/* WAV con un blocco in piu' (di lunghezza dispari) prima dei campioni. Campione k = base + k (mono: uguale sui
 * due canali; stereo: sinistro base + k, destro -(base + k)). */
static void make_wav(const char *path, int channels, uint32_t frames, int base, uint32_t rate, int bits) {
    FILE *f = fopen(path, "wb");
    assert(f);
    uint32_t data = frames * 2u * (uint32_t)channels;
    fwrite("RIFF", 1, 4, f);
    le32(f, 4 + 24 + 12 + 8 + data);
    fwrite("WAVEfmt ", 1, 8, f);
    le32(f, 16); le16(f, 1); le16(f, (uint32_t)channels); le32(f, rate);
    le32(f, rate * 2u * (uint32_t)channels); le16(f, 2u * (uint32_t)channels); le16(f, (uint32_t)bits);
    fwrite("LIST", 1, 4, f);
    le32(f, 3);
    fwrite("abc\0", 1, 4, f);
    fwrite("data", 1, 4, f);
    le32(f, data);
    for (uint32_t k = 0; k < frames; k++) {
        le16(f, (uint16_t)(int16_t)(base + (int)k));
        if (channels == 2) le16(f, (uint16_t)(int16_t)-(base + (int)k));
    }
    fclose(f);
}

static float L[4096], R[4096];
static int s16(float v) { return (int)lrintf(v * 32768.0f); }

/* Il prossimo pezzo suonato. */
static void play(tape_t *t, uint32_t n) {
    while (tape_fill(t)) { }
    tape_mix(t, L, R, n, 1.0f, 1.0f);
}

int main(void) {
    tape_t *t = malloc(sizeof *t);
    assert(t && !tape_init(t));

    make_wav("t_mono.wav", 1, 1000, 100, RATE, 16);
    make_wav("t_stereo.wav", 2, 1000, 2000, RATE, 16);
    make_wav("t_rate.wav", 1, 10, 0, 44100, 16);
    make_wav("t_bits.wav", 1, 10, 0, RATE, 24);

    assert(tape_load(t, 0, "t_manca.wav", 0, RATE));
    assert(tape_load(t, 0, "t_rate.wav", 0, RATE));
    assert(tape_load(t, 0, "t_bits.wav", 0, RATE));
    assert(t->slot[0].fd == -1);
    assert(!tape_load(t, 0, "t_mono.wav", 0, RATE));
    assert(t->slot[0].frames == 1000 && t->slot[0].channels == 1);

    /* mono su entrambi i canali; seconda traccia stereo che parte dopo: le due si sommano allineate */
    assert(!tape_load(t, 3, "t_stereo.wav", 10, RATE));
    tape_reset(t, 0);
    play(t, 32);
    assert(s16(L[0]) == 100 && s16(R[0]) == 100 && s16(L[9]) == 109);
    assert(s16(L[10]) == 110 + 2000 && s16(R[10]) == 110 - 2000);
    play(t, 32);                                                    /* continua da dove era */
    assert(s16(L[0]) == 132 + 2022 && s16(R[0]) == 132 - 2022);

    /* oltre la fine dei file: silenzio, non errore */
    tape_reset(t, 2000);
    play(t, 64);
    assert(L[0] == 0 && R[63] == 0);

    /* inizio negativo (testa del file saltata) e posizione a meta' */
    tape_unload(t, 3);
    t->slot[0].start = -5;
    tape_reset(t, 0);
    play(t, 8);
    assert(s16(L[0]) == 105);
    tape_reset(t, 100);
    play(t, 8);
    assert(s16(L[0]) == 205);
    t->slot[0].start = 0;

    /* loop di 300 fotogrammi: si torna all'inizio al campione */
    t->loop_start = 100;
    t->loop_end = 400;
    tape_reset(t, 100);
    play(t, 1000);
    assert(s16(L[0]) == 200 && s16(L[299]) == 499 && s16(L[300]) == 200 && s16(L[600]) == 200 && s16(L[999]) == 299);
    tape_reset(t, 900);                                             /* oltre la fine del loop: dall'inizio del loop */
    play(t, 4);
    assert(s16(L[0]) == 200);
    t->loop_start = t->loop_end = 0;

    /* volume e muto: rampa nel primo periodo, poi il valore pieno */
    tape_reset(t, 0);
    atomic_store(&t->gain[0], 0.5f);
    play(t, 64);
    play(t, 64);
    assert(s16(L[0]) == 82);                                        /* (100 + 64) / 2 */
    atomic_store(&t->gain[0], 0.0f);
    play(t, 64);
    play(t, 64);
    assert(L[0] == 0 && L[63] == 0);
    atomic_store(&t->gain[0], 1.0f);

    /* muto deciso a trasporto fermo con il buffer gia' pronto: dal primo campione, senza rampa */
    tape_reset(t, 0);
    atomic_store(&t->gain[0], 0.0f);
    tape_snap_gains(t);
    play(t, 64);
    assert(L[0] == 0 && L[63] == 0);
    atomic_store(&t->gain[0], 1.0f);

    /* disco in ritardo: silenzio, contato, e al ritorno dei dati si resta a tempo */
    tape_reset(t, 0);
    tape_mix(t, L, R, 128, 1.0f, 1.0f);                             /* buffer ancora vuoto */
    assert(L[0] == 0 && atomic_load(&t->underruns) == 128 && t->deficit == 128);
    play(t, 16);
    assert(s16(L[0]) == 228);                                       /* fotogramma 128, non 0 */

    /* partenza in ritardo: si salta avanti */
    tape_reset(t, 0);
    while (tape_fill(t)) { }
    tape_skip(t, 50);
    play(t, 4);
    assert(s16(L[0]) == 150);

    /* il buffer si riempie e si ferma */
    tape_reset(t, 0);
    uint32_t total = 0, n;
    while ((n = tape_fill(t))) total += n;
    assert(total == TAPE_RING_FRAMES);

    tape_free(t);
    free(t);
    remove("t_mono.wav"); remove("t_stereo.wav"); remove("t_rate.wav"); remove("t_bits.wav");
    puts("matape_selftest: ok");
    return 0;
}
