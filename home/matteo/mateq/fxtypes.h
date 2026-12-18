/* fxtypes.h - tabella dei tipi di effetto di matfx: stesso ordine di FX_TYPES in fxgraph.h (che sa solo nomi e numero
 * di parametri; qui ci sono i DSP). Ogni tipo ha uno stato di `size` byte allocato dal thread di controllo; init
 * prepara la memoria (0 = ok), set riceve i parametri normalizzati (np >= np_min), proc e' il ciclo audio, wet porta
 * l'istanza in modo send (solo se send_ok), done libera. Per aggiungere un tipo: header DSP + riga qui + riga in
 * FX_TYPES (fxgraph.h) + fx_types.py.
 */
#ifndef MATFX_FXTYPES_H
#define MATFX_FXTYPES_H

#include "amp.h"
#include "cab.h"
#include "chorus.h"
#include "comp.h"
#include "delay.h"
#include "drive.h"
#include "eq.h"
#include "flanger.h"
#include "gate.h"
#include "fxgraph.h"
#include "peq.h"
#include "phaser.h"
#include "rev.h"
#include "trem.h"
#include "wah.h"

typedef struct {
    size_t size;
    int (*init)(void *, double fs);
    void (*set)(void *, double fs, const double *p, int np);
    void (*proc)(void *, const float *, const float *, float *, float *, uint32_t);
    void (*wet)(void *, int);
    void (*done)(void *);
} fxdsp_t;

#define P_(i, d) (np > (i) ? p[i] : (d))

static int t_eq_init(void *s, double fs) { (void)fs; eq_init(s); return 0; }
static void t_eq_set(void *s, double fs, const double *p, int np) { (void)np; eq_set(s, fs, p[0], p[1], p[2]); }
static void t_eq_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { eq_process(s, a, b, c, d, n); }

static int t_rev_init(void *s, double fs) { return rev_init(s, fs, 0.0, 0.5, 0.5, 0.25); }
static void t_rev_set(void *s, double fs, const double *p, int np) {
    (void)fs;
    rev_set(s, p[0], p[1], p[2], np >= 4 ? p[3] : (double)atomic_load(&((rev_t *)s)->pre));
    if (np >= 5) rev_set_lowcut(s, p[4]);
}
static void t_rev_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { rev_process(s, a, b, c, d, n); }
static void t_rev_wet(void *s, int on) { rev_set_wet_only(s, on); }
static void t_rev_done(void *s) { rev_free(s); }

static int t_comp_init(void *s, double fs) { return comp_init(s, fs); }
static void t_comp_set(void *s, double fs, const double *p, int np) { (void)fs; comp_set(s, p[0], P_(1, 0.0), P_(2, 0.2), P_(3, 0.4), P_(4, 0.0), P_(5, 1.0)); }
static void t_comp_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { comp_process(s, a, b, c, d, n); }

static int t_drive_init(void *s, double fs) { return drive_init(s, fs); }
static void t_drive_set(void *s, double fs, const double *p, int np) { (void)fs; drive_set(s, p[0], P_(1, 0.5), P_(2, 0.5), P_(3, 0.0), P_(4, 0.5), P_(5, 0.5)); }
static void t_drive_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { drive_process(s, a, b, c, d, n); }

static int t_cab_init(void *s, double fs) { return cab_init(s, fs); }
static void t_cab_set(void *s, double fs, const double *p, int np) { (void)fs; cab_set(s, p[0], P_(1, 0.5), P_(2, 0.5), P_(3, 1.0)); }
static void t_cab_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { cab_process(s, a, b, c, d, n); }

static int t_chorus_init(void *s, double fs) { return chorus_init(s, fs); }
static void t_chorus_set(void *s, double fs, const double *p, int np) { (void)fs; chorus_set(s, p[0], P_(1, 0.5), P_(2, 0.0), P_(3, 0.0)); }
static void t_chorus_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { chorus_process(s, a, b, c, d, n); }
static void t_chorus_wet(void *s, int on) { chorus_set_wet_only(s, on); }
static void t_chorus_done(void *s) { chorus_free(s); }

static int t_phaser_init(void *s, double fs) { return phaser_init(s, fs); }
static void t_phaser_set(void *s, double fs, const double *p, int np) { (void)fs; phaser_set(s, p[0], P_(1, 0.7), P_(2, 0.4), P_(3, 0.0), P_(4, 0.0)); }
static void t_phaser_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { phaser_process(s, a, b, c, d, n); }

static int t_trem_init(void *s, double fs) { return trem_init(s, fs); }
static void t_trem_set(void *s, double fs, const double *p, int np) { (void)fs; trem_set(s, p[0], P_(1, 0.0), P_(2, 0.0), P_(3, 0.0)); }
static void t_trem_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { trem_process(s, a, b, c, d, n); }

