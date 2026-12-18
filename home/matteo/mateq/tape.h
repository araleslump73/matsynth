/* tape.h - cuore di matape: suona le tracce audio (ognuna con piu' clip) e registra l'ingresso. Legge e scrive
 * i WAV a pezzi sulla SD, allinea le clip sulla timeline del brano (loop compreso) in un buffer circolare e le
 * somma in stereo. Niente JACK: la prova offline e' matape_selftest.c.
 *
 * Due thread: il "disco" chiama tape_fill e rec_drain (unico a toccare i file), l'audio chiama tape_mix/tape_skip
 * e rec_push (nessuna allocazione, nessun I/O, nessun blocco). In mezzo buffer circolari con un solo scrittore e
 * un solo lettore. In riproduzione un fotogramma contiene i campioni stereo a 16 bit di TUTTE le tracce, che quindi
 * restano allineate per costruzione. EQ (3 bande, eq.h, uno per traccia), volume e muto si applicano alla somma e
 * hanno effetto subito.
 *
 * Una clip e' un tratto di un file: comincia a `start` sulla timeline, suona `len` fotogrammi a partire da `in`.
 * Su una traccia le clip non si sovrappongono. I bordi tagliati (non l'inizio e la fine del file) si sfumano
 * (TAPE_FADE); due clip che continuano
 * lo stesso file (dopo un Dividi) si attaccano senza sfumatura.
 *
 * I file restano sulla SD: in memoria ci sono solo i buffer (4 MB per suonare, 1 MB per registrare). */
#ifndef MATSYNTH_TAPE_H
#define MATSYNTH_TAPE_H

#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "peq.h"
#include "wav.h"

#define TAPE_SLOTS 8
#define TAPE_CLIPS 64                               /* per traccia */
#define TAPE_FILES 256                              /* file aperti insieme */
#define TAPE_RING_FRAMES (1u << 17)                 /* 2,7 s a 48 kHz; potenza di due */
#define TAPE_CHUNK 4096u                            /* fotogrammi letti per volta */
#define TAPE_WIDTH (TAPE_SLOTS * 2)                 /* campioni per fotogramma del buffer */
#define TAPE_FADE 144                               /* 3 ms a 48 kHz */
#define TAPE_AUX 4                                  /* bus di send verso gli effetti */
#define TAPE_EQ_BLOCK 256u                          /* fotogrammi filtrati per volta */
#define REC_FRAMES (1u << 18)                       /* 5,5 s: la SD puo' fermarsi */

typedef struct {
    char *path;                                     /* NULL = posto libero */
    int fd, channels, users;
    int64_t data_off, frames;
} tape_file_t;

typedef struct {
    int file;                                       /* indice in tape_t.files */
    int64_t start, in, len;
    int fade_in, fade_out;
} tape_clip_t;

typedef struct {
    int16_t *ring;
    atomic_uint head, tail;                         /* fotogrammi scritti / letti (contatori che si avvolgono) */
    tape_file_t files[TAPE_FILES];
    tape_clip_t clips[TAPE_SLOTS][TAPE_CLIPS];
    int n_clips[TAPE_SLOTS];                        /* cambia solo con il lato audio fermo */
    int64_t pos;                                    /* prossimo fotogramma della timeline da preparare */
    int64_t loop_start, loop_end;                   /* loop_end <= loop_start = nessun loop */
    _Atomic float gain[TAPE_SLOTS];                 /* volume voluto (0 = muta) */
    float now[TAPE_SLOTS];                          /* volume applicato (lato audio), per le rampe */
    _Atomic float send[TAPE_SLOTS][TAPE_AUX];       /* livello verso il bus (0..1), dopo volume ed EQ; 0 = niente */
    float send_now[TAPE_SLOTS][TAPE_AUX];           /* livello applicato (lato audio), per le rampe */
    peq_t eq[TAPE_SLOTS];                           /* si imposta con peq_set (o peq_set_legacy) */
    float *dir[TAPE_SLOTS * 2];                     /* (lato audio) uscita diretta L/R della traccia in questo periodo: la
                                                     * imposta chi chiama prima di mixare; NULL = nel mix l/r */
    /* Ascolto dell'ingresso (traccia armata): passa per volume, EQ e send della traccia `in_slot`. EQ a parte (stessi
     * valori di eq[]): la traccia puo' suonare anche le sue clip nello stesso momento. */
    atomic_int in_slot;                             /* traccia che ascolta l'ingresso, -1 = nessuna */
    atomic_int in_stereo;                           /* 0 = mono: in_L su entrambi i lati */
    int in_cur;                                     /* (lato audio) traccia in ascolto al periodo prima */
    float in_now;                                   /* (lato audio) volume applicato all'ingresso, per le rampe */
    float in_send_now[TAPE_AUX];
    peq_t in_eq[TAPE_SLOTS];
    uint32_t deficit;                              /* (lato audio) fotogrammi mancati da scartare per restare a tempo */
    atomic_ulong underruns;                         /* fotogrammi suonati come silenzio perche' il disco era in ritardo */
    int16_t io[TAPE_CHUNK * 2];                     /* appoggio della lettura (lato disco) */
} tape_t;

