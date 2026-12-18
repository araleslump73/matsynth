/* Prova offline di tape.h (clip, allineamento, loop, sfumature, mix, ritardi del disco, registrazione, picchi),
 * senza JACK. La esegue build.sh. Scrive i file di prova nella cartella corrente e li cancella. */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#include "click.h"
#include "tape.h"

#define RATE 48000u

static void le16(FILE *f, uint32_t v) { fputc(v & 0xff, f); fputc((v >> 8) & 0xff, f); }
static void le32(FILE *f, uint32_t v) { le16(f, v & 0xffff); le16(f, v >> 16); }

/* WAV con un blocco in piu' (di lunghezza dispari) prima dei campioni. Campione k = base + k (mono: uguale sui
 * due canali; stereo: sinistro base + k, destro -(base + k)); con `flat` tutti uguali a base. */
static void make_wav(const char *path, int channels, uint32_t frames, int base, uint32_t rate, int bits, int flat) {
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
        int v = flat ? base : base + (int)k;
        le16(f, (uint16_t)(int16_t)v);
        if (channels == 2) le16(f, (uint16_t)(int16_t)-v);
    }
    fclose(f);
}

/* WAV mono con un seno (ampiezza 8000) a `hz`. */
static void make_sine(const char *path, uint32_t frames, double hz) {
    FILE *f = fopen(path, "wb");
    assert(f);
    uint32_t data = frames * 2u;
    fwrite("RIFF", 1, 4, f);
    le32(f, 36 + data);
    fwrite("WAVEfmt ", 1, 8, f);
    le32(f, 16); le16(f, 1); le16(f, 1); le32(f, RATE); le32(f, RATE * 2u); le16(f, 2); le16(f, 16);
    fwrite("data", 1, 4, f);
    le32(f, data);
    for (uint32_t k = 0; k < frames; k++) le16(f, (uint16_t)(int16_t)lrint(8000 * sin(2 * M_PI * hz * k / RATE)));
    fclose(f);
}

/* Ampiezza (picco) di L sugli ultimi `n` campioni. */
static double peak_of(const float *x, uint32_t from, uint32_t n) {
    double m = 0;
    for (uint32_t k = from; k < from + n; k++) if (fabs(x[k]) > m) m = fabs(x[k]);
    return m;
}

static float L[4096], R[4096];
static int s16(float v) { return (int)lrintf(v * 32768.0f); }

/* Il prossimo pezzo suonato. */
static void play(tape_t *t, uint32_t n) {
    while (tape_fill(t)) { }
    tape_mix(t, L, R, n, 1.0f, 1.0f);
}

static void one(tape_t *t, int i, const char *path, int64_t start, int64_t in, int64_t len) {
    tape_clear(t, i);
    assert(!tape_add_clip(t, i, path, start, in, len, RATE));
    tape_join(t, i);
}

static void test_click(void) {
    static click_t c;
    static float out[4800];
    click_init(&c);
    assert(!click_add(&c, 1000000 + 10000, 0));                       /* 10 ms dopo l'inizio del blocco */
    click_process(&c, out, 4800, 1000000, RATE);
    for (int k = 0; k <= 480; k++) assert(out[k] == 0.0f);            /* il seno parte da zero al campione 480 */
    assert(fabsf(out[485]) > 0.1f);
    for (int k = 480 + (int)(RATE * 30 / 1000); k < 4800; k++) assert(out[k] == 0.0f);
    for (int s = 0; s < CLICK_N_SOUNDS; s++) {                        /* ogni suono si sente e non satura */
        atomic_store(&c.sound, s);
        assert(!click_add(&c, 1500000, 0));
        click_process(&c, out, 4800, 1500000, RATE);
        float peak = 0.0f;
        for (int k = 0; k < 4800; k++) if (fabsf(out[k]) > peak) peak = fabsf(out[k]);
        assert(peak > 0.15f && peak <= 0.8f);
        assert(out[4799] == 0.0f);
    }
    assert(!click_add(&c, 2000000, 1));                               /* in coda e poi tolto */
    click_flush(&c);
    click_process(&c, out, 4800, 2000000, RATE);
    for (int k = 0; k < 4800; k++) assert(out[k] == 0.0f);
    assert(!click_add(&c, 1000, 0));                                  /* troppo vecchio: si scarta */
    click_process(&c, out, 480, 3000000, RATE);
    for (int k = 0; k < 480; k++) assert(out[k] == 0.0f);
    for (unsigned i = 0; i < CLICK_QUEUE; i++) assert(!click_add(&c, 9000000 + i, 0));
    assert(click_add(&c, 9999999, 0) == -1);                          /* coda piena */
}

