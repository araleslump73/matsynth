/* rev_selftest - prova offline del DSP di rev.h (nessun JACK). Esce con 0 solo se tutto passa.
 *   - mix 0: uscita identica bit per bit (anche dopo essere stato acceso), in place compreso
 *   - risposta all'impulso: coda che decade, piu' lunga con decay alto, piu' scura con damp alto, canali diversi
 *   - livello: con rumore a mix 1 la coda ha un'energia dello stesso ordine dell'ingresso
 *   - NaN/Inf/denormali: silenzio, impulso, gradino, Nyquist e rumore a fondo scala, poi code che muoiono
 *   - un cambio di mix durante un suono continuo non produce scatti
 *   - pre-delay: la coda parte dopo il ritardo scelto, il diretto non cala sotto il 70%, nessuno scatto
 *   - 44.1 e 48 kHz, costo in CPU (indicativo)
 */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "rev.h"

#define N 128
static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { fails++; printf("FALLITO: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

static double frand(void) { return (double)rand() / RAND_MAX * 2 - 1; }

/* Risposta all'impulso: energia in [t0, t1) secondi, e quanta ne passa da un passa-alto semplice (brillantezza). */
static void impulse(rev_t *r, double fs, double secs, double *energy, int nwin, double *bright, float *firstL, float *firstR) {
    float inL[N], inR[N], oL[N], oR[N];
    int periods = (int)(secs * fs / N);
    double hp = 0, prev = 0;
    for (int w = 0; w < nwin; w++) { energy[w] = 0; if (bright) bright[w] = 0; }
    for (int p = 0; p < periods; p++) {
        for (int i = 0; i < N; i++) inL[i] = inR[i] = (p == 0 && i == 0) ? 1.0f : 0.0f;
        rev_process(r, inL, inR, oL, oR, N);
        if (p == 0 && firstL) { memcpy(firstL, oL, sizeof oL); memcpy(firstR, oR, sizeof oR); }
        int w = (int)((double)p * nwin / periods);
        for (int i = 0; i < N; i++) {
            energy[w] += (double)oL[i] * oL[i];
            hp = oL[i] - prev; prev = oL[i];
            if (bright) bright[w] += hp * hp;
        }
    }
}

static void test_bypass(void) {
    rev_t r;
    CHECK(rev_init(&r, 48000, 0, 0.5, 0.5, 0) == 0, "init");
    float inL[N], inR[N], oL[N], oR[N];
    srand(1);
    for (int p = 0; p < 50; p++) {
        for (int i = 0; i < N; i++) { inL[i] = (float)frand(); inR[i] = (float)frand(); }
        rev_process(&r, inL, inR, oL, oR, N);
        CHECK(!memcmp(inL, oL, sizeof inL) && !memcmp(inR, oR, sizeof inR), "mix 0: uscita diversa dall'ingresso (periodo %d)", p);
    }
    rev_set(&r, 0.8, 0.9, 0.2, 0);
    for (int p = 0; p < 100; p++) { for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)(0.3 * sin(0.05 * (p * N + i))); rev_process(&r, inL, inR, oL, oR, N); }
    rev_set(&r, 0, 0.9, 0.2, 0);
    for (int p = 0; p < 4; p++) { for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)frand() * 0.3f; rev_process(&r, inL, inR, oL, oR, N); }
    for (int p = 0; p < 20; p++) {
        for (int i = 0; i < N; i++) { inL[i] = (float)frand(); inR[i] = (float)frand(); }
        rev_process(&r, inL, inR, oL, oR, N);
        CHECK(!memcmp(inL, oL, sizeof inL) && !memcmp(inR, oR, sizeof inR), "riportato a 0: non e' una copia esatta (periodo %d)", p);
    }
    /* riacceso: nessun residuo della coda di prima (la memoria e' stata azzerata) */
    rev_set(&r, 1, 0.5, 0.5, 0);
    for (int i = 0; i < N; i++) inL[i] = inR[i] = 0;
    rev_process(&r, inL, inR, oL, oR, N);
    int nz = 0; for (int i = 0; i < N; i++) if (oL[i] != 0 || oR[i] != 0) nz++;
    CHECK(nz == 0, "riacceso dopo lo 0: %d campioni non nulli con ingresso muto", nz);
    float buf[N]; for (int i = 0; i < N; i++) buf[i] = (float)i / N;
    rev_t q; rev_init(&q, 48000, 0, 0.5, 0.5, 0);
    float ref[N]; memcpy(ref, buf, sizeof buf);
    rev_process(&q, buf, buf, buf, buf, N);
    CHECK(!memcmp(ref, buf, sizeof buf), "in place a mix 0: buffer cambiato");
    rev_free(&q); rev_free(&r);
}