/* EQ parametrico di una traccia (suono e ingresso insieme); i valori mancanti prendono PEQ_DEFAULT. */
static inline void tape_set_peq(tape_t *t, int i, double fs, const double *v, int np) {
    peq_set(&t->eq[i], fs, v, np);
    peq_set(&t->in_eq[i], fs, v, np);
}

static inline int tape_init(tape_t *t) {
    memset(t, 0, sizeof *t);
    t->ring = calloc(TAPE_RING_FRAMES, TAPE_WIDTH * sizeof(int16_t));
    for (int i = 0; i < TAPE_SLOTS; i++) {
        atomic_store(&t->gain[i], 1.0f);
        t->now[i] = 1.0f;
        peq_init(&t->eq[i]);
        peq_init(&t->in_eq[i]);
    }
    atomic_store(&t->in_slot, -1);
    t->in_cur = -1;
    return t->ring ? 0 : -1;
}

static inline void tape_clear(tape_t *t, int i) {
    for (int k = 0; k < t->n_clips[i]; k++) {
        tape_file_t *f = &t->files[t->clips[i][k].file];
        if (--f->users == 0) {
            close(f->fd);
            free(f->path);
            f->path = NULL;
        }
    }
    t->n_clips[i] = 0;
}

static inline void tape_free(tape_t *t) {
    for (int i = 0; i < TAPE_SLOTS; i++) tape_clear(t, i);
    free(t->ring);
    t->ring = NULL;
}

static inline uint32_t tape_le16(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8; }
static inline uint32_t tape_le32(const uint8_t *p) { return tape_le16(p) | tape_le16(p + 2) << 16; }

/* Apre un WAV PCM 16 bit mono o stereo (`rate` 0 = qualunque frequenza). -> NULL se riuscito, altrimenti il motivo.
 * I blocchi del WAV si scorrono: sox e lame possono metterne altri prima dei campioni. */
