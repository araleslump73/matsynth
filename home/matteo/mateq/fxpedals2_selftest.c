/* fxpedals2_selftest.c - prove di gate.h, flanger.h, wah.h (e phaser.h come riferimento di costo).
 * gcc -O2 -fno-math-errno -Wall -Wextra -o fxp2 fxpedals2_selftest.c -lm && ./fxp2 */
#include <stdio.h>
#include <time.h>
#include "fxcommon.h"
#include "phaser.h"
#include "gate.h"
#include "flanger.h"
#include "wah.h"

#define FS 48000.0
#define BS 64
static int fails = 0;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("  FAIL: "); printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint32_t rs = 12345;
static float frand(void) { rs = rs * 1664525u + 1013904223u; return (float)(rs >> 8) / 8388608.0f - 1.0f; }

typedef struct {
    const char *name; size_t sz;
    int (*init)(void *, double);
    void (*set)(void *, const double *);
    void (*proc)(void *, const float *, const float *, float *, float *, uint32_t);
    void (*fr)(void *);
    double neutral[5], typical[5], alt[5], ext[3][5];
    float click_amp;
} op_t;

#define WRAP(T, pfx, ARGS) \
    static int pfx##_i(void *s, double fs) { return pfx##_init((T *)s, fs); } \
    static void pfx##_s(void *s, const double *p) { pfx##_set((T *)s, ARGS); } \
    static void pfx##_p(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { pfx##_process((T *)s, a, b, c, d, n); }
#define A5 p[0], p[1], p[2], p[3], p[4]
WRAP(gate_t, gate, A5)
WRAP(flanger_t, flanger, A5)
WRAP(wah_t, wah, A5)
WRAP(phaser_t, phaser, A5)
static void flanger_f(void *s) { flanger_free((flanger_t *)s); }

static const op_t OPS[] = {
    { "gate", sizeof(gate_t), gate_i, gate_s, gate_p, NULL,
      {0.5, 0.3, 0.3, 0.3, 0.0}, {0.4, 0.3, 0.3, 0.4, 0.6}, {0.9, 0.1, 0.1, 0.6, 0.9},
      {{1, 0, 0, 0, 1}, {0, 1, 1, 1, 1}, {0.6, 0.5, 0, 0.1, 0.5}}, 0.02f },
    { "flanger", sizeof(flanger_t), flanger_i, flanger_s, flanger_p, flanger_f,
      {0.3, 0.7, 0.5, 0.4, 0.0}, {0.3, 0.6, 0.65, 0.4, 0.7}, {0.5, 0.9, 0.3, 0.7, 1.0},
      {{1, 1, 1, 0, 1}, {1, 1, 0, 0, 1}, {0, 1, 0.5, 1, 1}}, 0.5f },
    { "wah", sizeof(wah_t), wah_i, wah_s, wah_p, NULL,
      {0.0, 0.5, 0.5, 0.5, 0.0}, {0.0, 0.6, 0.5, 0.5, 0.8}, {0.0, 0.2, 0.8, 0.5, 1.0},
      {{1, 1, 1, 1, 1}, {0.5, 1, 1, 1, 1}, {0.5, 0.2, 0, 1, 1}}, 0.5f },
    { "phaser", sizeof(phaser_t), phaser_i, phaser_s, phaser_p, NULL,
      {0.3, 0.7, 0.4, 0.0, 0.0}, {0.3, 0.7, 0.4, 0.0, 0.7}, {0.6, 1.0, 0.8, 1.0, 1.0},
      {{1, 1, 1, 1, 1}, {0, 1, 1, 0, 1}, {0.5, 0.5, 0.5, 1, 1}}, 0.5f },
};
#define NOPS (sizeof OPS / sizeof OPS[0])

static void *mk(const op_t *o, const double *p) {
    void *s = calloc(1, o->sz);
    if (o->init(s, FS)) { printf("init fallita\n"); exit(1); }
    o->set(s, p);
    return s;
}
static void rm(const op_t *o, void *s) { if (o->fr) o->fr(s); free(s); }

/* elabora in blocchi da BS (l'ultimo piu' corto) */
static void run(const op_t *o, void *s, const float *iL, const float *iR, float *oL, float *oR, uint32_t n) {
    for (uint32_t b = 0; b < n; b += BS) { uint32_t c = n - b < BS ? n - b : BS; o->proc(s, iL + b, iR + b, oL + b, oR + b, c); }
}

