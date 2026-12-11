/* master_selftest - prova offline di master.h (nessun JACK). Esce con 0 solo se tutto passa. */
#include <math.h>
#include <stdio.h>

#include "master.h"

static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { fails++; printf("FALLITO: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

#define FS 48000.0
#define N 256

static float L[N], R[N], oL[N], oR[N];

static void sine(float amp, int start) {
    for (int k = 0; k < N; k++) {
        L[k] = amp * (float)sin(2 * M_PI * 440.0 * (start + k) / FS);
        R[k] = 0.5f * L[k];
    }
}

static float maxabs(const float *x) { float m = 0; for (int k = 0; k < N; k++) if (fabsf(x[k]) > m) m = fabsf(x[k]); return m; }

int main(void) {
    master_t m;
    float pl, pr, gr;
    const float ceil = (float)pow(10.0, MASTER_CEIL_DB / 20.0);

    /* 0 dB, segnale basso: passa uguale e il limitatore non lavora */
    master_init(&m, FS);
    master_set(&m, 0.0, 1);
    sine(0.3f, 0);
    master_process(&m, L, R, oL, oR, N);
    CHECK(fabsf(maxabs(oL) - maxabs(L)) < 1e-4f && fabsf(maxabs(oR) - maxabs(R)) < 1e-4f, "0 dB deve lasciare il segnale uguale");
    master_read(&m, &pl, &pr, &gr);
    CHECK(gr == 1.0f && fabsf(pl - maxabs(L)) < 1e-4f, "misure a 0 dB sbagliate: picco %f gr %f", pl, gr);
    master_read(&m, &pl, &pr, &gr);
    CHECK(pl == 0.0f && pr == 0.0f && gr == 1.0f, "la lettura deve azzerare le misure");

    /* +12 dB su un segnale forte: col limitatore l'uscita non supera mai la soglia */
    master_init(&m, FS);
    master_set(&m, 12.0, 1);
    m.gain = master_db_to_lin(12.0);              /* gia' a regime, senza rampa */
    float over = 0;
    for (int b = 0; b < 200; b++) {
        sine(0.9f, b * N);
        master_process(&m, L, R, oL, oR, N);
        float x = maxabs(oL);
        if (x > over) over = x;
    }
    CHECK(over <= ceil + 1e-6f, "il limitatore lascia passare %f oltre la soglia %f", over, ceil);
    CHECK(over > ceil * 0.9f, "il limitatore schiaccia troppo: %f", over);
    master_read(&m, &pl, &pr, &gr);
    CHECK(gr < 0.5f, "con +12 dB su 0.9 il limitatore deve lavorare (gr %f)", gr);
    CHECK(fabsf(maxabs(oR) / maxabs(oL) - 0.5f) < 0.02f, "stereo collegato: il rapporto L/R deve restare 0.5");

    /* senza limitatore il guadagno passa tutto (poi taglia la scheda) */
    master_init(&m, FS);
    master_set(&m, 6.0, 0);
    m.gain = master_db_to_lin(6.0);
    sine(0.9f, 0);
    master_process(&m, L, R, oL, oR, N);
    CHECK(maxabs(oL) > 1.7f, "senza limitatore +6 dB deve raddoppiare (%f)", maxabs(oL));

    /* dopo un picco il guadagno risale: un segnale basso torna quasi intero in meno di mezzo secondo */
    master_init(&m, FS);
    master_set(&m, 0.0, 1);
    sine(4.0f, 0);
    master_process(&m, L, R, oL, oR, N);
    for (int b = 0; b < 100; b++) { sine(0.2f, b * N); master_process(&m, L, R, oL, oR, N); }
    CHECK(maxabs(oL) > 0.19f, "rilascio troppo lento: %f", maxabs(oL));

    /* rampa: il cambio di volume non salta di colpo */
    master_init(&m, FS);
    master_set(&m, -60.0, 1);
    for (int k = 0; k < N; k++) { L[k] = R[k] = 0.5f; }
    master_process(&m, L, R, oL, oR, N);
    CHECK(oL[0] > 0.49f && oL[N - 1] < oL[0], "la rampa verso il muto deve partire dal valore di prima");
    for (int b = 0; b < 400; b++) master_process(&m, L, R, oL, oR, N);
    CHECK(maxabs(oL) < 1e-3f, "-60 dB deve diventare muto (%f)", maxabs(oL));

    /* NaN a monte: zero in uscita */
    master_init(&m, FS);
    for (int k = 0; k < N; k++) { L[k] = NAN; R[k] = 0.1f; }
    master_process(&m, L, R, oL, oR, N);
    CHECK(oL[0] == 0.0f && oL[N - 1] == 0.0f && fabsf(oR[0] - 0.1f) < 1e-4f, "NaN non fermato");

    CHECK(master_db_to_lin(99) == master_db_to_lin(MASTER_DB_MAX), "il massimo va limitato");

    if (fails) { printf("master_selftest: %d prove fallite\n", fails); return 1; }
    printf("master_selftest: tutto ok\n");
    return 0;
}