static inline const char *tape_open_wav(const char *path, uint32_t rate, tape_file_t *out, uint32_t *rate_out) {
    uint8_t h[40];
    int fd = open(path, O_RDONLY);
    if (fd < 0) return "file non apribile";
    struct stat sb;
    const char *why = "non e' un WAV";
    int channels = 0;
    if (fstat(fd, &sb) || pread(fd, h, 12, 0) != 12 || memcmp(h, "RIFF", 4) || memcmp(h + 8, "WAVE", 4)) goto fail;
    int64_t off = 12;
    for (int n = 0; n < 64; n++) {
        if (pread(fd, h, 8, off) != 8) break;
        uint32_t size = tape_le32(h + 4);
        if (!memcmp(h, "fmt ", 4)) {
            why = "formato WAV non supportato";
            size_t want = size < sizeof h ? size : sizeof h;
            if (want < 16 || pread(fd, h, want, off + 8) != (ssize_t)want) goto fail;
            uint32_t tag = tape_le16(h), ch = tape_le16(h + 2), bits = tape_le16(h + 14);
            if (tag == 0xFFFE && want >= 26) tag = tape_le16(h + 24);       /* WAVE_FORMAT_EXTENSIBLE */
            if (tag != 1 || bits != 16 || (ch != 1 && ch != 2)) goto fail;
            why = "frequenza diversa da quella della scheda";
            if (rate && tape_le32(h + 4) != rate) goto fail;
            if (rate_out) *rate_out = tape_le32(h + 4);
            channels = (int)ch;
            why = "WAV senza campioni";
        } else if (!memcmp(h, "data", 4)) {
            if (!channels) { why = "WAV senza intestazione del formato"; goto fail; }
            int64_t bytes = size;
            if (bytes > sb.st_size - off - 8) bytes = sb.st_size - off - 8; /* file troncato o lunghezza ignota */
            out->fd = fd;
            out->channels = channels;
            out->data_off = off + 8;
            out->frames = bytes / (2 * channels);
            posix_fadvise(fd, 0, 0, POSIX_FADV_SEQUENTIAL);
            return NULL;
        }
        off += 8 + (int64_t)size + (size & 1);
    }
fail:
    close(fd);
    return why;
}

/* Aggiunge una clip alla traccia i (fotogrammi). Dopo l'ultima clip della traccia chiamare tape_join. */
static inline const char *tape_add_clip(tape_t *t, int i, const char *path, int64_t start, int64_t in, int64_t len,
                                        uint32_t rate) {
    if (t->n_clips[i] >= TAPE_CLIPS) return "troppe clip sulla traccia";
    int slot = -1, empty = -1;
    for (int f = 0; f < TAPE_FILES; f++) {
        if (t->files[f].path && !strcmp(t->files[f].path, path)) { slot = f; break; }
        if (!t->files[f].path && empty < 0) empty = f;
    }
    if (slot < 0) {
        if (empty < 0) return "troppi file aperti";
        const char *why = tape_open_wav(path, rate, &t->files[empty], NULL);
        if (why) return why;
        t->files[empty].path = strdup(path);
        t->files[empty].users = 0;
        if (!t->files[empty].path) { close(t->files[empty].fd); return "memoria insufficiente"; }
        slot = empty;
    }
    t->files[slot].users++;
    /* si sfuma solo dove si e' tagliato: l'inizio e la fine del file restano com'erano (un colpo al primo istante
     * di un loop non deve perdere l'attacco) */
    t->clips[i][t->n_clips[i]++] = (tape_clip_t){ .file = slot, .start = start, .in = in, .len = len,
                                                  .fade_in = in > 0 ? TAPE_FADE : 0,
                                                  .fade_out = in + len < t->files[slot].frames - 2 ? TAPE_FADE : 0 };
    return NULL;
}

/* Le clip che continuano lo stesso file (attaccate a meno degli arrotondamenti) si saldano senza sfumature. */
static inline void tape_join(tape_t *t, int i) {
    for (int a = 0; a < t->n_clips[i]; a++) {
        tape_clip_t *x = &t->clips[i][a];
        for (int b = 0; b < t->n_clips[i]; b++) {
            tape_clip_t *y = &t->clips[i][b];
            if (a == b || x->file != y->file) continue;
            int64_t ds = y->start - (x->start + x->len), di = y->in - (x->in + x->len);
            if (ds < -2 || ds > 2 || di < -2 || di > 2) continue;
            y->len += y->start - (x->start + x->len);
            y->start = x->start + x->len;                           /* niente buco ne' doppione di un campione */
            y->in = x->in + x->len;
            x->fade_out = 0;
            y->fade_in = 0;
        }
    }
}

/* Il volume e l'EQ voluti valgono subito, senza rampa: per partire. Solo con il lato audio fermo (un volume o un muto
 * cambiati a trasporto fermo non devono far sentire il primo periodo con il valore di prima). */
static inline void tape_snap_gains(tape_t *t) {
    for (int i = 0; i < TAPE_SLOTS; i++) {
        t->now[i] = atomic_load(&t->gain[i]);
        for (int b = 0; b < TAPE_AUX; b++) t->send_now[i][b] = atomic_load(&t->send[i][b]);
        peq_snap(&t->eq[i]);
    }
}