static int bad(const float *y, uint32_t n, float bound) {
    for (uint32_t i = 0; i < n; i++) {
        if (!isfinite(y[i]) || fabsf(y[i]) > bound) return 1;
        if (fpclassify(y[i]) == FP_SUBNORMAL) return 2;
    }
    return 0;
}

static void gen(int kind, float *x, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        switch (kind) {
        case 0: x[i] = 0; break;
        case 1: x[i] = i == 100 ? 1.0f : 0.0f; break;
        case 2: x[i] = frand(); break;
        case 3: x[i] = ((i / 109) & 1) ? 1.0f : -1.0f; break;
        case 4: x[i] = i < 4800 ? 0.0f : 1.0f; break;
        default: x[i] = i < 48000 ? frand() : 0.0f; break;   /* rumore e poi silenzio: le code devono morire */
        }
    }
}

static void t_neutral(const op_t *o) {
    uint32_t n = 4800 + 37;
    float *a = malloc(n * 4), *b = malloc(n * 4), *yl = malloc(n * 4), *yr = malloc(n * 4);
    for (uint32_t i = 0; i < n; i++) { a[i] = frand(); b[i] = frand(); }
    void *s = mk(o, o->neutral);
    run(o, s, a, b, yl, yr, n);
    CHECK(!memcmp(yl, a, n * 4) && !memcmp(yr, b, n * 4), "%s neutro stereo non e' una copia", o->name);
    run(o, s, a, a, yl, yr, n);
    CHECK(!memcmp(yl, a, n * 4) && !memcmp(yr, a, n * 4), "%s neutro mono non e' una copia", o->name);
    rm(o, s); free(a); free(b); free(yl); free(yr);
}

static void t_bounded(const op_t *o) {
    uint32_t n = 96000;
    float *x = malloc(n * 4), *r = malloc(n * 4), *yl = malloc(n * 4), *yr = malloc(n * 4);
    for (int set = 0; set < 5; set++) {
        const double *p = set == 0 ? o->neutral : set == 1 ? o->typical : o->ext[set - 2];
        for (int kind = 0; kind < 6; kind++) for (int st = 0; st < 2; st++) {
            gen(kind, x, n);
            for (uint32_t i = 0; i < n; i++) r[i] = st ? -x[i] : x[i];
            void *s = mk(o, p);
            run(o, s, x, st ? r : x, yl, yr, n);
            int e1 = bad(yl, n, 20.0f), e2 = bad(yr, n, 20.0f);
            CHECK(!e1 && !e2, "%s set %d segnale %d %s: %s", o->name, set, kind, st ? "stereo" : "mono",
                  (e1 | e2) == 2 ? "denormali" : "non finito o fuori scala");
            rm(o, s);
        }
    }
    free(x); free(r); free(yl); free(yr);
}

static void t_inplace(const op_t *o) {
    uint32_t n = 9600 + 37;
    float *a = malloc(n * 4), *b = malloc(n * 4), *l1 = malloc(n * 4), *r1 = malloc(n * 4), *l2 = malloc(n * 4), *r2 = malloc(n * 4);
    for (int set = 1; set < 3; set++) for (int st = 0; st < 2; st++) {
        const double *p = set == 1 ? o->typical : o->ext[2];
        for (uint32_t i = 0; i < n; i++) { a[i] = 0.5f * frand(); b[i] = st ? 0.5f * frand() : a[i]; }
        void *s1 = mk(o, p), *s2 = mk(o, p);
        run(o, s1, a, b, l1, r1, n);
        memcpy(l2, a, n * 4); memcpy(r2, b, n * 4);
        if (!st) { for (uint32_t bb = 0; bb < n; bb += BS) { uint32_t c = n - bb < BS ? n - bb : BS; o->proc(s2, l2 + bb, l2 + bb, l2 + bb, l2 + bb, c); } memcpy(r2, l2, n * 4); }
        else run(o, s2, l2, r2, l2, r2, n);
        CHECK(!memcmp(l1, l2, n * 4) && !memcmp(r1, r2, n * 4), "%s in-place != out-of-place (set %d %s)", o->name, set, st ? "stereo" : "mono");
        rm(o, s1); rm(o, s2);
    }
    free(a); free(b); free(l1); free(r1); free(l2); free(r2);
}