static void test_tail(double fs) {
    enum { W = 10 };
    double e[W], b[W];
    float fL[N], fR[N];
    rev_t r;
    rev_init(&r, fs, 1.0, 0.5, 0.5, 0);
    impulse(&r, fs, 4.0, e, W, b, fL, fR);
    CHECK(e[0] > 0, "%.0f Hz: nessuna coda", fs);
    CHECK(e[W - 1] < e[1] * 0.05, "%.0f Hz: la coda non decade (%.3g contro %.3g)", fs, e[W - 1], e[1]);
    int diff = 0; for (int i = 0; i < N; i++) if (fabsf(fL[i] - fR[i]) > 1e-9f) diff++;
    rev_free(&r);

    /* canali diversi: dopo il primo periodo L e R non coincidono (spread stereo) */
    rev_init(&r, fs, 1.0, 0.5, 0.5, 0);
    float inL[N], inR[N], oL[N], oR[N];
    for (int p = 0; p < 60; p++) { for (int i = 0; i < N; i++) inL[i] = inR[i] = (p == 0 && i == 0) ? 1.0f : 0.0f; rev_process(&r, inL, inR, oL, oR, N); }
    diff = 0; for (int i = 0; i < N; i++) if (fabsf(oL[i] - oR[i]) > 1e-9f) diff++;
    CHECK(diff > N / 4, "%.0f Hz: canali quasi uguali (%d campioni diversi)", fs, diff);
    rev_free(&r);

    /* decay alto = coda piu' lunga; damp alto = coda piu' scura */
    double lo[W], hi[W], dk[W], bl[W], bd[W];
    rev_init(&r, fs, 1.0, 0.1, 0.5, 0); impulse(&r, fs, 4.0, lo, W, NULL, NULL, NULL); rev_free(&r);
    rev_init(&r, fs, 1.0, 0.9, 0.5, 0); impulse(&r, fs, 4.0, hi, W, NULL, NULL, NULL); rev_free(&r);
    CHECK(hi[5] > lo[5] * 3, "%.0f Hz: decay 0.9 non piu' lungo di 0.1 (%.3g contro %.3g)", fs, hi[5], lo[5]);
    rev_init(&r, fs, 1.0, 0.5, 0.0, 0); impulse(&r, fs, 2.0, dk, W, bl, NULL, NULL); rev_free(&r);
    rev_init(&r, fs, 1.0, 0.5, 1.0, 0); impulse(&r, fs, 2.0, dk, W, bd, NULL, NULL); rev_free(&r);
    CHECK(bd[3] < bl[3] * 0.7, "%.0f Hz: damp 1 non piu' scuro di damp 0 (alti %.3g contro %.3g)", fs, bd[3], bl[3]);
}

static void test_level(void) {
    rev_t r;
    rev_init(&r, 48000, 1.0, 0.5, 0.5, 0);
    float inL[N], inR[N], oL[N], oR[N];
    double ein = 0, eout = 0;
    srand(2);
    for (int p = 0; p < 1500; p++) {
        for (int i = 0; i < N; i++) { inL[i] = (float)(0.25 * frand()); inR[i] = (float)(0.25 * frand()); }
        rev_process(&r, inL, inR, oL, oR, N);
        if (p >= 500) for (int i = 0; i < N; i++) { ein += (double)inL[i] * inL[i]; eout += (double)oL[i] * oL[i]; }
    }
    double db = 10 * log10(eout / ein);
    printf("livello: rumore a mix 1 -> %.1f dB rispetto all'ingresso\n", db);
    CHECK(db > -9 && db < 6, "livello della coda a mix 1 fuori misura: %.1f dB", db);
    rev_free(&r);
}

