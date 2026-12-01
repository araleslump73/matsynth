/* eq_selftest - prova offline del DSP di eq.h (nessun JACK). Esce con 0 solo se tutto passa.
 *   - risposta in frequenza misurata sul segnale vero (sinusoidi attraverso eq_process), nei punti dove
 *     ogni banda ha il suo guadagno pieno (shelf nei plateau, campana al centro) e agli angoli degli shelf
 *   - impostazioni piatte: uscita identica bit per bit, anche dopo essere state diverse da piatto
 *   - silenzio, impulso, gradino e rumore a fondo scala: nessun NaN/Inf, nessun denormale in uscita
 *   - un cambio durante un suono continuo non produce scatti
 *   - costo: campioni al secondo (indicativo, per confronto con il budget del Pi)
 */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "eq.h"

#define FS 48000.0
#define N 128

static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { fails++; printf("FALLITO: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* Guadagno in dB a regime di una sinusoide a f Hz con le impostazioni date. */
static double gain_db(double low, double mid, double high, double f) {
    eq_t e; eq_init(&e);
    eq_set(&e, FS, low, mid, high);
    const double PI = 3.14159265358979323846;
    float inL[N], inR[N], outL[N], outR[N];
    double ph = 0, w = 2 * PI * f / FS, sum_in = 0, sum_out = 0;
    int periods = (int)(FS / N);                             /* 1 s */
    for (int p = 0; p < periods; p++) {
        for (int i = 0; i < N; i++) { inL[i] = inR[i] = (float)(0.25 * sin(ph)); ph += w; }
        eq_process(&e, inL, inR, outL, outR, N);
        if (p >= periods / 2)                                /* seconda meta': filtro a regime */
            for (int i = 0; i < N; i++) { sum_in += (double)inL[i] * inL[i]; sum_out += (double)outL[i] * outL[i]; }
    }
    return 10.0 * log10(sum_out / sum_in);
}

static int near(double got, double want, double tol, const char *what) {
    int ok = fabs(got - want) <= tol;
    CHECK(ok, "%s: misurato %.2f dB, atteso %.2f +-%.2f", what, got, want, tol);
    return ok;
}

static void test_response(void) {
    double g;
    for (int s = -1; s <= 1; s += 2) {
        double db = 12.0 * s;
        g = gain_db(db, 0, 0, 20);     near(g, db, 0.8, "basso, plateau a 20 Hz");
        g = gain_db(db, 0, 0, 100);    near(g, db / 2, 0.4, "basso, angolo a 100 Hz (meta' del guadagno)");
        g = gain_db(db, 0, 0, 5000);   near(g, 0, 0.5, "basso, lontano a 5 kHz");
        g = gain_db(0, db, 0, 1000);   near(g, db, 0.2, "medio, centro a 1 kHz");
        g = gain_db(0, db, 0, 100);    near(g, 0, 1.5, "medio, 100 Hz quasi neutro");
        g = gain_db(0, 0, db, 8000);   near(g, db / 2, 0.5, "alto, angolo a 8 kHz");
        g = gain_db(0, 0, db, 19000);  near(g, db, 1.2, "alto, plateau a 19 kHz");
        g = gain_db(0, 0, db, 500);    near(g, 0, 0.5, "alto, lontano a 500 Hz");
    }
    g = gain_db(6, -4, 3, 1000);       near(g, -4 + 0.0, 2.0, "tre bande insieme a 1 kHz (campana -4, code degli shelf)");
    g = gain_db(0, 0, 0, 1000);        near(g, 0, 0.0001, "piatto");
    g = gain_db(0.03, -0.04, 0.02, 1000); near(g, 0, 0.0001, "sotto la soglia di piattezza");
}

static void test_flat_bitexact(void) {
    eq_t e; eq_init(&e);
    float inL[N], inR[N], outL[N], outR[N];
    srand(1);
    for (int p = 0; p < 50; p++) {
        for (int i = 0; i < N; i++) { inL[i] = (float)rand() / RAND_MAX * 2 - 1; inR[i] = (float)rand() / RAND_MAX * 2 - 1; }
        eq_process(&e, inL, inR, outL, outR, N);
        CHECK(!memcmp(inL, outL, sizeof inL) && !memcmp(inR, outR, sizeof inR), "piatto: uscita diversa dall'ingresso (periodo %d)", p);
    }
    /* messo a +12 e riportato a piatto: dopo la rampa torna una copia esatta */
    eq_set(&e, FS, 12, 12, 12);
    for (int p = 0; p < 40; p++) { for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)(0.3 * sin(0.05 * (p * N + i))); eq_process(&e, inL, inR, outL, outR, N); }
    eq_set(&e, FS, 0, 0, 0);
    for (int p = 0; p < 6; p++) { for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)(0.3 * sin(0.05 * (p * N + i))); eq_process(&e, inL, inR, outL, outR, N); }
    for (int p = 0; p < 20; p++) {
        for (int i = 0; i < N; i++) { inL[i] = (float)rand() / RAND_MAX - 0.5f; inR[i] = (float)rand() / RAND_MAX - 0.5f; }
        eq_process(&e, inL, inR, outL, outR, N);
        CHECK(!memcmp(inL, outL, sizeof inL) && !memcmp(inR, outR, sizeof inR), "tornato piatto: non e' una copia esatta (periodo %d)", p);
    }
    /* in place (stesso buffer in ingresso e in uscita) */
    float buf[N]; for (int i = 0; i < N; i++) buf[i] = (float)i / N;
    float ref[N]; memcpy(ref, buf, sizeof buf);
    eq_process(&e, buf, buf, buf, buf, N);
    CHECK(!memcmp(ref, buf, sizeof buf), "in place piatto: buffer cambiato");
}

