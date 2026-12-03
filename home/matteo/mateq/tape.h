/* tape.h - cuore di matape, il lettore delle tracce audio: legge i WAV a pezzi dalla SD, li allinea sulla
 * timeline del brano (loop compreso) in un buffer circolare e li somma in stereo. Niente JACK: la prova
 * offline e' matape_selftest.c.
 *
 * Due thread: il "disco" chiama tape_fill (unico a leggere i file), l'audio chiama tape_mix/tape_skip (nessuna
 * allocazione, nessun I/O, nessun blocco). In mezzo un buffer circolare con un solo scrittore e un solo lettore:
 * un fotogramma della timeline contiene i campioni stereo a 16 bit di TUTTE le tracce, che quindi restano
 * allineate per costruzione. Volume e muto si applicano alla somma e hanno effetto subito.
 *
 * Il file audio resta sulla SD: in memoria c'e' solo il buffer (TAPE_RING_FRAMES * 32 byte = 4 MB). */
#ifndef MATSYNTH_TAPE_H
#define MATSYNTH_TAPE_H

#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define TAPE_SLOTS 8
#define TAPE_RING_FRAMES (1u << 17)                 /* 2,7 s a 48 kHz; potenza di due */
#define TAPE_CHUNK 4096u                            /* fotogrammi letti per volta */
#define TAPE_WIDTH (TAPE_SLOTS * 2)                 /* campioni per fotogramma del buffer */

typedef struct {
    int fd;                                         /* -1 = traccia vuota */
    int channels;                                   /* 1 o 2 */
    int64_t data_off;                               /* inizio dei campioni nel file */
    int64_t frames;                                 /* durata del file */
    int64_t start;                                  /* posizione sulla timeline (< 0: l'inizio del file si salta) */
} tape_slot_t;

typedef struct {
    int16_t *ring;
    atomic_uint head, tail;                         /* fotogrammi scritti / letti (contatori che si avvolgono) */
    tape_slot_t slot[TAPE_SLOTS];
    int64_t pos;                                    /* prossimo fotogramma della timeline da preparare */
    int64_t loop_start, loop_end;                   /* loop_end <= loop_start = nessun loop */
    _Atomic float gain[TAPE_SLOTS];                 /* volume voluto (0 = muta) */
    float now[TAPE_SLOTS];                          /* volume applicato (lato audio), per le rampe */
    uint32_t deficit;                               /* (lato audio) fotogrammi mancati da scartare per restare a tempo */
    atomic_ulong underruns;                         /* fotogrammi suonati come silenzio perche' il disco era in ritardo */
    int16_t io[TAPE_CHUNK * 2];                     /* appoggio della lettura (lato disco) */
} tape_t;

static inline int tape_init(tape_t *t) {
    memset(t, 0, sizeof *t);
    t->ring = calloc(TAPE_RING_FRAMES, TAPE_WIDTH * sizeof(int16_t));
    for (int i = 0; i < TAPE_SLOTS; i++) {
        t->slot[i].fd = -1;
        atomic_store(&t->gain[i], 1.0f);
        t->now[i] = 1.0f;
    }
    return t->ring ? 0 : -1;
}

static inline void tape_unload(tape_t *t, int i) {
    if (t->slot[i].fd >= 0) close(t->slot[i].fd);
    t->slot[i] = (tape_slot_t){ .fd = -1 };
}

static inline void tape_free(tape_t *t) {
    for (int i = 0; i < TAPE_SLOTS; i++) tape_unload(t, i);
    free(t->ring);
    t->ring = NULL;
}

static inline uint32_t tape_le16(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8; }
static inline uint32_t tape_le32(const uint8_t *p) { return tape_le16(p) | tape_le16(p + 2) << 16; }

/* Apre un WAV PCM 16 bit mono o stereo alla frequenza `rate` nella traccia i, a `start` fotogrammi.
 * -> NULL se riuscito, altrimenti il motivo (la traccia resta vuota). I blocchi del WAV si scorrono: sox e
 * lame possono metterne altri prima dei campioni. */