static int bad_float(float x) { return !isfinite(x) || (x != 0 && fabsf(x) < 1.17549435e-38f); }

static void test_finite(void) {
    const double sets[][3] = { {1, 1, 0}, {1, 1, 1}, {1, 0, 0}, {0.5, 0.5, 0.5} };
    float inL[N], inR[N], oL[N], oR[N];
    for (unsigned s = 0; s < sizeof sets / sizeof sets[0]; s++) {
        rev_t r; rev_init(&r, 48000, sets[s][0], sets[s][1], sets[s][2], 0);
        int bad = 0; float peak = 0;
        for (int p = 0; p < 6000; p++) {
            for (int i = 0; i < N; i++) {
                float x;
                if (p < 100) x = 0;
                else if (p == 100 && i == 0) x = 1;
                else if (p < 300) x = 0;
                else if (p < 500) x = 1;
                else if (p < 800) x = ((p * N + i) & 1) ? 1.0f : -1.0f;
                else if (p < 1500) x = (float)frand();
                else x = 0;
                inL[i] = x; inR[i] = -x;
            }
            rev_process(&r, inL, inR, oL, oR, N);
            for (int i = 0; i < N; i++) { if (bad_float(oL[i]) || bad_float(oR[i])) bad++; if (fabsf(oL[i]) > peak) peak = fabsf(oL[i]); }
        }
        CHECK(!bad, "serie %u: %d campioni NaN/Inf/denormali", s, bad);
        CHECK(peak < 12.0f, "serie %u: picco fuori controllo %.1f", s, peak);
        CHECK(fabsf(oL[N - 1]) < 1e-5f, "serie %u: coda non spenta dopo il silenzio (%g)", s, oL[N - 1]);
        rev_free(&r);
    }
}

static void test_no_clicks(void) {
    /* sinusoide a 200 Hz: mix da 0 a 100% e di nuovo a 0 in mezzo al suono. Il salto massimo fra campioni
     * durante i due cambi non deve superare quello del suono a regime (a mix 1 con la coda) di piu' del 20%. */
    rev_t r; rev_init(&r, 48000, 0, 0.5, 0.5, 0);
    float inL[N], inR[N], oL[N], oR[N];
    double ph = 0, w = 2 * 3.14159265358979323846 * 200 / 48000.0, prev = 0, steady = 0, change = 0;
    for (int p = 0; p < 600; p++) {
        if (p == 200) rev_set(&r, 1.0, 0.5, 0.5, 0);
        if (p == 400) rev_set(&r, 0.0, 0.5, 0.5, 0);
        for (int i = 0; i < N; i++) { inL[i] = inR[i] = (float)(0.25 * sin(ph)); ph += w; }
        rev_process(&r, inL, inR, oL, oR, N);
        for (int i = 0; i < N; i++) {
            double j = fabs(oL[i] - prev); prev = oL[i];
            if (p == 0) continue;
            if (p >= 300 && p < 400) { if (j > steady) steady = j; }
            if (p == 200 || p == 201 || p == 400 || p == 401 || p == 402) { if (j > change) change = j; }
        }
    }
    CHECK(change < steady * 1.2, "scatto durante il cambio di mix: salto %.4f contro %.4f a regime", change, steady);
    rev_free(&r);
}

/* Primo campione (dopo il diretto) in cui la coda e' udibile, con pre-delay `pre`. */
static int first_wet(double fs, double pre) {
    rev_t r; rev_init(&r, fs, 1.0, 0.5, 0.5, pre);
    float inL[N], inR[N], oL[N], oR[N];
    int found = -1;
    for (int p = 0; p < 200 && found < 0; p++) {
        for (int i = 0; i < N; i++) inL[i] = inR[i] = (p == 0 && i == 0) ? 1.0f : 0.0f;
        rev_process(&r, inL, inR, oL, oR, N);
        for (int i = (p == 0 ? 1 : 0); i < N; i++) if (fabsf(oL[i]) > 1e-7f) { found = p * N + i; break; }
    }
    rev_free(&r);
    return found;
}