static int t_delay_init(void *s, double fs) { return delay_init(s, fs); }
static void t_delay_set(void *s, double fs, const double *p, int np) { (void)fs; delay_set(s, p[0], P_(1, 0.35), P_(2, 0.6), P_(3, 0.0), P_(4, 0.0)); }
static void t_delay_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { delay_process(s, a, b, c, d, n); }
static void t_delay_wet(void *s, int on) { delay_set_wet_only(s, on); }
static void t_delay_done(void *s) { delay_free(s); }

static int t_amp_init(void *s, double fs) { return amp_init(s, fs); }
static void t_amp_set(void *s, double fs, const double *p, int np) {
    (void)fs;
    amp_set(s, p[0], P_(1, 0.5), P_(2, 0.5), P_(3, 0.5), P_(4, 0.5), P_(5, 0.5), P_(6, 0.5), P_(7, 0.0));
}
static void t_amp_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { amp_process(s, a, b, c, d, n); }

static int t_peq_init(void *s, double fs) { (void)fs; peq_init(s); return 0; }
static void t_peq_set(void *s, double fs, const double *p, int np) { peq_set(s, fs, p, np); }
static void t_peq_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { peq_process(s, a, b, c, d, n); }

static int t_gate_init(void *s, double fs) { return gate_init(s, fs); }
static void t_gate_set(void *s, double fs, const double *p, int np) { (void)fs; gate_set(s, p[0], P_(1, 0.3), P_(2, 0.3), P_(3, 0.4), P_(4, 0.0)); }
static void t_gate_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { gate_process(s, a, b, c, d, n); }

static int t_flanger_init(void *s, double fs) { return flanger_init(s, fs); }
static void t_flanger_set(void *s, double fs, const double *p, int np) { (void)fs; flanger_set(s, p[0], P_(1, 0.6), P_(2, 0.6), P_(3, 0.4), P_(4, 0.0)); }
static void t_flanger_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { flanger_process(s, a, b, c, d, n); }
static void t_flanger_done(void *s) { flanger_free(s); }

static int t_wah_init(void *s, double fs) { return wah_init(s, fs); }
static void t_wah_set(void *s, double fs, const double *p, int np) { (void)fs; wah_set(s, p[0], P_(1, 0.5), P_(2, 0.5), P_(3, 0.5), P_(4, 0.0)); }
static void t_wah_proc(void *s, const float *a, const float *b, float *c, float *d, uint32_t n) { wah_process(s, a, b, c, d, n); }

#undef P_

/* stesso ordine di FX_TYPES (fxgraph.h) */
static const fxdsp_t FX_DSP[FX_NTYPES] = {
    /* eq     */ { sizeof(eq_t), t_eq_init, t_eq_set, t_eq_proc, NULL, NULL },
    /* rev    */ { sizeof(rev_t), t_rev_init, t_rev_set, t_rev_proc, t_rev_wet, t_rev_done },
    /* comp   */ { sizeof(comp_t), t_comp_init, t_comp_set, t_comp_proc, NULL, NULL },
    /* drive  */ { sizeof(drive_t), t_drive_init, t_drive_set, t_drive_proc, NULL, NULL },
    /* cab    */ { sizeof(cab_t), t_cab_init, t_cab_set, t_cab_proc, NULL, NULL },
    /* chorus */ { sizeof(chorus_t), t_chorus_init, t_chorus_set, t_chorus_proc, t_chorus_wet, t_chorus_done },
    /* phaser */ { sizeof(phaser_t), t_phaser_init, t_phaser_set, t_phaser_proc, NULL, NULL },
    /* trem   */ { sizeof(trem_t), t_trem_init, t_trem_set, t_trem_proc, NULL, NULL },
    /* delay  */ { sizeof(delay_t), t_delay_init, t_delay_set, t_delay_proc, t_delay_wet, t_delay_done },
    /* amp    */ { sizeof(amp_t), t_amp_init, t_amp_set, t_amp_proc, NULL, NULL },
    /* peq    */ { sizeof(peq_t), t_peq_init, t_peq_set, t_peq_proc, NULL, NULL },
    /* gate   */ { sizeof(gate_t), t_gate_init, t_gate_set, t_gate_proc, NULL, NULL },
    /* flanger*/ { sizeof(flanger_t), t_flanger_init, t_flanger_set, t_flanger_proc, NULL, t_flanger_done },
    /* wah    */ { sizeof(wah_t), t_wah_init, t_wah_set, t_wah_proc, NULL, NULL },
};

#endif
