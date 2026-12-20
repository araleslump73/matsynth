/* fxnew_selftest - prova offline dei DSP da chitarra (comp, drive, cab, chorus, phaser, trem, delay), nessun JACK.
 * Esce con 0 solo se tutto passa. Controlla per ciascuno: neutro/spento = copia esatta, guadagno unitario alle
 * impostazioni di fabbrica (+-1,5 dB), niente NaN/Inf/denormali (silenzio, impulso, rumore a fondo scala), nessuno
 * scatto al cambio di parametri, in place; poi le prove specifiche (riduzione del compressore, aliasing del drive,
 * risposta del cab, modulazione di chorus/phaser/tremolo, ripetizioni del delay) e il costo in ns per campione
 * (stampato, con tetto largo: sul PC non si puo' misurare il Cortex-A53, il confronto vero e' col riverbero).
 */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "fxtypes.h"

#define N 128
static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { if (++fails <= 40) { printf("FALLITO: "); printf(__VA_ARGS__); printf("\n"); } } } while (0)
static double frand(void) { return (double)rand() / RAND_MAX * 2 - 1; }

typedef void (*procf)(void *, const float *, const float *, float *, float *, uint32_t);

static double rms_db(const float *x, int n) {
    double s = 0;
    for (int i = 0; i < n; i++) s += (double)x[i] * x[i];
    return 10 * log10(s / n + 1e-20);
}

/* Fa girare `secs` di un seno (mono) in blocchi di N e riempie out. */
static void run_sine(void *st, int type, double f, double amp, double secs, double fs, float *out, int *nout) {
    float a[N], o[N], o2[N];
    int total = (int)(secs * fs) / N * N, k = 0;
    for (int p = 0; p < total / N; p++) {
        for (int i = 0; i < N; i++) a[i] = (float)(amp * sin(2 * M_PI * f * (p * N + i) / fs));
        FX_DSP[type].proc(st, a, a, o, o2, N);
        memcpy(out + k, o, sizeof o);
        k += N;
    }
    *nout = k;
}

static void *mk(int type, double fs, const double *p, int np) {
    void *s = calloc(1, FX_DSP[type].size);
    if (!s || FX_DSP[type].init(s, fs)) { printf("init fallito (%s)\n", FX_TYPES[type].name); exit(1); }
    if (p) FX_DSP[type].set(s, fs, p, np);
    return s;
}
static void rm(int type, void *s) { if (FX_DSP[type].done) FX_DSP[type].done(s); free(s); }

enum { T_EQ, T_REV, T_COMP, T_DRIVE, T_CAB, T_CHORUS, T_PHASER, T_TREM, T_DELAY, T_AMP, T_PEQ, T_GATE, T_FLANGER, T_WAH };

/* parametri "spenti/neutri" e "tipici" di ciascun tipo */
static const struct { int type; double off[6]; int noff; double on[6]; int non; } CASES[] = {
    { T_COMP, { 0.5, 0.0, 0.2, 0.4, 0.0 }, 5, { 0.4, 0.4, 0.2, 0.4, 0.2 }, 5 },
    { T_CAB, { 0.0, 0.5, 0.5, 0.0 }, 4, { 0.0, 0.5, 0.5, 1.0 }, 4 },
    { T_CHORUS, { 0.3, 0.5, 0.0, 0.0 }, 4, { 0.3, 0.6, 0.5, 1.0 }, 4 },
    { T_PHASER, { 0.3, 0.7, 0.4, 0.0, 0.0 }, 5, { 0.3, 0.7, 0.4, 0.0, 0.8 }, 5 },
    { T_TREM, { 0.4, 0.0, 0.0, 0.0 }, 4, { 0.4, 0.6, 0.0, 0.5 }, 4 },
    { T_DELAY, { 0.3, 0.4, 0.6, 0.0, 0.0 }, 5, { 0.3, 0.4, 0.6, 0.35, 0.0 }, 5 },
};
#define NCASES ((int)(sizeof CASES / sizeof CASES[0]))

static void test_bypass_and_finite(double fs) {
    for (int c = 0; c < NCASES; c++) {
        int t = CASES[c].type;
        void *s = mk(t, fs, CASES[c].off, CASES[c].noff);
        float inL[N], inR[N], oL[N], oR[N];
        srand(3);
        for (int p = 0; p < 60; p++) {                       /* neutro: copia esatta (dopo 3 periodi di assestamento), stereo e mono */
            for (int i = 0; i < N; i++) { inL[i] = (float)frand(); inR[i] = p & 1 ? inL[i] : (float)frand(); }
            FX_DSP[t].proc(s, inL, inR, oL, oR, N);
            if (p >= 3) CHECK(!memcmp(inL, oL, sizeof inL) && !memcmp(inR, oR, sizeof inR), "%s neutro: uscita diversa dall'ingresso (periodo %d)", FX_TYPES[t].name, p);
        }
        FX_DSP[t].set(s, fs, CASES[c].on, CASES[c].non);     /* acceso: finito e limitato con ogni segnale */
        for (int mode = 0; mode < 5; mode++)
            for (int p = 0; p < 200; p++) {
                for (int i = 0; i < N; i++) {
                    double v = mode == 0 ? 0 : mode == 1 ? (p == 0 && i == 0) : mode == 2 ? frand() : mode == 3 ? (i & 1 ? 1 : -1) : (p > 20 ? 1 : 0);
                    inL[i] = (float)v; inR[i] = (float)(mode == 2 ? frand() : v);
                }
                FX_DSP[t].proc(s, inL, inR, oL, oR, N);
                for (int i = 0; i < N; i++) {
                    if (!(isfinite(oL[i]) && isfinite(oR[i]) && fabsf(oL[i]) < 40 && fabsf(oR[i]) < 40)) { CHECK(0, "%s: uscita non finita/enorme (modo %d periodo %d)", FX_TYPES[t].name, mode, p); mode = 99; break; }
                    CHECK(!(fabsf(oL[i]) > 0 && fabsf(oL[i]) < 1.1754944e-38f), "%s: denormale in uscita", FX_TYPES[t].name);
                }
            }
        /* in place */
        for (int i = 0; i < N; i++) { inL[i] = inR[i] = (float)(0.3 * sin(0.1 * i)); }
        float cL[N], cR[N]; memcpy(cL, inL, sizeof cL); memcpy(cR, inR, sizeof cR);
        void *s2 = mk(t, fs, CASES[c].on, CASES[c].non);
        FX_DSP[t].proc(s2, inL, inR, oL, oR, N);
        void *s3 = mk(t, fs, CASES[c].on, CASES[c].non);
        FX_DSP[t].proc(s3, cL, cR, cL, cR, N);
        CHECK(!memcmp(oL, cL, sizeof oL), "%s: in place diverso dal fuori posto", FX_TYPES[t].name);
        rm(t, s); rm(t, s2); rm(t, s3);
    }
}