static void test_predelay(void) {
    for (int k = 0; k < 2; k++) {
        double fs = k ? 44100 : 48000;
        int a = first_wet(fs, 0), b = first_wet(fs, 0.5), c = first_wet(fs, 1.0);
        printf("pre-delay a %.0f Hz: primo campione della coda a %d / %d / %d (pre 0 / 50 / 100 ms)\n", fs, a, b, c);
        CHECK(a > 0 && b > 0 && c > 0, "%.0f Hz: nessuna coda", fs);
        CHECK(abs((b - a) - (int)(0.05 * fs)) <= 3, "%.0f Hz: 50 ms attesi, misurati %d campioni", fs, b - a);
        CHECK(abs((c - a) - (int)(0.1 * fs)) <= 3, "%.0f Hz: 100 ms attesi, misurati %d campioni", fs, c - a);
    }
    /* il diretto non e' toccato dal pre-delay e resta quasi pieno: a mix 1 cala al massimo del 30% */
    rev_t r; rev_init(&r, 48000, 1.0, 0.5, 0.5, 1.0);
    float inL[N], inR[N], oL[N], oR[N];
    for (int p = 0; p < 4; p++) {
        for (int i = 0; i < N; i++) inL[i] = inR[i] = (p == 2 && i == 0) ? 1.0f : 0.0f;   /* dopo la rampa del mix */
        rev_process(&r, inL, inR, oL, oR, N);
        if (p == 2) CHECK(fabsf(oL[0] - 0.7f) < 0.01f, "diretto a mix 1: %.3f invece di 0.7", oL[0]);
    }
    rev_free(&r);
    /* cambio di pre-delay durante un suono continuo: nessuno scatto oltre la pendenza del suono stesso */
    rev_init(&r, 48000, 1.0, 0.5, 0.5, 0.0);
    double ph = 0, w = 2 * 3.14159265358979323846 * 200 / 48000.0, prev = 0, steady = 0, change = 0;
    for (int p = 0; p < 500; p++) {
        if (p == 250) rev_set(&r, 1.0, 0.5, 0.5, 1.0);
        for (int i = 0; i < N; i++) { inL[i] = inR[i] = (float)(0.25 * sin(ph)); ph += w; }
        rev_process(&r, inL, inR, oL, oR, N);
        for (int i = 0; i < N; i++) {
            double j = fabs(oL[i] - prev); prev = oL[i];
            if (p >= 150 && p < 250 && j > steady) steady = j;
            if (p >= 250 && p < 500 && j > change) change = j;
        }
    }
    /* uno spostamento istantaneo darebbe un salto di circa 12 volte quello a regime; con la rampa resta sotto le 2 */
    CHECK(change < steady * 4, "scatto durante il cambio di pre-delay: salto %.4f contro %.4f a regime", change, steady);
    rev_free(&r);
}

static void bench(void) {
    rev_t r; rev_init(&r, 48000, 0.2, 0.5, 0.5, 0);
    float inL[N], inR[N], oL[N], oR[N];
    for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)sin(0.1 * i) * 0.5f;
    for (int p = 0; p < 50; p++) rev_process(&r, inL, inR, oL, oR, N);
    clock_t t0 = clock();
    const int loops = 100000;
    for (int p = 0; p < loops; p++) { inL[0] = (float)p * 1e-7f; rev_process(&r, inL, inR, oL, oR, N); }
    double sec = (double)(clock() - t0) / CLOCKS_PER_SEC;
    double realtime = (double)loops * N / 48000.0;
    printf("costo: %.3f s di CPU per %.1f s di audio stereo = %.2f%% di un core (qui, non sul Pi)\n", sec, realtime, 100.0 * sec / realtime);
    rev_free(&r);
}