/* Riparte da `pos`: svuota il buffer. Solo con il lato audio fermo. */
static inline void tape_reset(tape_t *t, int64_t pos) {
    if (t->loop_end > t->loop_start && pos >= t->loop_end) pos = t->loop_start;
    t->pos = pos;
    t->deficit = 0;
    atomic_store(&t->head, 0);
    atomic_store(&t->tail, 0);
    tape_snap_gains(t);
}

/* Il tratto di `clip` che cade nei `n` fotogrammi della timeline da `pos`, scritto nelle colonne della traccia i. */
static inline void tape_render_clip(tape_t *t, int i, const tape_clip_t *c, int16_t *frame, int64_t pos, uint32_t n) {
    const tape_file_t *f = &t->files[c->file];
    int64_t len = c->len;
    if (len > f->frames - c->in) len = f->frames - c->in;
    int64_t from = c->start > pos ? c->start - pos : 0;
    int64_t to = c->start + len - pos;
    if (to > (int64_t)n) to = n;
    if (from >= to) return;
    int64_t at = c->in + (pos + from - c->start);                    /* posizione nel file */
    size_t want = (size_t)(to - from), bytes = want * 2 * (size_t)f->channels;
    off_t off = (off_t)(f->data_off + at * 2 * f->channels);
    ssize_t got = pread(f->fd, t->io, bytes, off);
    size_t done = got > 0 ? (size_t)got / (2 * (size_t)f->channels) : 0;
    /* le pagine appena lette non servono piu': non devono spingere altro in swap */
    posix_fadvise(f->fd, off, (off_t)bytes, POSIX_FADV_DONTNEED);
    for (size_t j = 0; j < done; j++) {
        int64_t k = pos + from + (int64_t)j - c->start;              /* posizione dentro la clip */
        int32_t l = f->channels == 2 ? t->io[2 * j] : t->io[j];
        int32_t r = f->channels == 2 ? t->io[2 * j + 1] : t->io[j];
        if (k < c->fade_in) { l = (int32_t)(l * k / c->fade_in); r = (int32_t)(r * k / c->fade_in); }
        if (c->fade_out && len - 1 - k < c->fade_out) {
            int64_t left = len - 1 - k;
            l = (int32_t)(l * left / c->fade_out);
            r = (int32_t)(r * left / c->fade_out);
        }
        frame[(from + (int64_t)j) * TAPE_WIDTH + 2 * i] = (int16_t)l;     /* WAV little-endian, come la CPU del Pi */
        frame[(from + (int64_t)j) * TAPE_WIDTH + 2 * i + 1] = (int16_t)r;
    }
}

/* Lato disco: prepara al massimo un pezzo. -> fotogrammi aggiunti (0 = buffer pieno). */
static inline uint32_t tape_fill(tape_t *t) {
    uint32_t head = atomic_load(&t->head), tail = atomic_load(&t->tail);
    uint32_t space = TAPE_RING_FRAMES - (head - tail);
    if (space < TAPE_CHUNK) return 0;
    uint32_t at = head & (TAPE_RING_FRAMES - 1), n = TAPE_CHUNK;
    if (n > TAPE_RING_FRAMES - at) n = TAPE_RING_FRAMES - at;
    int looping = t->loop_end > t->loop_start;
    if (looping && t->pos < t->loop_end && (int64_t)n > t->loop_end - t->pos) n = (uint32_t)(t->loop_end - t->pos);
    int16_t *frame = t->ring + (size_t)at * TAPE_WIDTH;
    for (int i = 0; i < TAPE_SLOTS; i++) {
        if (!t->n_clips[i]) continue;                                 /* le tracce vuote non costano */
        for (uint32_t k = 0; k < n; k++) frame[k * TAPE_WIDTH + 2 * i] = frame[k * TAPE_WIDTH + 2 * i + 1] = 0;
        for (int c = 0; c < t->n_clips[i]; c++) tape_render_clip(t, i, &t->clips[i][c], frame, t->pos, n);
    }
    t->pos += n;
    if (looping && t->pos == t->loop_end) t->pos = t->loop_start;
    atomic_store(&t->head, head + n);
    return n;
}