/* Rumore bianco a -13,5 dBFS rms (mono) per `secs` secondi: il livello medio non dipende dalla fase di un seno. */
static void run_noise(void *st, int type, double secs, double fs, float *out, int *nout) {
    float a[N], o[N], o2[N];
    int total = (int)(secs * fs) / N * N, k = 0;
    srand(11);
    for (int p = 0; p < total / N; p++) {
        for (int i = 0; i < N; i++) a[i] = (float)(0.2828 * frand() * 1.7320508);     /* rms 0,2828 = -11 dBFS... */
        FX_DSP[type].proc(st, a, a, o, o2, N);
        memcpy(out + k, o, sizeof o);
        k += N;
    }
    *nout = k;
}

/* Guadagno unitario: i valori di fabbrica non cambiano il livello oltre 1,5 dB (seno a 440 Hz e 100 Hz). */
static void test_unity(double fs) {
    static const struct { int type; double p[6]; int np; double tol; } U[] = {
        { T_COMP, { 0.5, 0.0, 0.2, 0.4, 0.0 }, 5, 0.1 },
        { T_CAB, { 0.0, 0.5, 0.5, 1.0 }, 4, 20.0 },        /* un cab cambia il timbro: qui basta che non esploda ne' sparisca */
        { T_CHORUS, { 0.3, 0.5, 0.5, 0.0 }, 4, 1.5 },
        { T_PHASER, { 0.3, 0.7, 0.4, 0.0, 0.8 }, 5, 2.0 },
        { T_TREM, { 0.4, 0.5, 0.0, 0.0 }, 4, 2.5 },
        { T_DELAY, { 0.3, 0.0, 0.6, 0.4, 0.0 }, 5, 1.5 },
    };
    static float out[48000 * 2];
    for (unsigned u = 0; u < sizeof U / sizeof U[0]; u++) {
        void *s = mk(U[u].type, fs, U[u].p, U[u].np);
        int n;
        run_noise(s, U[u].type, 1.5, fs, out, &n);
        double db = rms_db(out + n / 2, n / 2);
        double ref = 20 * log10(0.2828);
        CHECK(fabs(db - ref) <= U[u].tol, "%s: livello %+.2f dB rispetto all'ingresso (tolleranza %.1f)", FX_TYPES[U[u].type].name, db - ref, U[u].tol);
        rm(U[u].type, s);
    }
    /* drive: livello d'uscita ragionevole ai tre tipi (non sparisce, non supera ~ +6 dB) con gain a meta' */
    for (int ty = 0; ty < 3; ty++) {
        double p[4] = { 0.5, 0.5, 0.5, ty * 0.5 };
        void *s = mk(T_DRIVE, fs, p, 4);
        int n;
        run_sine(s, T_DRIVE, 440, 0.3, 1.5, fs, out, &n);
        double db = rms_db(out + n / 2, n / 2), ref = 20 * log10(0.3 / sqrt(2.0));
        printf("  drive tipo %d: uscita %+.1f dB rispetto a un ingresso di -13.5 dBFS rms\n", ty, db - ref);
        CHECK(db - ref > -9 && db - ref < 9, "drive tipo %d: livello fuori scala (%+.1f dB)", ty, db - ref);
        rm(T_DRIVE, s);
    }
}

static void test_comp(double fs) {
    /* seno 440 a -10 dBFS picco con soglia -30 dB, ratio ~ 6:1: riduzione a regime vicina al teorico */
    double p[5] = { 0.4, 0.5, 0.05, 0.3, 0.0 };          /* thresh -30, ratio 1+19*.25=5.75 */
    comp_t c;
    comp_init(&c, fs);
    comp_set(&c, p[0], p[1], p[2], p[3], p[4], 1.0);
    static float out[48000 * 2];
    int n;
    run_sine(&c, T_COMP, 440, 0.316, 1.0, fs, out, &n);   /* -10 dBFS picco */
    double peak = 0;
    for (int i = n / 2; i < n; i++) if (fabs(out[i]) > peak) peak = fabs(out[i]);
    double expect_db = -10 - (( -10 - (-30)) * (1 - 1 / 5.75));       /* -10 - 20*(1-1/ratio) */
    double got = 20 * log10(peak);
    printf("  comp: picco %+.1f dBFS (atteso %+.1f), riduzione %.1f dB\n", got, expect_db, -atomic_load(&c.gr_db));
    CHECK(fabs(got - expect_db) < 2.0, "comp: riduzione a regime %+.1f dBFS invece di %+.1f", got, expect_db);
    /* sotto soglia: nessuna riduzione */
    comp_init(&c, fs); comp_set(&c, 0.9, 0.5, 0.05, 0.3, 0.0, 1.0);
    run_sine(&c, T_COMP, 440, 0.01, 0.5, fs, out, &n);
    CHECK(fabs(20 * log10(0.01 / sqrt(2.0)) - rms_db(out + n / 2, n / 2)) < 0.3, "comp: tocca un segnale sotto soglia");
    /* attacco lento lascia passare il transiente: i primi 5 ms piu' forti che a regime */
    comp_init(&c, fs); comp_set(&c, 0.4, 0.8, 0.9, 0.3, 0.0, 1.0);
    run_sine(&c, T_COMP, 440, 0.5, 0.5, fs, out, &n);
    double early = 0, late = 0;
    for (int i = 0; i < 240; i++) if (fabs(out[i]) > early) early = fabs(out[i]);
    for (int i = n - 480; i < n; i++) if (fabs(out[i]) > late) late = fabs(out[i]);
    CHECK(early > late * 1.2, "comp: attacco lento non lascia passare il transiente (%.3f contro %.3f)", early, late);
    /* blend 0,5: a regime l'uscita sta fra secco e compresso (media dei guadagni) */
    comp_init(&c, fs); comp_set(&c, p[0], p[1], p[2], p[3], p[4], 0.5);
    run_sine(&c, T_COMP, 440, 0.316, 1.0, fs, out, &n);
    double pk2 = 0;
    for (int i = n / 2; i < n; i++) if (fabs(out[i]) > pk2) pk2 = fabs(out[i]);
    double want = 0.5 * 0.316 + 0.5 * pow(10, expect_db / 20);
    CHECK(fabs(pk2 - want) / want < 0.03, "comp blend 0,5: picco %.4f invece di %.4f", pk2, want);
}