/* lowcut: un basso a 40 Hz nella coda cala molto con il taglio alto, un tono a 2 kHz no */
static double tone_rms(double hz, double lowcut) {
    rev_t r; rev_init(&r, 48000, 1.0, 0.5, 0.5, 0);
    rev_set_lowcut(&r, lowcut);
    float inL[N], inR[N], oL[N], oR[N];
    double acc = 0; long cnt = 0;
    for (int p = 0; p < 400; p++) {
        for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)(0.3 * sin(6.283185307179586 * hz * (double)(p * N + i) / 48000.0));
        rev_process(&r, inL, inR, oL, oR, N);
        if (p >= 200) for (int i = 0; i < N; i++) { double d = (double)oL[i] - (double)inL[i]; acc += d * d; cnt++; }   /* solo la parte aggiunta: la coda */
    }
    rev_free(&r);
    return sqrt(acc / (double)cnt);
}

static void test_lowcut(void) {
    double b0 = tone_rms(40, 0.0), b1 = tone_rms(40, 1.0), h0 = tone_rms(2000, 0.0), h1 = tone_rms(2000, 1.0);
    printf("lowcut: coda a 40 Hz %.4f -> %.4f, a 2 kHz %.4f -> %.4f (taglio 20 -> 500 Hz)\n", b0, b1, h0, h1);
    CHECK(b1 < b0 * 0.3, "lowcut: il basso non cala (%.4f contro %.4f)", b1, b0);
    CHECK(h1 > h0 * 0.8, "lowcut: anche gli acuti calano (%.4f contro %.4f)", h1, h0);
}

/* send (wet_only): mix 0 = silenzio, niente diretto; con mix > 0 solo coda, e la coda e' uguale a quella dell'insert */
static void test_wet_only(void) {
    rev_t a, b;
    rev_init(&a, 48000, 0.0, 0.5, 0.5, 0);
    rev_init(&b, 48000, 0.6, 0.5, 0.5, 0);
    rev_set_wet_only(&a, 1);
    float inL[N], inR[N], oL[N], oR[N], pL[N], pR[N];
    for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)frand();
    rev_process(&a, inL, inR, oL, oR, N);
    int zero = 1;
    for (int i = 0; i < N; i++) if (oL[i] != 0.0f || oR[i] != 0.0f) zero = 0;
    CHECK(zero, "wet_only a mix 0: l'uscita non e' silenzio");
    rev_set(&a, 0.6, 0.5, 0.5, 0);
    rev_set_wet_only(&b, 0);
    a.cur_mix = 0.6f;                                    /* niente rampa: confronto diretto */
    b.cur_mix = 0.6f;
    double dry_err = 0, tail_err = 0;
    for (int p = 0; p < 50; p++) {
        for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)(0.3 * frand());
        rev_process(&a, inL, inR, oL, oR, N);
        rev_process(&b, inL, inR, pL, pR, N);
        for (int i = 0; i < N; i++) {
            double dry = 1.0 - REV_DRY_DROP * 0.6;
            tail_err += fabs((double)oL[i] - ((double)pL[i] - dry * inL[i]));   /* insert = dry*in + coda */
            dry_err += fabs((double)oR[i] - ((double)pR[i] - dry * inR[i]));
        }
    }
    printf("wet_only: scarto dalla coda dell'insert %.2e / %.2e\n", tail_err, dry_err);
    CHECK(tail_err < 1e-2 && dry_err < 1e-2, "wet_only: la coda non coincide con quella dell'insert");
    rev_free(&a); rev_free(&b);
}

int main(void) {
    rev_set_ftz();
    test_wet_only();
    test_lowcut();
    test_bypass();
    test_tail(48000);
    test_tail(44100);
    test_level();
    test_finite();
    test_no_clicks();
    test_predelay();
    bench();
    if (fails) { printf("%d controlli falliti\n", fails); return 1; }
    printf("rev_selftest: tutto ok\n");
    return 0;
}
