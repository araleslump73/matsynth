/* matdrum_fx.h - la catena di effetti di un pezzo di Matdrum (C, con gli header di matfx in ../mateq).
 *
 * Stadi, in quest'ordine di calcolo: EQ (peq XR18: low cut + 4 bande, i tipi "taglio" fanno passa-alto e passa-basso),
 * gate, transient, compressore (con blend = parallelo), saturazione (drive). L'EQ sta in testa perche' e' lineare:
 * applicato ai campioni (Statica) suona identico a quando gira sul bus, e il resto della catena non cambia. Ogni stadio spento non calcola niente.
 * Parametri normalizzati 0..1, come in matfx:
 *   MD_GATE  5: thresh attack hold release range                  (gate.h)
 *   MD_TRANS 2: attack sustain (0,5 = neutro)                     (transient.h)
 *   MD_EQ   18: vedi peq.h                                        (peq.h)
 *   MD_COMP  6: thresh ratio attack release makeup blend          (comp.h)
 *   MD_DRIVE 6: gain tone level type bass mid                     (drive.h)
 * md_chain_set/enable: thread di controllo. md_chain_process: thread audio (nessuna attesa, nessuna allocazione).
 * md_bake: applica a un colpo isolato gli stadi di `mask` con lo stesso codice (per "Applica"), fuori dal callback. */
#ifndef MATDRUM_FX_H
#define MATDRUM_FX_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

enum { MD_GATE, MD_TRANS, MD_EQ, MD_COMP, MD_DRIVE, MD_STAGES };
#define MD_MAXP 18
/* stadi che si applicano ai campioni (Statica) con lo stesso risultato: solo i lineari in testa (l'EQ). Gate,
 * transient e saturazione no: sul bus i colpi si sovrappongono e la velocity cambia, sul colpo isolato suonerebbero
 * diversi (provato: -8 dB di differenza). */
#define MD_BAKEABLE (1 << MD_EQ)

typedef struct md_chain md_chain;

md_chain *md_chain_new(double fs);
void md_chain_free(md_chain *c);
int md_chain_nparams(int stage);
void md_chain_set(md_chain *c, int stage, const double *p, int np);
void md_chain_enable(md_chain *c, int stage, int on);
int md_chain_enabled(const md_chain *c, int stage);
/* stadi accesi che non sono neutri (quelli che cambiano il suono) */
int md_chain_active_mask(md_chain *c);
/* In place. `skip` = maschera di stadi da saltare (quelli gia' applicati ai campioni). */
void md_chain_process(md_chain *c, float *L, float *R, uint32_t n, int skip);
/* Riduzione di guadagno dell'ultimo blocco in dB (<= 0) di gate o compressore, per i meter. */
float md_chain_gr(md_chain *c, int stage);
/* Coefficienti dell'EQ subito al valore finale (senza rampa) e stato azzerato: per prove e all'avvio. */
void md_chain_snap(md_chain *c);
/* Thread audio, bus muto: coefficienti nuovi subito (senza rampa: non c'e' audio che possa fare click). */
void md_chain_quiet(md_chain *c);
/* Copia i parametri e gli interruttori di `src` su una catena nuova a `fs` (per il bake): da liberare. */
md_chain *md_chain_clone(const md_chain *src, double fs);
/* Colpo isolato: in (n frame, ch canali interlacciati) -> out (outn frame >= n: la coda), stadi di `mask`. */
void md_bake(md_chain *fresh, const float *in, uint32_t n, int ch, float *out, uint32_t outn, int mask);

#ifdef __cplusplus
}
#endif
#endif