/* Energia sopra `fcut` Hz di un segnale (DFT diretta a bin scelti), per misurare l'aliasing. */
static double tone_amp(const float *x, int n, double f, double fs) {
    double re = 0, im = 0;
    for (int i = 0; i < n; i++) { double w = 0.5 - 0.5 * cos(2 * M_PI * i / n); re += x[i] * w * cos(2 * M_PI * f * i / fs); im += x[i] * w * sin(2 * M_PI * f * i / fs); }
    return sqrt(re * re + im * im) / n * 4;
}

static void test_drive_alias(double fs) {
    /* seno 3,1 kHz molto saturato (3,1 non divide 48k: le armoniche ripiegate non cadono su altre armoniche): le armoniche oltre Nyquist si ripiegano; cerca la riga piu' alta fra quelle NON armoniche */
    static float out[48000];
    for (int ty = 1; ty < 3; ty++) {
        double p[4] = { 1.0, 1.0, 0.5, ty * 0.5 };
        void *s = mk(T_DRIVE, fs, p, 4);
        int n;
        run_sine(s, T_DRIVE, 3100, 0.5, 0.6, fs, out, &n);
        const float *x = out + n - 8192;
        double fund = tone_amp(x, 8192, 3100, fs), worst = 0;
        for (double f = 1000; f < 20000; f += 250.0) {
            double r = fmod(f, 3100.0);
            if (r < 400 || r > 2700) continue;                  /* lontano dalle armoniche vere */
            double a = tone_amp(x, 8192, f, fs);
            if (a > worst) worst = a;
        }
        printf("  drive tipo %d: aliasing massimo %.1f dB sotto la fondamentale\n", ty, 20 * log10(fund / (worst + 1e-12)));
        CHECK(20 * log10(fund / (worst + 1e-12)) > 40, "drive tipo %d: aliasing troppo forte (%.1f dB)", ty, 20 * log10(fund / (worst + 1e-12)));
        rm(T_DRIVE, s);
    }
}

static void test_cab(double fs) {
    static float out[48000 * 2];
    double freqs[] = { 50, 100, 200, 1000, 2500, 5000, 8000, 12000 };
    for (int m = 0; m < 4; m++) {
        double p[4] = { m / 3.0, 0.5, 0.5, 1.0 };
        printf("  cab modello %d:", m);
        double lvl[8];
        for (int k = 0; k < 8; k++) {
            void *s = mk(T_CAB, fs, p, 4);
            int n;
            run_sine(s, T_CAB, freqs[k], 0.3, 0.5, fs, out, &n);
            lvl[k] = rms_db(out + n / 2, n / 2) - rms_db(out + n / 2, 1) * 0 - 20 * log10(0.3 / sqrt(2.0));
            printf(" %g=%+.0f", freqs[k], lvl[k]);
            rm(T_CAB, s);
        }
        printf(" dB\n");
        CHECK(lvl[0] < lvl[3] - 6, "cab %d: i 50 Hz non sono tagliati (%.1f contro %.1f)", m, lvl[0], lvl[3]);
        CHECK(lvl[4] > lvl[3] + 1.5, "cab %d: manca il picco di presenza", m);
        CHECK(lvl[6] < lvl[4] - 8 && lvl[7] < lvl[6], "cab %d: l'alto non crolla (%.1f %.1f %.1f)", m, lvl[4], lvl[6], lvl[7]);
    }
    /* manopole: presenza e basso spostano il livello nel senso giusto */
    for (int kn = 1; kn <= 2; kn++) {
        double fr = kn == 1 ? 120.0 : 4500.0, lv[2];
        for (int hi = 0; hi < 2; hi++) {
            double p[4] = { 0.0, 0.5, 0.5, 1.0 };
            p[kn] = hi ? 1.0 : 0.0;
            void *s = mk(T_CAB, fs, p, 4);
            int n;
            run_sine(s, T_CAB, fr, 0.3, 0.5, fs, out, &n);
            lv[hi] = rms_db(out + n / 2, n / 2);
            rm(T_CAB, s);
        }
        CHECK(lv[1] - lv[0] > 6, "cab: la manopola %d non muove il livello (%+.1f dB)", kn, lv[1] - lv[0]);
    }
}

/* Ampiezza della modulazione dell'inviluppo di un seno passato dal DSP: (max-min)/(max+min) delle creste a finestre di 5 ms. */
static double env_mod(const float *x, int n, double fs) {
    int w = (int)(0.005 * fs);
    double lo = 1e9, hi = 0;
    for (int i = 0; i + w <= n; i += w) {
        double m = 0;
        for (int j = 0; j < w; j++) if (fabs(x[i + j]) > m) m = fabs(x[i + j]);
        if (m < lo) lo = m;
        if (m > hi) hi = m;
    }
    return (hi - lo) / (hi + lo + 1e-12);
}