/* Lato audio: scarta fino a `n` fotogrammi; quelli non ancora pronti si scarteranno appena arrivano. */
static inline void tape_skip(tape_t *t, uint32_t n) {
    uint32_t tail = atomic_load(&t->tail), avail = atomic_load(&t->head) - tail;
    uint32_t k = n < avail ? n : avail;
    atomic_store(&t->tail, tail + k);
    t->deficit += n - k;
}

/* Lato audio: somma `n` fotogrammi in l/r (che sovrascrive). `master0..master1`: rampa del volume d'insieme,
 * per fermarsi senza scatti. */
static inline void tape_mix(tape_t *t, float *l, float *r, uint32_t n, float master0, float master1);

/* Come tape_mix, e in piu' SOMMA (senza azzerarli: lo fa chi chiama) nei bus di send aux[2*b] / aux[2*b+1] (L/R) per
 * b < n_aux la traccia dopo volume ed EQ per il suo livello send[i][b] (rampa lineare sul blocco). Una traccia senza
 * send (livello 0 ora e al blocco prima) costa come prima: niente cicli in piu'. */
static inline void tape_mix_aux(tape_t *t, float *l, float *r, uint32_t n, float master0, float master1,
                                float *const *aux, int n_aux) {
    memset(l, 0, n * sizeof *l);
    memset(r, 0, n * sizeof *r);
    if (t->deficit) {                                               /* prima si recupera il ritardo accumulato */
        uint32_t d = t->deficit;
        t->deficit = 0;
        tape_skip(t, d);
    }
    uint32_t tail = atomic_load(&t->tail), avail = atomic_load(&t->head) - tail;
    uint32_t k = t->deficit ? 0 : n < avail ? n : avail;
    if (n_aux > TAPE_AUX) n_aux = TAPE_AUX;
    for (int i = 0; i < TAPE_SLOTS; i++) {
        float target = atomic_load(&t->gain[i]), g = t->now[i];
        t->now[i] = target;
        float s0[TAPE_AUX], sstep[TAPE_AUX];
        int sending = 0;
        for (int b = 0; b < TAPE_AUX; b++) {
            float st = atomic_load(&t->send[i][b]);
            s0[b] = t->send_now[i][b];
            sstep[b] = (st - s0[b]) / (float)n;
            t->send_now[i][b] = st;
            if (b < n_aux && (st > 0.0f || s0[b] > 0.0f)) sending = 1;
        }
        if (!t->n_clips[i] || (g == 0.0f && target == 0.0f)) {            /* le clip cambiano solo a fermo */
            peq_clear_state(&t->eq[i]);
            continue;
        }
        float step = (target - g) / (float)n, m = master0, mstep = (master1 - master0) / (float)n;
        float *ol = t->dir[2 * i] ? t->dir[2 * i] : l, *or_ = t->dir[2 * i] ? t->dir[2 * i + 1] : r;   /* uscita diretta o mix */
        if (!sending && peq_idle(&t->eq[i])) {                           /* EQ piatto, niente send: somma diretta */
            for (uint32_t j = 0; j < k; j++) {
                const int16_t *f = t->ring + (size_t)((tail + j) & (TAPE_RING_FRAMES - 1)) * TAPE_WIDTH;
                float v = g * m * (1.0f / 32768.0f);
                ol[j] += v * f[2 * i];
                or_[j] += v * f[2 * i + 1];
                g += step;
                m += mstep;
            }
            continue;
        }
        int flat = peq_idle(&t->eq[i]);
        float el[TAPE_EQ_BLOCK], er[TAPE_EQ_BLOCK];                      /* prima l'EQ, poi il volume */
        for (uint32_t done = 0; done < k;) {
            uint32_t c = k - done < TAPE_EQ_BLOCK ? k - done : TAPE_EQ_BLOCK;
            for (uint32_t j = 0; j < c; j++) {
                const int16_t *f = t->ring + (size_t)((tail + done + j) & (TAPE_RING_FRAMES - 1)) * TAPE_WIDTH;
                el[j] = f[2 * i] * (1.0f / 32768.0f);
                er[j] = f[2 * i + 1] * (1.0f / 32768.0f);
            }
            if (!flat) peq_process(&t->eq[i], el, er, el, er, c);
            for (uint32_t j = 0; j < c; j++) {
                float v = g * m;
                ol[done + j] += v * el[j];
                or_[done + j] += v * er[j];
                g += step;
                m += mstep;
            }
            if (sending) {
                /* post-fader: il segnale e' gia' con volume e master; il livello send e' una rampa a parte */
                float gg = g - step * (float)c, mm = m - mstep * (float)c;
                for (int b = 0; b < n_aux; b++) {
                    if (s0[b] <= 0.0f && sstep[b] <= 0.0f && s0[b] + sstep[b] * (float)n <= 0.0f) continue;
                    float *al = aux[2 * b] + done, *ar = aux[2 * b + 1] + done;
                    float gb = gg, mb = mm;
                    for (uint32_t j = 0; j < c; j++) {
                        float v = gb * mb * (s0[b] + sstep[b] * (float)(done + j));
                        al[j] += v * el[j];
                        ar[j] += v * er[j];
                        gb += step;
                        mb += mstep;
                    }
                }
            }
            done += c;
        }
    }
    atomic_store(&t->tail, tail + k);
    if (k < n) {
        t->deficit += n - k;
        atomic_fetch_add(&t->underruns, n - k);
    }
}