/* Ascolto dell'ingresso della traccia armata: volume, mono su due lati, send, sfumata all'armo e al disarmo. */
static void test_input(void) {
    tape_t *t = malloc(sizeof *t);
    assert(t && !tape_init(t));
    float il[64], ir[64], L[64], R[64], a[4][64], *ax[4] = { a[0], a[1], a[2], a[3] };
    for (int k = 0; k < 64; k++) { il[k] = 0.5f; ir[k] = -0.25f; }
    memset(L, 0, sizeof L); memset(R, 0, sizeof R);
    tape_input(t, il, ir, L, R, 64, ax, 2);                          /* nessuno in ascolto: niente */
    assert(L[63] == 0.0f && R[63] == 0.0f);
    atomic_store(&t->gain[3], 0.5f);
    atomic_store(&t->send[3][1], 1.0f);
    atomic_store(&t->in_slot, 3);                                    /* mono */
    memset(L, 0, sizeof L); memset(R, 0, sizeof R); memset(a, 0, sizeof a);
    tape_input(t, il, ir, L, R, 64, ax, 2);                          /* primo periodo: sale da zero */
    assert(L[0] == 0.0f && L[63] > 0.2f && L[63] < 0.25f && R[63] == L[63]);
    assert(a[0][63] == 0.0f && a[2][63] > 0.0f && a[3][63] == a[2][63]);          /* bus 1 = buffer 2 e 3 */
    memset(L, 0, sizeof L); memset(R, 0, sizeof R); memset(a, 0, sizeof a);
    tape_input(t, il, ir, L, R, 64, ax, 2);                          /* a regime: 0.5 * 0.5, send post-fader */
    assert(fabsf(L[10] - 0.25f) < 1e-6f && fabsf(R[10] - 0.25f) < 1e-6f && fabsf(a[2][10] - 0.25f) < 1e-6f);
    L[0] = 1.0f;                                                     /* somma, non sovrascrive */
    tape_input(t, il, ir, L, R, 64, ax, 2);
    assert(fabsf(L[0] - 1.25f) < 1e-6f);
    atomic_store(&t->in_stereo, 1);
    memset(L, 0, sizeof L); memset(R, 0, sizeof R);
    tape_input(t, il, ir, L, R, 64, ax, 2);
    assert(fabsf(R[10] + 0.125f) < 1e-6f);
    atomic_store(&t->in_slot, -1);                                   /* disarmo: sfuma, poi silenzio */
    memset(L, 0, sizeof L); memset(R, 0, sizeof R);
    tape_input(t, il, ir, L, R, 64, ax, 2);
    assert(L[0] > 0.24f && L[63] < 0.01f);
    memset(L, 0, sizeof L);
    tape_input(t, il, ir, L, R, 64, ax, 2);
    assert(L[0] == 0.0f && L[63] == 0.0f && t->in_cur == -1);
    tape_free(t);
    free(t);
}