static void t_click(const op_t *o) {
    uint32_t n = 57600, ch = 33600;
    float *x = malloc(n * 4), *y = malloc(n * 4), *yr = malloc(n * 4);
    float A = o->click_amp;
    for (uint32_t i = 0; i < n; i++) x[i] = A * sinf(2.0f * 3.14159265f * 440.0f * (float)i / (float)FS);
    float normal = A * 2.0f * 3.14159265f * 440.0f / (float)FS;
    void *s = mk(o, o->typical);
    run(o, s, x, x, y, yr, ch);
    o->set(s, o->alt);
    for (uint32_t b = ch; b < n; b += BS) { uint32_t c = n - b < BS ? n - b : BS; o->proc(s, x + b, x + b, y + b, yr + b, c); }
    float mj = 0;
    for (uint32_t i = 14400; i < n; i++) { float j = fabsf(y[i] - y[i - 1]); if (j > mj) mj = j; }
    CHECK(mj <= 2.5f * normal, "%s click: salto %.5f > 2.5 x %.5f", o->name, mj, normal);
    printf("  %-8s click: salto max %.2f x normale\n", o->name, mj / normal);
    rm(o, s); free(x); free(y); free(yr);
}

/* ---- prove specifiche ---- */
static float rms(const float *y, uint32_t n) { double s = 0; for (uint32_t i = 0; i < n; i++) s += (double)y[i] * y[i]; return (float)sqrt(s / n); }
static float peak(const float *y, uint32_t n) { float p = 0; for (uint32_t i = 0; i < n; i++) if (fabsf(y[i]) > p) p = fabsf(y[i]); return p; }

static void t_gate(void) {
    const op_t *o = &OPS[0];
    uint32_t n = 48000 * 4;
    float *x = malloc(n * 4), *yl = malloc(n * 4), *yr = malloc(n * 4);
    /* soglia -40 dBFS = (-40+80)/60 */
    double p[5] = { 40.0 / 60.0, 0.3, 0.2, 0.3, 1.0 };
    for (uint32_t i = 0; i < n; i++) x[i] = 0.001f * frand();                  /* -60 dBFS di picco */
    void *s = mk(o, p);
    run(o, s, x, x, yl, yr, n);
    float pk = peak(yl + n - 24000, 24000);
    printf("  gate: rumore -60 dBFS dopo il rilascio: picco %.1f dBFS, gr %.1f dB\n", 20 * log10f(pk + 1e-12f), atomic_load(&((gate_t *)s)->gr_db));
    CHECK(pk < 1e-5f, "gate non chiude il rumore (picco %g)", pk);
    for (uint32_t i = 0; i < n; i++) x[i] = 0.1f * sinf(2.0f * 3.14159265f * 1000.0f * (float)i / (float)FS);   /* -20 dBFS */
    run(o, s, x, x, yl, yr, n);
    float db = 20 * log10f(rms(yl + n - 24000, 24000) / rms(x + n - 24000, 24000));
    printf("  gate: sinusoide -20 dBFS: livello %.3f dB\n", db);
    CHECK(fabsf(db) < 0.5f, "gate non apre sul -20 dBFS (%.2f dB)", db);
    rm(o, s);
    /* niente chatter: sinusoide che svanisce, exp(-t/1s), per varie frequenze e hold */
    uint32_t m = 48000 * 8;
    float *z = malloc(m * 4), *zl = malloc(m * 4), *zr = malloc(m * 4);
    float fr[3] = { 60.0f, 220.0f, 1500.0f }, hd[3] = { 0.0f, 0.2f, 0.5f };
    int worst = 0;
    for (int c = 0; c < 3; c++) {
        for (uint32_t i = 0; i < m; i++) z[i] = 0.5f * expf(-(float)i / (float)FS) * sinf(2.0f * 3.14159265f * fr[c] * (float)i / (float)FS);
        double q[5] = { 0.5, 0.3, hd[c], 0.4, 1.0 };
        s = mk(o, q);
        int tr = 0, last = ((gate_t *)s)->open;
        for (uint32_t b = 0; b < m; b += BS) {
            o->proc(s, z + b, z + b, zl + b, zr + b, BS);
            int op = ((gate_t *)s)->open; if (op != last) { tr++; last = op; }
        }
        if (tr > worst) worst = tr;
        rm(o, s);
    }
    printf("  gate: transizioni su sinusoide che svanisce: max %d\n", worst);
    CHECK(worst <= 2, "gate fa chatter (%d transizioni)", worst);
    free(x); free(yl); free(yr); free(z); free(zl); free(zr);
}