/* Ascolto dell'ingresso: SOMMA in l/r (e nei bus aux come tape_mix_aux) l'ingresso il/ir per volume, EQ e send della
 * traccia in_slot, a trasporto fermo o in moto. Rampe su volume e send: armare o disarmare non fa scatti (si parte e si
 * finisce da zero). il/ir non devono coincidere con l/r. */
static inline void tape_input(tape_t *t, const float *il, const float *ir, float *l, float *r, uint32_t n,
                              float *const *aux, int n_aux) {
    int slot = atomic_load(&t->in_slot);
    if (slot < -1 || slot >= TAPE_SLOTS) slot = -1;
    if (n_aux > TAPE_AUX) n_aux = TAPE_AUX;
    int cur = t->in_cur;
    if (cur >= 0 && slot != cur && t->in_now == 0.0f) {             /* la vecchia traccia e' sfumata: si cambia */
        peq_clear_state(&t->in_eq[cur]);
        for (int b = 0; b < TAPE_AUX; b++) t->in_send_now[b] = 0.0f;
        t->in_cur = cur = -1;
    }
    if (cur < 0) {
        if (slot < 0) return;                                       /* niente in ascolto: zero cicli */
        t->in_cur = cur = slot;
        t->in_now = 0.0f;
        peq_snap(&t->in_eq[cur]);
    }
    /* finche' la traccia e' quella giusta si va al suo volume; altrimenti si sfuma a zero (poi si cambia) */
    int live = slot == cur;
    float g = t->in_now, target = live ? atomic_load(&t->gain[cur]) : 0.0f;
    float step = (target - g) / (float)n;
    t->in_now = target;
    float s0[TAPE_AUX], sstep[TAPE_AUX];
    int sending = 0;
    for (int b = 0; b < TAPE_AUX; b++) {
        float st = live ? atomic_load(&t->send[cur][b]) : 0.0f;
        s0[b] = t->in_send_now[b];
        sstep[b] = (st - s0[b]) / (float)n;
        t->in_send_now[b] = st;
        if (b < n_aux && (st > 0.0f || s0[b] > 0.0f)) sending = 1;
    }
    if (g == 0.0f && target == 0.0f && !sending) {
        peq_clear_state(&t->in_eq[cur]);
        return;
    }
    const float *src_r = atomic_load(&t->in_stereo) ? ir : il;
    float *ol = t->dir[2 * cur] ? t->dir[2 * cur] : l, *or_ = t->dir[2 * cur] ? t->dir[2 * cur + 1] : r;
    float el[TAPE_EQ_BLOCK], er[TAPE_EQ_BLOCK];
    for (uint32_t done = 0; done < n;) {
        uint32_t c = n - done < TAPE_EQ_BLOCK ? n - done : TAPE_EQ_BLOCK;
        memcpy(el, il + done, c * sizeof *el);
        memcpy(er, src_r + done, c * sizeof *er);
        if (!peq_idle(&t->in_eq[cur])) peq_process(&t->in_eq[cur], el, er, el, er, c);
        float gg = g;
        for (uint32_t j = 0; j < c; j++) {
            ol[done + j] += g * el[j];
            or_[done + j] += g * er[j];
            g += step;
        }
        if (sending)
            for (int b = 0; b < n_aux; b++) {
                if (s0[b] <= 0.0f && s0[b] + sstep[b] * (float)n <= 0.0f) continue;
                float *al = aux[2 * b] + done, *ar = aux[2 * b + 1] + done, gb = gg;
                for (uint32_t j = 0; j < c; j++) {
                    float v = gb * (s0[b] + sstep[b] * (float)(done + j));
                    al[j] += v * el[j];
                    ar[j] += v * er[j];
                    gb += step;
                }
            }
        done += c;
    }
}