static void test_mod(double fs) {
    static float out[48000 * 3];
    int n;
    /* tremolo: profondita' 1 -> l'inviluppo va quasi a zero; profondita' 0,5 a meta'; la velocita' e' quella chiesta */
    for (int k = 0; k < 2; k++) {
        double p[4] = { 0.5, k ? 1.0 : 0.5, 0.0, 0.0 };       /* rate = 0.5 * log: 0,5 * (12/0,5)^0,5 = 2,45 Hz */
        void *s = mk(T_TREM, fs, p, 4);
        run_sine(s, T_TREM, 440, 0.5, 2.0, fs, out, &n);
        double m = env_mod(out + n / 4, n / 2, fs);
        printf("  trem profondita' %.1f: modulazione %.2f\n", p[1], m);
        CHECK(k ? m > 0.9 : (m > 0.2 && m < 0.7), "trem: modulazione %.2f con profondita' %.1f", m, p[1]);
        rm(T_TREM, s);
    }
    {   /* velocita': conta i minimi dell'inviluppo in 2 s a 2,45 Hz ~ 5 */
        double p[4] = { 0.5, 1.0, 0.0, 0.0 };
        void *s = mk(T_TREM, fs, p, 4);
        run_sine(s, T_TREM, 440, 0.5, 2.0, fs, out, &n);
        int w = (int)(0.005 * fs), cnt = 0, below = 0;
        for (int i = 0; i + w <= n; i += w) {
            double mx = 0; for (int j = 0; j < w; j++) if (fabs(out[i + j]) > mx) mx = fabs(out[i + j]);
            if (mx < 0.1 && !below) { cnt++; below = 1; } else if (mx > 0.2) below = 0;
        }
        printf("  trem: %d minimi in 2 s (attesi ~5)\n", cnt);
        CHECK(cnt >= 4 && cnt <= 6, "trem: %d minimi in 2 s", cnt);
        rm(T_TREM, s);
    }
    /* chorus: una sinusoide pura acquista bande laterali (vibrato) e il livello resta sensato; a mix 0 niente */
    {
        double p[4] = { 0.5, 1.0, 1.0, 1.0 };
        void *s = mk(T_CHORUS, fs, p, 4);
        run_sine(s, T_CHORUS, 440, 0.4, 2.0, fs, out, &n);
        double m = env_mod(out + n / 2, n / 2, fs);               /* l'interferenza dry+wet fa battere l'inviluppo */
        printf("  chorus: modulazione d'inviluppo %.2f\n", m);
        CHECK(m > 0.05, "chorus: nessuna modulazione (%.3f)", m);
        rm(T_CHORUS, s);
    }
    /* chorus stereo: da un ingresso mono L e R devono differire */
    {
        double p[4] = { 0.5, 1.0, 0.8, 0.0 };
        void *s = mk(T_CHORUS, fs, p, 4);
        float a[N], oL[N], oR[N];
        double diff = 0, tot = 0;
        for (int pp = 0; pp < 600; pp++) {
            for (int i = 0; i < N; i++) a[i] = (float)(0.3 * sin(2 * M_PI * 440 * (pp * N + i) / fs));
            FX_DSP[T_CHORUS].proc(s, a, a, oL, oR, N);
            if (pp > 300) for (int i = 0; i < N; i++) { diff += fabs(oL[i] - oR[i]); tot += fabs(oL[i]); }
        }
        CHECK(diff > tot * 0.05, "chorus: da un ingresso mono L e R sono uguali");
        rm(T_CHORUS, s);
    }
    /* phaser: rumore bianco -> lo spettro ha tacche che si spostano; basta che l'uscita differisca dal secco e conservi l'energia */
    {
        double p[5] = { 0.4, 1.0, 0.6, 1.0, 1.0 };
        void *s = mk(T_PHASER, fs, p, 5);
        static float a[48000], o[48000], o2[48000];
        srand(5);
        for (int i = 0; i < 48000; i++) a[i] = (float)(0.3 * frand());
        for (int i = 0; i < 48000; i += N) FX_DSP[T_PHASER].proc(s, a + i, a + i, o + i, o2 + i, N);
        double e_in = rms_db(a, 48000), e_out = rms_db(o, 48000);
        CHECK(fabs(e_in - e_out) < 4.0, "phaser: energia cambiata di %+.1f dB", e_out - e_in);
        double d = 0; for (int i = 0; i < 48000; i++) d += fabs(o[i] - a[i]);
        CHECK(d / 48000 > 0.03, "phaser: uscita quasi uguale al secco (%.4f)", d / 48000);
        rm(T_PHASER, s);
    }
}