int main(void) {
    test_click();
    test_input();
    tape_t *t = malloc(sizeof *t);
    assert(t && !tape_init(t));

    make_wav("t_mono.wav", 1, 4000, 100, RATE, 16, 0);
    make_wav("t_stereo.wav", 2, 4000, 2000, RATE, 16, 0);
    make_wav("t_flat.wav", 1, 4000, 14400, RATE, 16, 1);
    make_wav("t_rate.wav", 1, 10, 0, 44100, 16, 0);
    make_wav("t_bits.wav", 1, 10, 0, RATE, 24, 0);

    assert(tape_add_clip(t, 0, "t_manca.wav", 0, 0, 10, RATE));
    assert(tape_add_clip(t, 0, "t_rate.wav", 0, 0, 10, RATE));
    assert(tape_add_clip(t, 0, "t_bits.wav", 0, 0, 10, RATE));
    assert(t->n_clips[0] == 0);

    /* due tracce allineate: mono su entrambi i canali, la stereo parte dopo. Dentro la clip, lontano dai bordi */
    one(t, 0, "t_mono.wav", 0, 0, 4000);
    one(t, 3, "t_stereo.wav", 1000, 0, 3000);
    tape_reset(t, 500);
    play(t, 32);
    assert(s16(L[0]) == 600 && s16(R[0]) == 600);
    tape_reset(t, 1500);
    play(t, 32);
    assert(s16(L[0]) == 1600 + 2500 && s16(R[0]) == 1600 - 2500);
    play(t, 32);                                                    /* continua da dove era */
    assert(s16(L[0]) == 1632 + 2532);

    /* send: traccia 0 (mono, 100 + k) con livello 0.5 sul bus 1: meta' del segnale post-gain su quel bus, nulla sugli altri */
    {
        static float AL[4][64], AR[4][64];
        float *ax[8];
        for (int b = 0; b < 4; b++) { ax[2 * b] = AL[b]; ax[2 * b + 1] = AR[b]; }
        tape_clear(t, 3);                                           /* resta solo la traccia 0 */
        atomic_store(&t->send[0][1], 0.5f);
        atomic_store(&t->gain[0], 2.0f);
        tape_reset(t, 500);                                         /* reset prende il volume e il send senza rampa */
        while (tape_fill(t)) { }
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR);
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 4);
        assert(s16(L[0]) == 1200 && s16(AL[1][0]) == 600 && s16(AR[1][0]) == 600);   /* (100 + 500) * 2 * 0.5 */
        assert(s16(AL[1][31]) == s16(L[31] * 0.5f));
        for (int b = 0; b < 4; b++)
            if (b != 1) for (int j = 0; j < 32; j++) assert(AL[b][j] == 0 && AR[b][j] == 0);
        /* bus non attivi (n_aux = 1): il bus 1 non e' toccato */
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR);
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 1);
        assert(AL[1][0] == 0 && AL[0][0] == 0);
        /* livello 0: non tocca niente */
        atomic_store(&t->send[0][1], 0.0f);
        tape_reset(t, 500);
        while (tape_fill(t)) { }
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR);
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 4);
        for (int b = 0; b < 4; b++) for (int j = 0; j < 32; j++) assert(AL[b][j] == 0 && AR[b][j] == 0);
        assert(s16(L[0]) == 1200);                                  /* e il mix principale e' lo stesso */
        /* gain 0: azzera anche il send */
        atomic_store(&t->send[0][2], 1.0f);
        atomic_store(&t->gain[0], 0.0f);
        tape_reset(t, 500);
        while (tape_fill(t)) { }
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR);
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 4);
        for (int b = 0; b < 4; b++) for (int j = 0; j < 32; j++) assert(AL[b][j] == 0 && AR[b][j] == 0);
        /* rampa: da 0 a 1 sul blocco, senza salti (monotona, parte da 0) */
        atomic_store(&t->gain[0], 1.0f);
        tape_reset(t, 500);
        atomic_store(&t->send[0][2], 0.0f);
        tape_reset(t, 500);                                         /* parte da 0 */
        while (tape_fill(t)) { }
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR);
        atomic_store(&t->send[0][2], 1.0f);
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 4);
        assert(AL[2][0] == 0 && AL[2][16] > 0 && AL[2][16] < L[16] && AL[2][31] > AL[2][16] && AL[2][31] < L[31]);
        /* con EQ attivo il send prende il segnale dopo l'EQ (uguale al mix con volume 1) */
        peq_set_legacy(&t->eq[0], (double)RATE, 6.0, 0.0, 0.0);
        peq_snap(&t->eq[0]);
        atomic_store(&t->send[0][2], 0.5f);
        tape_reset(t, 500);
        while (tape_fill(t)) { }
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR);
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 4);
        for (int j = 0; j < 32; j++) assert(fabsf(AL[2][j] - 0.5f * L[j]) < 1e-6f);
        peq_set_legacy(&t->eq[0], (double)RATE, 0.0, 0.0, 0.0);
        peq_snap(&t->eq[0]);
        for (int b = 0; b < 4; b++) atomic_store(&t->send[0][b], 0.0f);
        atomic_store(&t->gain[0], 1.0f);
        tape_reset(t, 0);
    }

    /* uscita diretta: la traccia 0 va nelle sue porte e non nel mix; send ed EQ restano della traccia */
    {
        static float DL[64], DR[64], AL[1][64], AR[1][64];
        float *ax[2] = { AL[0], AR[0] };
        atomic_store(&t->send[0][0], 0.5f);
        atomic_store(&t->gain[0], 2.0f);
        tape_reset(t, 500);
        while (tape_fill(t)) { }
        memset(AL, 0, sizeof AL); memset(AR, 0, sizeof AR); memset(DL, 0, sizeof DL); memset(DR, 0, sizeof DR);
        t->dir[0] = DL; t->dir[1] = DR;
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, ax, 1);
        assert(s16(DL[0]) == 1200 && s16(DR[0]) == 1200);          /* (100 + 500) * 2 nella porta diretta */
        assert(L[0] == 0 && R[31] == 0);                           /* niente nel mix principale */
        assert(s16(AL[0][0]) == 600);                              /* il send resta quello della traccia */
        t->dir[0] = t->dir[1] = NULL;
        atomic_store(&t->send[0][0], 0.0f);
        tape_reset(t, 500);
        while (tape_fill(t)) { }
        tape_mix_aux(t, L, R, 32, 1.0f, 1.0f, NULL, 0);            /* senza uscita diretta come prima */
        assert(s16(L[0]) == 1200);
        atomic_store(&t->gain[0], 1.0f);
        tape_reset(t, 0);
    }

    /* oltre la fine: silenzio, non errore */
    tape_reset(t, 20000);
    play(t, 64);
    assert(L[0] == 0 && R[63] == 0);
    tape_clear(t, 3);

    /* punto di partenza nel file: la clip suona il tratto scelto */
    one(t, 0, "t_mono.wav", 0, 1000, 2000);
    tape_reset(t, 500);
    play(t, 8);
    assert(s16(L[0]) == 100 + 1000 + 500);

    /* l'inizio e la fine del file non si sfumano */
    one(t, 0, "t_flat.wav", 100, 0, 4000);
    tape_reset(t, 0);
    play(t, 4096);
    assert(L[99] == 0 && s16(L[100]) == 14400 && s16(L[4095]) == 14400);

    /* sfumature sui bordi tagliati: parte da zero e finisce a zero, piena nel mezzo */
    one(t, 0, "t_flat.wav", 100, 500, 1000);
    tape_reset(t, 0);
    play(t, 1200);
    assert(L[99] == 0 && L[100] == 0 && s16(L[100 + TAPE_FADE / 2]) == 7200 && s16(L[100 + TAPE_FADE]) == 14400);
    assert(s16(L[600]) == 14400 && L[1099] == 0 && L[1100] == 0);

    /* Dividi: due clip contigue dello stesso file non hanno sfumature nel giunto (anche con un campione di scarto) */
    tape_clear(t, 0);
    assert(!tape_add_clip(t, 0, "t_flat.wav", 0, 0, 500, RATE));
    assert(!tape_add_clip(t, 0, "t_flat.wav", 501, 501, 499, RATE));
    tape_join(t, 0);
    assert(t->files[t->clips[0][0].file].users == 2);                /* un solo file aperto */
    tape_reset(t, 0);
    play(t, 1000);
    for (int k = TAPE_FADE; k < 1000 - TAPE_FADE; k++) assert(s16(L[k]) == 14400);
    /* due clip NON contigue: c'e' la sfumatura */
    tape_clear(t, 0);
    assert(!tape_add_clip(t, 0, "t_flat.wav", 0, 0, 500, RATE));
    assert(!tape_add_clip(t, 0, "t_flat.wav", 500, 2000, 500, RATE));
    tape_join(t, 0);
    tape_reset(t, 0);
    play(t, 1000);
    assert(L[499] == 0 && L[500] == 0 && s16(L[300]) == 14400);
    tape_clear(t, 0);
    for (int f = 0; f < TAPE_FILES; f++) assert(!t->files[f].path);  /* tutto richiuso */

    /* loop di 1500 fotogrammi: si torna all'inizio al campione */
    one(t, 0, "t_mono.wav", 0, 0, 4000);
    t->loop_start = 500;
    t->loop_end = 2000;
    tape_reset(t, 500);
    play(t, 4000);
    assert(s16(L[0]) == 600 && s16(L[1499]) == 2099 && s16(L[1500]) == 600 && s16(L[3000]) == 600);
    tape_reset(t, 3000);                                            /* oltre la fine del loop: dall'inizio del loop */
    play(t, 4);
    assert(s16(L[0]) == 600);
    t->loop_start = t->loop_end = 0;

    /* volume e muto: rampa nel primo periodo, poi il valore pieno */
    tape_reset(t, 1000);
    atomic_store(&t->gain[0], 0.5f);
    play(t, 64);
    play(t, 64);
    assert(s16(L[0]) == (1164) / 2);
    atomic_store(&t->gain[0], 0.0f);
    play(t, 64);
    play(t, 64);
    assert(L[0] == 0 && L[63] == 0);
    atomic_store(&t->gain[0], 1.0f);

    /* muto deciso a trasporto fermo con il buffer gia' pronto: dal primo campione, senza rampa */
    tape_reset(t, 1000);
    atomic_store(&t->gain[0], 0.0f);
    tape_snap_gains(t);
    play(t, 64);
    assert(L[0] == 0 && L[63] == 0);
    atomic_store(&t->gain[0], 1.0f);

    /* EQ per traccia: con i bassi a +12 dB un segnale continuo esce 3,98 volte piu' forte; le altre tracce no */
    one(t, 0, "t_flat.wav", 0, 0, 4000);
    one(t, 1, "t_flat.wav", 0, 0, 4000);
    atomic_store(&t->gain[0], 0.25f);
    atomic_store(&t->gain[1], 0.0f);
    peq_set_legacy(&t->eq[0], RATE, 12, 0, 0);
    tape_reset(t, 0);                                               /* a fermo: vale dal primo campione */
    assert(!t->eq[0].ramping && !t->eq[0].cur_flat[1] && peq_idle(&t->eq[1]));
    play(t, 3000);
    assert(abs(s16(L[2999]) - (int)lrint(14400 * 0.25 * pow(10, 12 / 20.0))) < 20 && L[2999] == R[2999]);
    /* tornato piatto mentre suona: una rampa e poi di nuovo il segnale esatto */
    tape_reset(t, 0);
    play(t, 1500);
    peq_set_legacy(&t->eq[0], RATE, 0, 0, 0);
    play(t, 1000);
    play(t, 64);
    assert(peq_idle(&t->eq[0]) && s16(L[0]) == 3600);
    /* EQ parametrico (comando peq): piatto = passaggio identico; campana +6 dB a 1 kHz sul seno; eq legacy come prima */
    {
        static float ref[3000];
        make_sine("t_sine.wav", 4000, 1000.0);
        one(t, 0, "t_sine.wav", 0, 0, 4000);
        atomic_store(&t->gain[0], 1.0f);
        atomic_store(&t->gain[1], 0.0f);
        tape_set_peq(t, 0, (double)RATE, NULL, 0);                  /* tutto di fabbrica: piatto */
        tape_reset(t, 0);
        assert(peq_idle(&t->eq[0]));
        play(t, 3000);
        memcpy(ref, L, sizeof ref);
        double p0 = peak_of(ref, 2000, 500);
        assert(fabs(p0 - 8000.0 / 32768) < 1e-3);
        double v[PEQ_NP];
        for (int k = 0; k < PEQ_NP; k++) v[k] = PEQ_DEFAULT[k];
        v[6 + 0] = 0.5; v[6 + 1] = log(1000.0 / 20) / log(1000.0); v[6 + 2] = 0.5 + 6.0 / 30; v[6 + 3] = 0.4;
        tape_set_peq(t, 0, (double)RATE, v, PEQ_NP);                /* banda 2 = campana 1 kHz +6 dB */
        tape_reset(t, 0);
        assert(!peq_idle(&t->eq[0]));
        play(t, 3000);
        double ratio = peak_of(L, 2000, 500) / p0;
        assert(fabs(20 * log10(ratio) - 6.0) < 0.2);
        /* di nuovo piatto: bit per bit come prima */
        tape_set_peq(t, 0, (double)RATE, NULL, 0);
        tape_reset(t, 0);
        play(t, 3000);
        assert(peq_idle(&t->eq[0]));
        for (int k = 0; k < 3000; k++) assert(L[k] == ref[k]);
        /* eq a 3 bande: i medi +6 dB a 1 kHz fanno lo stesso (campana 1 kHz Q 0,7: circa +6 dB) */
        peq_set_legacy(&t->eq[0], RATE, 0, 6, 0);
        tape_reset(t, 0);
        play(t, 3000);
        assert(fabs(20 * log10(peak_of(L, 2000, 500) / p0) - 6.0) < 0.2);
        peq_set_legacy(&t->eq[0], RATE, 0, 0, 0);
        peq_set_legacy(&t->in_eq[0], RATE, 0, 0, 0);
        tape_reset(t, 0);
        play(t, 64);
        atomic_store(&t->gain[1], 1.0f);
        tape_clear(t, 0);
    }

    atomic_store(&t->gain[0], 1.0f);
    atomic_store(&t->gain[1], 1.0f);
    tape_clear(t, 1);
    one(t, 0, "t_mono.wav", 0, 0, 4000);

    /* disco in ritardo: silenzio, contato, e al ritorno dei dati si resta a tempo */
    tape_reset(t, 1000);
    tape_mix(t, L, R, 128, 1.0f, 1.0f);                             /* buffer ancora vuoto */
    assert(L[0] == 0 && atomic_load(&t->underruns) == 128 && t->deficit == 128);
    play(t, 16);
    assert(s16(L[0]) == 1228);                                      /* fotogramma 1128, non 1000 */

    /* partenza in ritardo: si salta avanti */
    tape_reset(t, 1000);
    while (tape_fill(t)) { }
    tape_skip(t, 50);
    play(t, 4);
    assert(s16(L[0]) == 1150);

    /* il buffer si riempie e si ferma */
    tape_reset(t, 0);
    uint32_t total = 0, n;
    while ((n = tape_fill(t))) total += n;
    assert(total == TAPE_RING_FRAMES);
    tape_free(t);
    free(t);

    /* registrazione mono: silenzio iniziale (partenza in ritardo) + ingresso, file riapribile */
    rec_t rec;
    assert(!rec_init(&rec) && !rec_open(&rec, "t_rec.wav", 1, RATE));
    float in[256], other[256];
    for (int k = 0; k < 256; k++) { in[k] = 0.5f; other[k] = 0.9f; }
    rec_push(&rec, NULL, NULL, 100);
    rec_push(&rec, in, other, 256);
    rec_drain(&rec);
    rec_push(&rec, in, other, 256);
    assert(!rec_close(&rec) && rec.frames == 612 && atomic_load(&rec.peak) == 0.5f);   /* in mono il destro non conta */
    tape_file_t f = { 0 };
    uint32_t rate = 0;
    assert(!tape_open_wav("t_rec.wav", RATE, &f, &rate) && f.channels == 1 && f.frames == 612 && rate == RATE);
    int16_t got[2];
    assert(pread(f.fd, got, 2, f.data_off + 99 * 2) == 2 && got[0] == 0);
    assert(pread(f.fd, got, 2, f.data_off + 100 * 2) == 2 && got[0] == 16383);
    close(f.fd);
    /* stereo */
    assert(!rec_open(&rec, "t_rec.wav", 2, RATE));
    rec_push(&rec, in, other, 256);
    assert(!rec_close(&rec) && atomic_load(&rec.peak) == 0.9f);
    assert(!tape_open_wav("t_rec.wav", RATE, &f, NULL) && f.channels == 2 && f.frames == 256);
    close(f.fd);
    free(rec.ring);

    /* picchi: un byte ogni centesimo di secondo */
    make_wav("t_flat.wav", 2, RATE / 2, 14400, RATE, 16, 1);
    assert(!tape_peaks("t_flat.wav", "t_flat.peaks"));
    FILE *p = fopen("t_flat.peaks", "rb");
    int count = 0, c;
    while ((c = fgetc(p)) != EOF) { assert(c == 14400 >> 7); count++; }
    fclose(p);
    assert(count == 50);

    remove("t_mono.wav"); remove("t_stereo.wav"); remove("t_flat.wav"); remove("t_flat.peaks");
    remove("t_rate.wav"); remove("t_bits.wav"); remove("t_rec.wav"); remove("t_sine.wav");
    puts("matape_selftest: ok");
    return 0;
}