static int bad_float(float x) { return !isfinite(x) || (x != 0 && fabsf(x) < 1.17549435e-38f); }

static void test_finite(void) {
    float inL[N], inR[N], outL[N], outR[N];
    const double sets[][3] = { {12, 12, 12}, {-12, -12, -12}, {12, -12, 12}, {-12, 12, -12}, {5, 0, -7} };
    for (unsigned s = 0; s < sizeof sets / sizeof sets[0]; s++) {
        eq_t e; eq_init(&e);
        eq_set(&e, FS, sets[s][0], sets[s][1], sets[s][2]);
        int bad = 0; float peak = 0;
        for (int p = 0; p < 4000; p++) {
            for (int i = 0; i < N; i++) {
                float x;
                if (p < 300) x = 0;                                     /* silenzio */
                else if (p == 300 && i == 0) x = 1;                     /* impulso */
                else if (p >= 301 && p < 500) x = 0;                    /* coda dell'impulso */
                else if (p < 800) x = 1;                                /* gradino (continua a fondo scala) */
                else if (p < 1200) x = ((p * N + i) & 1) ? 1.0f : -1.0f;/* Nyquist a fondo scala */
                else if (p < 2000) x = (float)rand() / RAND_MAX * 2 - 1;/* rumore a fondo scala */
                else x = 0;                                             /* poi silenzio: le code devono morire senza denormali */
                inL[i] = inR[i] = x;
            }
            eq_process(&e, inL, inR, outL, outR, N);
            for (int i = 0; i < N; i++) { if (bad_float(outL[i]) || bad_float(outR[i])) bad++; if (fabsf(outL[i]) > peak) peak = fabsf(outL[i]); }
        }
        CHECK(!bad, "serie %u: %d campioni NaN/Inf/denormali", s, bad);
        CHECK(peak < 20.0f, "serie %u: picco fuori controllo %.1f", s, peak);
        /* dopo 2000 periodi di silenzio l'uscita e' zero esatto o quasi */
        CHECK(fabsf(outL[N - 1]) < 1e-6f, "serie %u: code non spente (%g)", s, outL[N - 1]);
    }
}

static void test_no_clicks(void) {
    /* sinusoide a 200 Hz: si gira il basso da 0 a +12 e poi l'alto da 0 a -12 in mezzo al suono */
    eq_t e; eq_init(&e);
    const double PI = 3.14159265358979323846;
    float inL[N], inR[N], outL[N], outR[N], last = 0;
    double ph = 0, w = 2 * PI * 200 / FS, maxjump = 0, maxjump_ref = 0;
    for (int p = 0; p < 600; p++) {
        if (p == 200) eq_set(&e, FS, 12, 0, 0);
        if (p == 400) eq_set(&e, FS, 12, 0, -12);
        for (int i = 0; i < N; i++) { inL[i] = inR[i] = (float)(0.25 * sin(ph)); ph += w; }
        eq_process(&e, inL, inR, outL, outR, N);
        for (int i = 0; i < N; i++) {
            double j = fabs((double)outL[i] - last); last = outL[i];
            if (p > 5 && j > maxjump) maxjump = j;
        }
    }
    maxjump_ref = 0.25 * 2 * PI * 200 / FS * 4;                   /* pendenza massima della sinusoide, con +12 dB (x4) */
    CHECK(maxjump < maxjump_ref * 1.5, "scatto durante il cambio: salto %.4f contro %.4f attesi al massimo", maxjump, maxjump_ref);
}

static void bench(void) {
    eq_t e; eq_init(&e);
    eq_set(&e, FS, 6, -3, 4);
    float inL[N], inR[N], outL[N], outR[N];
    for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)sin(0.1 * i) * 0.5f;
    for (int p = 0; p < 50; p++) eq_process(&e, inL, inR, outL, outR, N);
    clock_t t0 = clock();
    const int loops = 200000;
    for (int p = 0; p < loops; p++) { inL[0] = (float)p * 1e-7f; eq_process(&e, inL, inR, outL, outR, N); }
    double sec = (double)(clock() - t0) / CLOCKS_PER_SEC;
    double realtime = (double)loops * N / FS;                      /* secondi di audio elaborati */
    printf("costo: %.3f s di CPU per %.1f s di audio stereo con tre bande attive = %.2f%% di un core (qui, non sul Pi)\n",
           sec, realtime, 100.0 * sec / realtime);
}

int main(void) {
    eq_set_ftz();                                                /* come fa mateq nel thread audio */
    test_response();
    test_flat_bitexact();
    test_finite();
    test_no_clicks();
    bench();
    if (fails) { printf("%d controlli falliti\n", fails); return 1; }
    printf("eq_selftest: tutto ok\n");
    return 0;
}