static inline const char *tape_load(tape_t *t, int i, const char *path, int64_t start, uint32_t rate) {
    uint8_t h[40];
    tape_unload(t, i);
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
            if (tape_le32(h + 4) != rate) goto fail;
            channels = (int)ch;
            why = "WAV senza campioni";
        } else if (!memcmp(h, "data", 4)) {
            if (!channels) { why = "WAV senza intestazione del formato"; goto fail; }
            int64_t bytes = size;
            if (bytes > sb.st_size - off - 8) bytes = sb.st_size - off - 8; /* file troncato o lunghezza ignota */
            t->slot[i] = (tape_slot_t){ .fd = fd, .channels = channels, .data_off = off + 8,
                                        .frames = bytes / (2 * channels), .start = start };
            posix_fadvise(fd, 0, 0, POSIX_FADV_SEQUENTIAL);
            return NULL;
        }
        off += 8 + (int64_t)size + (size & 1);
    }
fail:
    close(fd);
    return why;
}

/* Il volume voluto vale subito, senza rampa: per partire. Solo con il lato audio fermo (un volume o un muto
 * cambiati a trasporto fermo non devono far sentire il primo periodo con il valore di prima). */
static inline void tape_snap_gains(tape_t *t) {
    for (int i = 0; i < TAPE_SLOTS; i++) t->now[i] = atomic_load(&t->gain[i]);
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

/* Scrive in `frame` (dal canale della traccia i) i `n` fotogrammi della timeline che cominciano a `pos`. */
static inline void tape_render_slot(tape_t *t, int i, int16_t *frame, int64_t pos, uint32_t n) {
    tape_slot_t *s = &t->slot[i];
    uint32_t done = 0, from = 0;
    int64_t at = pos - s->start;                                    /* posizione nel file del primo fotogramma */
    if (s->fd >= 0) {
        if (at < 0) from = -at < (int64_t)n ? (uint32_t)-at : n;
        int64_t left = s->frames - (at + from);
        uint32_t want = left <= 0 ? 0 : left < (int64_t)(n - from) ? (uint32_t)left : n - from;
        if (want) {
            size_t bytes = (size_t)want * 2 * (size_t)s->channels;
            off_t off = (off_t)(s->data_off + (at + from) * 2 * s->channels);
            ssize_t got = pread(s->fd, t->io, bytes, off);
            done = got > 0 ? (uint32_t)((size_t)got / (2 * (size_t)s->channels)) : 0;
            /* le pagine appena lette non servono piu': non devono spingere altro in swap */
            posix_fadvise(s->fd, off, (off_t)bytes, POSIX_FADV_DONTNEED);
        }
    }
    for (uint32_t k = 0; k < n; k++) {
        int16_t l = 0, r = 0;
        if (k >= from && k < from + done) {
            uint32_t j = k - from;
            if (s->channels == 2) { l = t->io[2 * j]; r = t->io[2 * j + 1]; }
            else l = r = t->io[j];
        }
        frame[k * TAPE_WIDTH + 2 * i] = l;                          /* WAV little-endian, come la CPU del Pi */
        frame[k * TAPE_WIDTH + 2 * i + 1] = r;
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
    for (int i = 0; i < TAPE_SLOTS; i++)
        if (t->slot[i].fd >= 0) tape_render_slot(t, i, frame, t->pos, n);     /* le vuote non costano */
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
static inline void tape_mix(tape_t *t, float *l, float *r, uint32_t n, float master0, float master1) {
    memset(l, 0, n * sizeof *l);
    memset(r, 0, n * sizeof *r);
    if (t->deficit) {                                               /* prima si recupera il ritardo accumulato */
        uint32_t d = t->deficit;
        t->deficit = 0;
        tape_skip(t, d);
    }
    uint32_t tail = atomic_load(&t->tail), avail = atomic_load(&t->head) - tail;
    uint32_t k = t->deficit ? 0 : n < avail ? n : avail;
    for (int i = 0; i < TAPE_SLOTS; i++) {
        float target = atomic_load(&t->gain[i]), g = t->now[i];
        t->now[i] = target;
        if (t->slot[i].fd < 0 || (g == 0.0f && target == 0.0f)) continue;     /* le tracce cambiano solo a fermo */
        float step = (target - g) / (float)n, m = master0, mstep = (master1 - master0) / (float)n;
        for (uint32_t j = 0; j < k; j++) {
            const int16_t *f = t->ring + (size_t)((tail + j) & (TAPE_RING_FRAMES - 1)) * TAPE_WIDTH;
            float v = g * m * (1.0f / 32768.0f);
            l[j] += v * f[2 * i];
            r[j] += v * f[2 * i + 1];
            g += step;
            m += mstep;
        }
    }
    atomic_store(&t->tail, tail + k);
    if (k < n) {
        t->deficit += n - k;
        atomic_fetch_add(&t->underruns, n - k);
    }
}

#endif