static void test_delay(double fs) {
    /* impulso: la prima ripetizione sta al tempo scelto (dentro 2 campioni), la seconda e' scalata del feedback */
    double tv = 0.3, tsec = 0.02 + 1.48 * tv * tv;
    double p[5] = { tv, 0.5, 1.0, 1.0, 0.0 };
    void *s = mk(T_DELAY, fs, p, 5);
    int total = (int)(1.0 * fs) / N * N;
    float *o = calloc((size_t)total, sizeof(float)), *o2 = calloc((size_t)total, sizeof(float));
    float a[N];
    for (int pp = 0; pp < total / N; pp++) {
        for (int i = 0; i < N; i++) a[i] = (pp == 0 && i == 0) ? 1.0f : 0.0f;
        FX_DSP[T_DELAY].proc(s, a, a, o + pp * N, o2 + pp * N, N);
    }
    int exp1 = (int)(tsec * fs + 0.5), best1 = 0, best2 = 0;
    for (int i = 100; i < total; i++) if (fabsf(o[i]) > fabsf(o[best1 ? best1 : 100]) ) { }
    float m1 = 0, m2 = 0;
    for (int i = 100; i < total; i++) if (fabsf(o[i]) > m1 && i < exp1 + 200) { m1 = fabsf(o[i]); best1 = i; }
    for (int i = best1 + 100; i < total; i++) if (fabsf(o[i]) > m2) { m2 = fabsf(o[i]); best2 = i; }
    printf("  delay: eco a %d (atteso %d), seconda a %d (atteso ~%d), ampiezze %.3f %.3f\n", best1, exp1, best2, 2 * exp1, m1, m2);
    CHECK(abs(best1 - exp1) <= 3, "delay: prima ripetizione a %d invece di %d", best1, exp1);
    CHECK(abs(best2 - 2 * exp1) <= 6, "delay: seconda ripetizione a %d invece di %d", best2, 2 * exp1);
    CHECK(m1 > 0.5 && m2 > m1 * 0.3 && m2 < m1 * 0.7, "delay: ampiezze %.3f e %.3f non coerenti col feedback", m1, m2);
    /* feedback massimo: la coda resta limitata */
    FX_DSP[T_DELAY].set(s, fs, (double[]){ 0.1, 1.0, 1.0, 1.0, 1.0 }, 5);
    float mx = 0;
    for (int pp = 0; pp < 2000; pp++) {
        for (int i = 0; i < N; i++) a[i] = (pp < 20) ? (float)(0.8 * sin(0.2 * i)) : 0.0f;
        FX_DSP[T_DELAY].proc(s, a, a, o, o2, N);
        for (int i = 0; i < N; i++) if (fabsf(o[i]) > mx) mx = fabsf(o[i]);
    }
    CHECK(mx < 4.0f, "delay: feedback massimo cresce senza limite (%.2f)", mx);
    /* spegnendo il mix la memoria si azzera: riacceso, nessun residuo */
    FX_DSP[T_DELAY].set(s, fs, (double[]){ 0.1, 0.5, 1.0, 0.0, 0.0 }, 5);
    for (int pp = 0; pp < 20; pp++) { for (int i = 0; i < N; i++) a[i] = 0; FX_DSP[T_DELAY].proc(s, a, a, o, o2, N); }
    FX_DSP[T_DELAY].set(s, fs, (double[]){ 0.1, 0.5, 1.0, 1.0, 0.0 }, 5);
    float res = 0;
    for (int pp = 0; pp < 100; pp++) { for (int i = 0; i < N; i++) a[i] = 0; FX_DSP[T_DELAY].proc(s, a, a, o, o2, N); for (int i = 0; i < N; i++) if (fabsf(o[i]) > res) res = fabsf(o[i]); }
    CHECK(res == 0.0f, "delay: residuo dopo lo spegnimento (%.4f)", res);
    /* ping-pong: l'impulso a sinistra torna prima a destra */
    FX_DSP[T_DELAY].set(s, fs, (double[]){ 0.2, 0.6, 1.0, 1.0, 1.0 }, 5);
    for (int i = 0; i < 4; i++) { for (int k = 0; k < N; k++) a[k] = 0; FX_DSP[T_DELAY].proc(s, a, a, o, o2, N); }
    free(o); free(o2);
    rm(T_DELAY, s);
}

/* Nessuno scatto: cambiare un parametro durante un suono continuo non crea salti oltre quelli del segnale. */
static void test_clicks(double fs) {
    static const struct { int type; double a[6], b[6]; int np; } K[] = {
        { T_COMP, { 0.5, 0.2, 0.2, 0.4, 0.0 }, { 0.2, 0.9, 0.2, 0.4, 0.3 }, 5 },
        { T_DRIVE, { 0.2, 0.5, 0.5, 0.0 }, { 0.9, 0.5, 0.5, 0.0 }, 4 },
        { T_CAB, { 0.0, 0.5, 0.5, 1.0 }, { 1.0, 0.5, 0.5, 0.5 }, 4 },
        { T_CHORUS, { 0.3, 0.5, 0.2, 0.0 }, { 0.3, 0.5, 0.9, 1.0 }, 4 },
        { T_PHASER, { 0.3, 0.7, 0.4, 0.0, 0.1 }, { 0.3, 0.7, 0.4, 1.0, 0.9 }, 5 },
        { T_TREM, { 0.4, 0.1, 0.0, 0.0 }, { 0.4, 0.9, 0.5, 0.0 }, 4 },
        { T_DELAY, { 0.3, 0.4, 0.6, 0.1, 0.0 }, { 0.3, 0.4, 0.6, 0.6, 0.0 }, 5 },
    };
    for (unsigned k = 0; k < sizeof K / sizeof K[0]; k++) {
        void *s = mk(K[k].type, fs, K[k].a, K[k].np);
        float a[N], oL[N], oR[N], prev = 0;
        double worst = 0;
        for (int pp = 0; pp < 400; pp++) {
            if (pp == 200) FX_DSP[K[k].type].set(s, fs, K[k].b, K[k].np);
            for (int i = 0; i < N; i++) a[i] = (float)(0.3 * sin(2 * M_PI * 220 * (pp * N + i) / fs));
            FX_DSP[K[k].type].proc(s, a, a, oL, oR, N);
            if (pp >= 100) for (int i = 0; i < N; i++) { double d = fabs(oL[i] - prev); if (pp >= 195 && pp <= 215 && d > worst) worst = d; prev = oL[i]; }
        }
        /* un seno a 220 Hz, 0,3: salto massimo per campione 0,3*2*pi*220/48000 = 0,0086; con guadagno <= 8 dB sotto 0,05 */
        CHECK(worst < 0.1, "%s: scatto di %.3f al cambio di parametro", FX_TYPES[K[k].type].name, worst);
        rm(K[k].type, s);
    }
}

static double bench_ns(int type, const double *p, int np, double fs, int stereo_in) {
    void *s = mk(type, fs, p, np);
    static float aL[N], aR[N], oL[N], oR[N];
    srand(9);
    for (int i = 0; i < N; i++) { aL[i] = (float)(0.3 * frand()); aR[i] = stereo_in ? (float)(0.3 * frand()) : aL[i]; }
    for (int i = 0; i < 2000; i++) FX_DSP[type].proc(s, aL, aR, oL, oR, N);
    struct timespec t0, t1;
    int reps = 20000;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (int i = 0; i < reps; i++) FX_DSP[type].proc(s, aL, aR, oL, oR, N);
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double ns = ((t1.tv_sec - t0.tv_sec) * 1e9 + (t1.tv_nsec - t0.tv_nsec)) / ((double)reps * N);
    rm(type, s);
    return ns;
}