static inline void tape_mix(tape_t *t, float *l, float *r, uint32_t n, float master0, float master1) {
    tape_mix_aux(t, l, r, n, master0, master1, NULL, 0);
}

/* ══════════════════ Registrazione ══════════════════ */

typedef struct {
    int16_t *ring;                                  /* fotogrammi stereo; in mono si scrive solo il sinistro */
    atomic_uint head, tail;
    atomic_ulong dropped;
    _Atomic float peak;                             /* massimo di tutta la ripresa */
    FILE *file;
    int channels;
    uint32_t rate;
    uint64_t frames;                                /* gia' scritti nel file */
    int failed;
} rec_t;

static inline int rec_init(rec_t *r) {
    memset(r, 0, sizeof *r);
    r->ring = calloc(REC_FRAMES, 2 * sizeof(int16_t));
    return r->ring ? 0 : -1;
}

/* Intestazione WAV PCM 16 bit con `channels` canali. */
static inline void rec_header(uint8_t h[WAV_HEADER_BYTES], uint32_t rate, int channels, uint32_t frames) {
    wav_header(h, rate, 0);
    uint32_t block = 2u * (uint32_t)channels, data = frames * block;
    wav_le32(h + 4, 36 + data);
    wav_le16(h + 22, (uint16_t)channels);
    wav_le32(h + 28, rate * block);
    wav_le16(h + 32, (uint16_t)block);
    wav_le32(h + 40, data);
}

/* Lato disco, con il lato audio fermo. -> 0 bene. */
static inline int rec_open(rec_t *r, const char *path, int channels, uint32_t rate) {
    uint8_t h[WAV_HEADER_BYTES];
    atomic_store(&r->head, 0);
    atomic_store(&r->tail, 0);
    atomic_store(&r->dropped, 0);
    atomic_store(&r->peak, 0.0f);
    r->frames = 0;
    r->failed = 0;
    r->channels = channels;
    r->rate = rate;
    r->file = fopen(path, "wb");
    if (!r->file) return -1;
    rec_header(h, rate, channels, 0);
    if (fwrite(h, 1, sizeof h, r->file) != sizeof h) { fclose(r->file); r->file = NULL; return -1; }
    return 0;
}

static inline int16_t rec_sample(float x) {
    if (x != x) return 0;
    float v = x * 32767.0f;
    if (v > 32767.0f) v = 32767.0f;
    if (v < -32768.0f) v = -32768.0f;
    return (int16_t)v;
}