static void dft_db(const float *x, const float *y, float *out) {   /* rapporto |Y|/|X| in dB, 512 bin, Hann 1024 */
    for (int k = 1; k < 512; k++) {
        double xr = 0, xi = 0, yr = 0, yi = 0;
        for (int i = 0; i < 1024; i++) {
            double w = 0.5 - 0.5 * cos(2 * FX_PI * i / 1024.0), c = cos(2 * FX_PI * k * i / 1024.0), s = sin(2 * FX_PI * k * i / 1024.0);
            xr += w * x[i] * c; xi -= w * x[i] * s; yr += w * y[i] * c; yi -= w * y[i] * s;
        }
        out[k] = (float)(10 * log10((yr * yr + yi * yi + 1e-20) / (xr * xr + xi * xi + 1e-20)));
    }
}

static void t_flanger(void) {
    const op_t *o = &OPS[1];
    double p[5] = { 0.5, 1.0, 0.5, 0.5, 1.0 };
    uint32_t n = 48000 * 3;
    float *x = malloc(n * 4), *yl = malloc(n * 4), *yr = malloc(n * 4);
    for (uint32_t i = 0; i < n; i++) x[i] = 0.3f * frand();
    void *s = mk(o, p);
    run(o, s, x, x, yl, yr, n);
    uint32_t t1 = 48000, t2 = 48000 + 38400;      /* 0,8 s dopo = un quarto di giro a 0,5 Hz */
    float d1[512], d2[512], mn = 0, mad = 0;
    dft_db(x + t1, yl + t1, d1); dft_db(x + t2, yl + t2, d2);
    for (int k = 1; k < 512; k++) { mad += fabsf(d1[k] - d2[k]); if (d1[k] < mn) mn = d1[k]; }
    mad /= 511;
    printf("  flanger: tacche piu' profonda %.1f dB, spostamento medio fra finestre %.1f dB\n", mn, mad);
    CHECK(mn < -15.0f, "flanger: tacche poco profonde (%.1f dB)", mn);
    CHECK(mad > 3.0f, "flanger: le tacche non si muovono (%.1f dB)", mad);
    rm(o, s);
    for (int e = 0; e < 2; e++) {
        double q[5] = { 0.6, 1.0, e ? 1.0 : 0.0, 0.0, 1.0 };
        uint32_t m = 48000 * 12;
        float *z = malloc(m * 4), *zl = malloc(m * 4), *zr = malloc(m * 4);
        for (uint32_t i = 0; i < m; i++) z[i] = i < 48000 * 10 ? frand() : 0.0f;
        s = mk(o, q);
        run(o, s, z, z, zl, zr, m);
        float pk = peak(zl, 48000 * 10), tail = peak(zl + m - 24000, 24000);
        printf("  flanger: feedback %s 10 s rumore pieno: picco %.2f, coda dopo silenzio %.2g\n", e ? "+0,9" : "-0,9", pk, tail);
        CHECK(!bad(zl, m, 4.0f) && tail < 1e-3f, "flanger instabile con feedback %d", e);
        rm(o, s); free(z); free(zl); free(zr);
    }
    free(x); free(yl); free(yr);
}

static float sine_gain(const op_t *o, void *s, float f, float amp, uint32_t n, uint32_t tail) {
    float *x = malloc(n * 4), *y = malloc(n * 4), *yr = malloc(n * 4);
    for (uint32_t i = 0; i < n; i++) x[i] = amp * sinf(2.0f * 3.14159265f * f * (float)((double)i / FS));
    run(o, s, x, x, y, yr, n);
    float g = rms(y + n - tail, tail) / rms(x + n - tail, tail);
    free(x); free(y); free(yr);
    return g;
}