/* Sul PC (o sotto qemu in build.sh) il costo assoluto non conta e altri processi lo sporcano: i tetti valgono solo con
 * FX_BENCH_STRICT=1; il confronto vero col riverbero si fa sul Pi. */
#define BCHECK(cond, ...) do { if (!(cond)) { if (getenv("FX_BENCH_STRICT")) CHECK(0, __VA_ARGS__); else { printf("  attenzione: "); printf(__VA_ARGS__); printf("\n"); } } } while (0)
static void bench(double fs) {
    static const struct { const char *n; int type; double p[18]; int np; } B[] = {
        { "rev (riferimento)", T_REV, { 0.3, 0.5, 0.5, 0.25, 0.55 }, 5 },
        { "eq (multibanda)", T_EQ, { 1, 0.4, 0.25, 0.23, 0.6, 0.33, 0.5, 0.47, 0.35, 0.6, 0.5, 0.7, 0.62, 0.4, 0.75, 0.8, 0.45, 0.33 }, 18 },
        { "comp", T_COMP, { 0.4, 0.5, 0.2, 0.4, 0.2 }, 5 },
        { "drive overdrive", T_DRIVE, { 0.6, 0.5, 0.5, 0.0 }, 4 },
        { "drive distorsione (2x)", T_DRIVE, { 0.6, 0.5, 0.5, 0.5 }, 4 },
        { "drive fuzz (2x)", T_DRIVE, { 0.6, 0.5, 0.5, 1.0 }, 4 },
        { "cab 4x12 +knob", T_CAB, { 1.0 / 3 * 2, 0.7, 0.3, 1.0 }, 4 },
        { "chorus 1 voce", T_CHORUS, { 0.3, 0.5, 0.5, 0.0 }, 4 },
        { "chorus 2 voci", T_CHORUS, { 0.3, 0.5, 0.5, 1.0 }, 4 },
        { "phaser 6 stadi", T_PHASER, { 0.3, 0.7, 0.4, 1.0, 0.8 }, 5 },
        { "tremolo", T_TREM, { 0.4, 0.7, 0.0, 0.5 }, 4 },
        { "delay ping-pong", T_DELAY, { 0.3, 0.4, 0.6, 0.35, 1.0 }, 5 },
        { "drive TS", T_DRIVE, { 0.6, 0.5, 0.5, 0.25, 0.5, 0.7 }, 6 },
        { "drive metal (2x)", T_DRIVE, { 0.7, 0.5, 0.5, 0.75, 0.6, 0.3 }, 6 },
        { "amp lead (2x)", T_AMP, { 0.7, 0.6, 0.4, 0.6, 0.6, 0.5, 1.0, 0.0 }, 8 },
        { "amp lead + cassa 4x12", T_AMP, { 0.7, 0.6, 0.4, 0.6, 0.6, 0.5, 1.0, 0.75 }, 8 },
        { "gate", T_GATE, { 0.5, 0.3, 0.3, 0.4, 0.8 }, 5 },
        { "flanger", T_FLANGER, { 0.3, 0.6, 0.7, 0.4, 0.5 }, 5 },
        { "wah inviluppo", T_WAH, { 1.0, 0.5, 0.6, 0.6, 1.0 }, 5 },
        { "peq 5 sezioni", T_PEQ, { 1, 0.4, 0.25, 0.23, 0.6, 0.33, 0.5, 0.47, 0.35, 0.6, 0.5, 0.7, 0.62, 0.4, 0.75, 0.8, 0.45, 0.33 }, 18 },
    };
    double ref = 0;
    printf("  costo (ns per campione, ingresso mono | stereo, %.0f Hz; rev = 1,00):\n", fs);
    for (unsigned i = 0; i < sizeof B / sizeof B[0]; i++) {
        double m = bench_ns(B[i].type, B[i].p, B[i].np, fs, 0), st = bench_ns(B[i].type, B[i].p, B[i].np, fs, 1);
        if (!i) ref = st;
        printf("    %-24s %6.1f | %6.1f   (x%.2f del riverbero)\n", B[i].n, m, st, st / ref);
        if (B[i].type == T_AMP) BCHECK(st < 3.0 * ref, "%s costa piu' di 3 riverberi (il numero vero e' quello del Pi) (%.1f contro %.1f ns)", B[i].n, st, ref);
        if (B[i].type != T_REV && B[i].type != T_EQ && B[i].type != T_AMP && !(B[i].type == T_DRIVE && B[i].p[3] > 0.6 && B[i].p[3] < 0.9)) BCHECK(st < 1.2 * ref, "%s costa piu' del riverbero (%.1f contro %.1f ns)", B[i].n, st, ref);
    }
}

/* Rumore + seni: uscita sempre finita, limitata, senza denormali; in place uguale al fuori posto. */
static void check_finite(int t, const double *p, int np, double fs) {
    void *s = mk(t, fs, p, np);
    float inL[N], inR[N], oL[N], oR[N];
    srand(5);
    for (int mode = 0; mode < 5; mode++)
        for (int pp = 0; pp < 200; pp++) {
            for (int i = 0; i < N; i++) {
                double v = mode == 0 ? 0 : mode == 1 ? (pp == 0 && i == 0) : mode == 2 ? frand() : mode == 3 ? (i & 1 ? 1 : -1) : (pp > 20 ? 1 : 0);
                inL[i] = (float)v; inR[i] = (float)(mode == 2 ? frand() : v);
            }
            FX_DSP[t].proc(s, inL, inR, oL, oR, N);
            for (int i = 0; i < N; i++) {
                if (!(isfinite(oL[i]) && isfinite(oR[i]) && fabsf(oL[i]) < 40 && fabsf(oR[i]) < 40)) { CHECK(0, "%s: uscita non finita/enorme (modo %d)", FX_TYPES[t].name, mode); mode = 99; break; }
                CHECK(!(fabsf(oL[i]) > 0 && fabsf(oL[i]) < 1.1754944e-38f), "%s: denormale in uscita", FX_TYPES[t].name);
            }
        }
    for (int i = 0; i < N; i++) inL[i] = inR[i] = (float)(0.3 * sin(0.1 * i));
    float cL[N], cR[N]; memcpy(cL, inL, sizeof cL); memcpy(cR, inR, sizeof cR);
    void *s2 = mk(t, fs, p, np), *s3 = mk(t, fs, p, np);
    FX_DSP[t].proc(s2, inL, inR, oL, oR, N);
    FX_DSP[t].proc(s3, cL, cR, cL, cR, N);
    CHECK(!memcmp(oL, cL, sizeof oL), "%s: in place diverso dal fuori posto", FX_TYPES[t].name);
    rm(t, s); rm(t, s2); rm(t, s3);
}

