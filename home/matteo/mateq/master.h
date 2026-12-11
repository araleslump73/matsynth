/* master.h - stadio Master di matfx: volume generale (dB, con rampa) e limitatore di picco stereo, prima delle casse.
 *
 * Limitatore senza "lookahead" (nessuna latenza in piu'): quando un campione supererebbe la soglia il guadagno scende
 * subito quanto basta (l'uscita non la supera mai), poi risale piano (RILASCIO_MS). Le due uscite usano lo stesso
 * guadagno, cosi' l'immagine stereo non si sposta. Costo per campione: qualche moltiplicazione e un confronto; la
 * divisione solo quando si limita. Pensato per il Pi Zero 2 W.
 *
 * Passaggio dei valori: il thread di controllo scrive float atomici (relaxed), il ciclo audio li legge una volta per
 * periodo. Le misure (picchi d'uscita, guadagno minimo del limitatore) le scrive il ciclo audio e le legge (azzerandole)
 * il thread di controllo: un valore perso fra lettura e azzeramento ricompare alla lettura dopo, nessun danno.
 *
 * Solo C puro, niente JACK: lo prova master_selftest.c.
 */
#ifndef MATFX_MASTER_H
#define MATFX_MASTER_H

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>

#define MASTER_DB_MIN (-60.0)                /* sotto: muto */
#define MASTER_DB_MAX 18.0
#define MASTER_CEIL_DB (-1.0)                /* soglia del limitatore (dBFS): un po' di margine per la scheda */
#define MASTER_RILASCIO_MS 120.0
#define MASTER_RAMPA_MS 25.0                 /* cambio di volume senza "zip" */

typedef struct {
    _Atomic float tgt;                       /* guadagno voluto (lineare) */
    _Atomic int limit;                       /* 1 = limitatore acceso */
    float gain;                              /* guadagno in uso (rampa verso tgt) */
    float env;                               /* guadagno del limitatore, 0..1 */
    float ceil, rel, ramp;
    _Atomic float peak[2];                   /* picco d'uscita da l'ultima lettura */
    _Atomic float gr;                        /* guadagno minimo del limitatore da l'ultima lettura (1 = non ha lavorato) */
} master_t;

static inline float master_db_to_lin(double db) {
    if (db != db || db <= MASTER_DB_MIN) return 0.0f;
    if (db > MASTER_DB_MAX) db = MASTER_DB_MAX;
    return (float)pow(10.0, db / 20.0);
}

static void master_init(master_t *m, double fs) {
    atomic_store(&m->tgt, 1.0f);
    atomic_store(&m->limit, 1);
    m->gain = 1.0f;
    m->env = 1.0f;
    m->ceil = (float)pow(10.0, MASTER_CEIL_DB / 20.0);
    m->rel = (float)(1.0 - exp(-1.0 / (MASTER_RILASCIO_MS * 0.001 * fs)));
    m->ramp = (float)(1.0 - exp(-1.0 / (MASTER_RAMPA_MS * 0.001 * fs)));
    atomic_store(&m->peak[0], 0.0f);
    atomic_store(&m->peak[1], 0.0f);
    atomic_store(&m->gr, 1.0f);
}

static void master_set(master_t *m, double db, int limit) {
    atomic_store_explicit(&m->tgt, master_db_to_lin(db), memory_order_relaxed);
    atomic_store_explicit(&m->limit, limit ? 1 : 0, memory_order_relaxed);
}

static inline float master_absf(float x) { return x < 0 ? -x : x; }

/* in -> out (possono coincidere). */
static void master_process(master_t *m, const float *inL, const float *inR, float *outL, float *outR, uint32_t n) {
    float tgt = atomic_load_explicit(&m->tgt, memory_order_relaxed);
    int lim = atomic_load_explicit(&m->limit, memory_order_relaxed);
    float g = m->gain, env = m->env, ceil = m->ceil, rel = m->rel, ramp = m->ramp;
    float pk0 = 0.0f, pk1 = 0.0f, envmin = 1.0f;
    for (uint32_t k = 0; k < n; k++) {
        g += (tgt - g) * ramp;
        float a = inL[k] * g, b = inR[k] * g;
        if (a != a) a = 0.0f;                                   /* un NaN a monte non deve arrivare alle casse */
        if (b != b) b = 0.0f;
        if (lim) {
            float pk = master_absf(a) > master_absf(b) ? master_absf(a) : master_absf(b);
            float e = env + (1.0f - env) * rel;                 /* risale piano */
            if (pk * e > ceil) e = ceil / pk;                   /* scende subito quanto basta */
            env = e;
            if (env < envmin) envmin = env;
            a *= env;
            b *= env;
        }
        outL[k] = a;
        outR[k] = b;
        float x = master_absf(a), y = master_absf(b);
        if (x > pk0) pk0 = x;
        if (y > pk1) pk1 = y;
    }
    if (!lim) env = 1.0f;
    m->gain = g;
    m->env = env;
    if (pk0 > atomic_load_explicit(&m->peak[0], memory_order_relaxed)) atomic_store_explicit(&m->peak[0], pk0, memory_order_relaxed);
    if (pk1 > atomic_load_explicit(&m->peak[1], memory_order_relaxed)) atomic_store_explicit(&m->peak[1], pk1, memory_order_relaxed);
    if (envmin < atomic_load_explicit(&m->gr, memory_order_relaxed)) atomic_store_explicit(&m->gr, envmin, memory_order_relaxed);
}

/* Misure da l'ultima lettura (e azzeramento): picchi lineari e guadagno minimo del limitatore. */
static void master_read(master_t *m, float *pkL, float *pkR, float *gr) {
    *pkL = atomic_exchange_explicit(&m->peak[0], 0.0f, memory_order_relaxed);
    *pkR = atomic_exchange_explicit(&m->peak[1], 0.0f, memory_order_relaxed);
    *gr = atomic_exchange_explicit(&m->gr, 1.0f, memory_order_relaxed);
}

#endif