static void t_wah(void) {
    const op_t *o = &OPS[2];
    double fq[3] = { 0.1, 0.5, 0.9 }, qq[3] = { 0.5, 0.9, 0.2 };
    for (int c = 0; c < 3; c++) {
        double p[5] = { 0.0, fq[c], qq[c], 0.5, 1.0 };
        double fc = 350.0 * pow(2200.0 / 350.0, fq[c]);
        void *s = mk(o, p);
        float best = 0, bf = 0;
        for (int i = 0; i < 120; i++) {
            float f = 120.0f * powf(50.0f, (float)i / 119.0f);
            float g = sine_gain(o, s, f, 0.3f, 12000, 4800);
            if (g > best) { best = g; bf = f; }
        }
        printf("  wah manuale: fc %.0f Hz, picco misurato %.0f Hz (guadagno %.2f)\n", fc, bf, best);
        CHECK(fabs(bf - fc) < 0.15 * fc, "wah: picco %.0f lontano da %.0f", bf, fc);
        rm(o, s);
    }
    /* LFO: l'ampiezza di un tono fisso deve ondeggiare; manuale no */
    for (int md = 0; md < 2; md++) {
        double p[5] = { md ? 0.0 : 0.5, 0.5, 0.5, 1.0, 1.0 };
        uint32_t n = 48000 * 3;
        float *x = malloc(n * 4), *y = malloc(n * 4), *yr = malloc(n * 4);
        for (uint32_t i = 0; i < n; i++) x[i] = 0.3f * sinf(2.0f * 3.14159265f * 800.0f * (float)((double)i / FS));
        void *s = mk(o, p);
        run(o, s, x, x, y, yr, n);
        float mx = 0, mn = 1e9f;
        for (uint32_t b = 24000; b + 480 <= n; b += 480) { float r = rms(y + b, 480); if (r > mx) mx = r; if (r < mn) mn = r; }
        printf("  wah %s: oscillazione %.1f dB\n", md ? "manuale" : "LFO", 20 * log10f(mx / mn));
        if (md) CHECK(mx / mn < 1.1f, "wah manuale ondeggia"); else CHECK(mx / mn > 2.0f, "wah LFO non modula");
        rm(o, s); free(x); free(y); free(yr);
    }
    /* inviluppo: base bassa, un tono a 1500 Hz passa di piu' se forte */
    double p[5] = { 1.0, 0.1, 0.5, 0.8, 1.0 };
    void *s = mk(o, p);
    float gq = sine_gain(o, s, 1500.0f, 0.005f, 24000, 4800);
    rm(o, s); s = mk(o, p);
    float gl = sine_gain(o, s, 1500.0f, 0.5f, 24000, 4800);
    printf("  wah inviluppo: guadagno a 1500 Hz piano %.3f, forte %.3f\n", gq, gl);
    CHECK(gl > 2.0f * gq, "wah a inviluppo non si apre col segnale forte");
    rm(o, s);
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + 1e-9 * t.tv_nsec; }

static double bench(const op_t *o, int stereo) {
    uint32_t n = 1 << 18;
    float *x = malloc(n * 4), *r = malloc(n * 4), *yl = malloc(n * 4), *yr = malloc(n * 4);
    for (uint32_t i = 0; i < n; i++) { x[i] = 0.05f * frand() + 0.3f * sinf(0.03f * (float)i); r[i] = stereo ? 0.05f * frand() + 0.3f * sinf(0.05f * (float)i) : x[i]; }
    double best = 1e9;
    for (int rep = 0; rep < 4; rep++) {
        void *s = mk(o, o->typical);
        double t0 = now();
        run(o, s, x, r, yl, yr, n);
        double t = (now() - t0) / n * 1e9;
        if (t < best) best = t;
        rm(o, s);
    }
    free(x); free(r); free(yl); free(yr);
    return best;
}

int main(void) {
    for (unsigned i = 0; i < NOPS - 1; i++) {   /* il phaser serve solo da riferimento di costo */
        const op_t *o = &OPS[i];
        printf("[%s]\n", o->name);
        t_neutral(o); t_bounded(o); t_inplace(o); t_click(o);
    }
    printf("[gate]\n"); t_gate();
    printf("[flanger]\n"); t_flanger();
    printf("[wah]\n"); t_wah();
    printf("[costo ns/campione, 48 kHz, impostazione tipica]\n");
    double ph_m = bench(&OPS[3], 0), ph_s = bench(&OPS[3], 1);
    for (unsigned i = 0; i < NOPS; i++) {
        double m = bench(&OPS[i], 0), s = bench(&OPS[i], 1);
        printf("  %-8s mono %6.1f  stereo %6.1f   (phaser x%.2f / x%.2f)\n", OPS[i].name, m, s, m / ph_m, s / ph_s);
    }
    printf(fails ? "FALLITI: %d\n" : "TUTTO OK\n", fails);
    return fails != 0;
}