/* Lato audio: aggiunge n fotogrammi (l/r NULL = silenzio, per i fotogrammi mancati all'inizio). */
static inline void rec_push(rec_t *r, const float *l, const float *rr, uint32_t n) {
    uint32_t head = atomic_load(&r->head), space = REC_FRAMES - (head - atomic_load(&r->tail));
    if (n > space) {                                /* disco troppo lento: si perde il blocco, non l'audio */
        atomic_fetch_add(&r->dropped, n);
        return;
    }
    float peak = atomic_load(&r->peak);
    for (uint32_t k = 0; k < n; k++) {
        uint32_t at = (head + k) & (REC_FRAMES - 1);
        float a = l ? l[k] : 0.0f, b = rr ? rr[k] : a;
        r->ring[2 * at] = rec_sample(a);
        r->ring[2 * at + 1] = rec_sample(b);
        float m = a < 0 ? -a : a;
        float m2 = r->channels == 2 ? (b < 0 ? -b : b) : 0.0f;
        if (m2 > m) m = m2;
        if (m > peak) peak = m;
    }
    atomic_store(&r->peak, peak);
    atomic_store(&r->head, head + n);
}

/* Lato disco: dal buffer al file. */
static inline void rec_drain(rec_t *r) {
    int16_t out[512 * 2];
    while (r->file) {
        uint32_t tail = atomic_load(&r->tail), avail = atomic_load(&r->head) - tail;
        if (!avail) return;
        uint32_t n = avail < 512 ? avail : 512;
        for (uint32_t k = 0; k < n; k++) {
            uint32_t at = (tail + k) & (REC_FRAMES - 1);
            if (r->channels == 2) { out[2 * k] = r->ring[2 * at]; out[2 * k + 1] = r->ring[2 * at + 1]; }
            else out[k] = r->ring[2 * at];
        }
        if (!r->failed && fwrite(out, 2u * (size_t)r->channels, n, r->file) != n) r->failed = 1;
        if (!r->failed) r->frames += n;
        atomic_store(&r->tail, tail + n);
    }
}

/* Chiude il file (con il lato audio fermo). -> 0 bene. */
static inline int rec_close(rec_t *r) {
    uint8_t h[WAV_HEADER_BYTES];
    if (!r->file) return -1;
    rec_drain(r);
    rec_header(h, r->rate, r->channels, (uint32_t)r->frames);
    if (fseek(r->file, 0, SEEK_SET) || fwrite(h, 1, sizeof h, r->file) != sizeof h) r->failed = 1;
    if (fclose(r->file)) r->failed = 1;
    r->file = NULL;
    return r->failed ? -1 : 0;
}

/* ══════════════════ Picchi per la forma d'onda ══════════════════ */

/* Un byte (0..255) per ogni centesimo di secondo: il massimo in valore assoluto dei canali. -> 0 bene. */
static inline int tape_peaks(const char *wav, const char *out) {
    tape_file_t f = { 0 };
    uint32_t rate = 0;
    if (tape_open_wav(wav, 0, &f, &rate) || rate < 100) return -1;
    FILE *o = fopen(out, "wb");
    if (!o) { close(f.fd); return -1; }
    int16_t buf[4096];
    uint32_t bucket = rate / 100, in_bucket = 0;
    int peak = 0, bad = 0;
    for (int64_t done = 0; done < f.frames;) {
        int64_t n = 4096 / f.channels;
        if (n > f.frames - done) n = f.frames - done;
        ssize_t got = pread(f.fd, buf, (size_t)n * 2 * (size_t)f.channels, (off_t)(f.data_off + done * 2 * f.channels));
        if (got <= 0) break;
        int64_t read = got / (2 * f.channels);
        for (int64_t k = 0; k < read; k++) {
            for (int c = 0; c < f.channels; c++) {
                int v = buf[k * f.channels + c];
                if (v < 0) v = -v;
                if (v > peak) peak = v;
            }
            if (++in_bucket == bucket) {
                if (fputc(peak >= 32640 ? 255 : peak >> 7, o) == EOF) bad = 1;
                peak = 0;
                in_bucket = 0;
            }
        }
        done += read;
    }
    if (in_bucket && fputc(peak >= 32640 ? 255 : peak >> 7, o) == EOF) bad = 1;
    close(f.fd);
    if (fclose(o)) bad = 1;
    return bad ? -1 : 0;
}

#endif