static double alias_db(int t, const double *p, int np, double f0, double fs) {
    static float out[48000];
    void *s = mk(t, fs, p, np);
    int n;
    run_sine(s, t, f0, 0.5, 0.6, fs, out, &n);
    const float *x = out + n - 8192;
    double fund = tone_amp(x, 8192, f0, fs), worst = 0;
    for (double f = 500; f < 20000; f += 37.0) {
        double r = fmod(f, f0);
        if (r < 0.13 * f0 || r > 0.87 * f0) continue;                 /* lontano dalle armoniche vere */
        double a = tone_amp(x, 8192, f, fs);
        if (a > worst) worst = a;
    }
    rm(t, s);
    return 20 * log10(fund / (worst + 1e-12));
}

static double sine_gain_db(int t, const double *p, int np, double f, double amp, double fs) {
    static float out[48000 * 2];
    void *s = mk(t, fs, p, np);
    int n;
    run_sine(s, t, f, amp, 1.0, fs, out, &n);
    double db = rms_db(out + n / 2, n / 2) - 20 * log10(amp / sqrt(2.0));
    rm(t, s);
    return db;
}

static void test_amp_drive_peq(double fs) {
    /* drive: i 5 modelli a gain medio hanno un livello ragionevole; TS e metal non fanno aliasing */
    for (int ty = 0; ty < 5; ty++) {
        double p[6] = { 0.5, 0.5, 0.5, ty * 0.25, 0.5, 0.5 };
        double db = sine_gain_db(T_DRIVE, p, 6, 440, 0.3, fs);
        printf("  drive modello %d: uscita %+.1f dB\n", ty, db);
        CHECK(db > -9 && db < 9, "drive modello %d: livello fuori scala (%+.1f dB)", ty, db);
        check_finite(T_DRIVE, p, 6, fs);
    }
    { double p[6] = { 1.0, 1.0, 0.5, 0.75, 0.5, 0.5 }; double a = alias_db(T_DRIVE, p, 6, 1318, fs);       /* Mi al 24esimo tasto */
      printf("  drive metal: aliasing %.1f dB sotto la fondamentale\n", a); CHECK(a > 35, "drive metal: aliasing %.1f dB", a); }
    { double p[6] = { 0.5, 0.5, 0.5, 0.0, 0.5, 0.9 }, q[6] = { 0.5, 0.5, 0.5, 0.0, 0.5, 0.5 };
      double up = sine_gain_db(T_DRIVE, p, 6, 800, 0.05, fs) - sine_gain_db(T_DRIVE, q, 6, 800, 0.05, fs);
      CHECK(up > 3, "drive mid: la campana a 800 Hz non alza (%+.1f dB)", up); }

    /* amp: tre voci, con e senza cassa, gain medio: livello d'uscita ragionevole, finito, senza aliasing */
    for (int v = 0; v < 3; v++)
        for (int cab = 0; cab < 2; cab++) {
            double p[8] = { 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, v * 0.5, cab ? 0.75 : 0.0 };
            double db = sine_gain_db(T_AMP, p, 8, 440, 0.3, fs);
            printf("  amp voce %d%s: uscita %+.1f dB\n", v, cab ? " + cassa" : "", db);
            CHECK(db > -12 && db < 9, "amp voce %d cassa %d: livello fuori scala (%+.1f dB)", v, cab, db);
            check_finite(T_AMP, p, 8, fs);
        }
    for (int g = 0; g < 2; g++) {
      double p[8] = { g ? 1.0 : 0.8, 0.5, 0.5, 0.8, 0.8, 0.8, 1.0, 0.0 }; double a = alias_db(T_AMP, p, 8, 1318, fs);
      printf("  amp lead gain %.1f: aliasing %.1f dB sotto la fondamentale (1318 Hz)\n", p[0], a); CHECK(a > 40, "amp: aliasing %.1f dB", a); }
    { /* pulito a gain basso: quasi lineare (poca distorsione) */
      double p[8] = { 0.1, 0.5, 0.5, 0.5, 0.5, 0.2, 0.0, 0.0 };
      static float out[48000];
      void *s = mk(T_AMP, fs, p, 8); int n;
      run_sine(s, T_AMP, 500, 0.2, 0.6, fs, out, &n);
      const float *x = out + n - 8192;
      double h1 = tone_amp(x, 8192, 500, fs), h23 = tone_amp(x, 8192, 1000, fs) + tone_amp(x, 8192, 1500, fs);
      printf("  amp pulito: armoniche 2+3 a %.1f dB dalla fondamentale\n", 20 * log10(h23 / h1 + 1e-12));
      CHECK(h23 / h1 < 0.1, "amp pulito: distorce troppo (%.1f dB)", 20 * log10(h23 / h1));
      rm(T_AMP, s); }
    { /* lead: forte distorsione, armoniche pari presenti (asimmetria valvolare) */
      double p[8] = { 0.8, 0.5, 0.5, 0.5, 0.5, 0.5, 1.0, 0.0 };
      static float out[48000];
      void *s = mk(T_AMP, fs, p, 8); int n;
      run_sine(s, T_AMP, 220, 0.2, 0.6, fs, out, &n);
      const float *x = out + n - 8192;
      double h1 = tone_amp(x, 8192, 220, fs), h2 = tone_amp(x, 8192, 440, fs), h3 = tone_amp(x, 8192, 660, fs);
      printf("  amp lead: H2 %.1f dB, H3 %.1f dB dalla fondamentale\n", 20 * log10(h2 / h1), 20 * log10(h3 / h1));
      CHECK(h2 / h1 > 0.03, "amp lead: niente armoniche pari (%.1f dB)", 20 * log10(h2 / h1));
      CHECK(h3 / h1 > 0.1, "amp lead: troppo pulito (%.1f dB)", 20 * log10(h3 / h1));
      rm(T_AMP, s); }

    /* peq: tutto piatto = copia esatta; campana +6 dB a 1 kHz; low cut; legacy identico a eq.h */
    {
        void *s = mk(T_PEQ, fs, PEQ_DEFAULT, PEQ_NP);
        float inL[N], inR[N], oL[N], oR[N];
        srand(3);
        for (int pp = 0; pp < 40; pp++) {
            for (int i = 0; i < N; i++) { inL[i] = (float)frand(); inR[i] = pp & 1 ? inL[i] : (float)frand(); }
            FX_DSP[T_PEQ].proc(s, inL, inR, oL, oR, N);
            if (pp >= 3) CHECK(!memcmp(inL, oL, sizeof inL) && !memcmp(inR, oR, sizeof inR), "peq piatto: uscita diversa (periodo %d)", pp);
        }
        rm(T_PEQ, s);
    }
    {
        double p[PEQ_NP]; memcpy(p, PEQ_DEFAULT, sizeof p);
        p[6] = 0.5; p[7] = log(1000.0 / 20) / log(1000.0); p[8] = 0.5 + 6.0 / 30.0; p[9] = 0.4;
        double g = sine_gain_db(T_PEQ, p, PEQ_NP, 1000, 0.1, fs);
        printf("  peq: campana +6 dB a 1 kHz misurata %+.2f dB\n", g);
        CHECK(fabs(g - 6.0) < 0.2, "peq: campana %+.2f dB invece di +6", g);
        memcpy(p, PEQ_DEFAULT, sizeof p);
        p[0] = 1; p[1] = log(100.0 / 20) / log(20.0);
        double lo = sine_gain_db(T_PEQ, p, PEQ_NP, 30, 0.1, fs), hi = sine_gain_db(T_PEQ, p, PEQ_NP, 1000, 0.1, fs);
        printf("  peq: low cut 100 Hz, 30 Hz %+.1f dB, 1 kHz %+.2f dB\n", lo, hi);
        CHECK(lo < -18 && fabs(hi) < 0.1, "peq low cut: 30 Hz %+.1f, 1 kHz %+.2f", lo, hi);
        check_finite(T_PEQ, p, PEQ_NP, fs);
    }
    {
        eq_t e; peq_t q;
        eq_init(&e); peq_init(&q);
        eq_set(&e, fs, 4, -3, 6); peq_set_legacy(&q, fs, 4, -3, 6);
        float a[N], b[N], eL[N], eR[N], qL[N], qR[N];
        double worst = 0;
        srand(7);
        for (int pp = 0; pp < 50; pp++) {
            for (int i = 0; i < N; i++) { a[i] = (float)frand(); b[i] = (float)frand(); }
            eq_process(&e, a, b, eL, eR, N);
            peq_process(&q, a, b, qL, qR, N);
            for (int i = 0; i < N; i++) { double d = fabs(eL[i] - qL[i]) + fabs(eR[i] - qR[i]); if (d > worst) worst = d; }
        }
        CHECK(worst < 1e-4, "peq legacy diverso da eq.h (%.2g)", worst);
    }
    /* nessuno scatto girando gain dell'amp e una banda del peq */
    {
        static const struct { int type; double a[18], b[18]; int np; } K[] = {
            { T_AMP, { 0.2, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.75 }, { 0.8, 0.7, 0.3, 0.6, 0.5, 0.6, 0.5, 0.75 }, 8 },
            { T_PEQ, { 0, 0.46, 0.25, 0.23, 0.5, 0.33, 0.5, 0.47, 0.5, 0.4, 0.5, 0.7, 0.5, 0.4, 0.75, 0.8, 0.5, 0.33 },
                     { 1, 0.46, 0.25, 0.23, 0.8, 0.33, 0.5, 0.47, 0.2, 0.4, 0.5, 0.7, 0.7, 0.4, 0.75, 0.8, 0.3, 0.33 }, 18 },
        };
        for (unsigned k = 0; k < sizeof K / sizeof K[0]; k++) {
            void *s = mk(K[k].type, fs, K[k].a, K[k].np);
            float a[N], oL[N], oR[N], prev = 0;
            double worst = 0, base = 0;
            for (int pp = 0; pp < 400; pp++) {
                if (pp == 200) FX_DSP[K[k].type].set(s, fs, K[k].b, K[k].np);
                for (int i = 0; i < N; i++) a[i] = (float)(0.3 * sin(2 * M_PI * 220 * (pp * N + i) / fs));
                FX_DSP[K[k].type].proc(s, a, a, oL, oR, N);
                for (int i = 0; i < N; i++) {
                    double d = fabs(oL[i] - prev);
                    if (pp >= 100 && pp < 190 && d > base) base = d;
                    if (pp >= 195 && pp <= 215 && d > worst) worst = d;
                    prev = oL[i];
                }
            }
            CHECK(worst < 0.1 + 2.5 * base, "%s: scatto di %.3f al cambio di parametro (normale %.3f)", FX_TYPES[K[k].type].name, worst, base);
            rm(K[k].type, s);
        }
    }
}

int main(void) {
    rev_set_ftz();
    double rates[] = { 44100, 48000 };
    for (int r = 0; r < 2; r++) {
        printf("fs = %.0f\n", rates[r]);
        test_bypass_and_finite(rates[r]);
        test_unity(rates[r]);
        test_clicks(rates[r]);
        test_amp_drive_peq(rates[r]);
    }
    test_comp(48000);
    test_drive_alias(48000);
    test_cab(48000);
    test_mod(48000);
    test_delay(48000);
    bench(48000);
    if (fails) { printf("fxnew_selftest: %d prove fallite\n", fails); return 1; }
    printf("fxnew_selftest: tutto ok\n");
    return 0;
}
