/* listen_ogg.h - il minimo di Ogg e Opus per lo stream di matlisten (RFC 3533, RFC 7845), senza libogg.
 * Funzioni pure: le prova listen_ogg_selftest.c. */
#ifndef LISTEN_OGG_H
#define LISTEN_OGG_H
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define OGG_BOS 0x02
#define OGG_EOS 0x04
#define OGG_MAX_SEGS 255
#define OGG_MAX_PAGE (27 + OGG_MAX_SEGS + OGG_MAX_SEGS * 255)
#define OPUS_HEAD_BYTES 19

typedef struct { uint32_t serial, seq; } ogg_stream_t;

static inline void ogg_stream_init(ogg_stream_t *s, uint32_t serial) { s->serial = serial; s->seq = 0; }

/* CRC di Ogg: polinomio 0x04c11db7, valore iniziale 0, senza riflessione. */
static inline uint32_t ogg_crc(const uint8_t *p, size_t n) {
    static uint32_t table[256];
    static int ready;
    if (!ready) {
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t r = i << 24;
            for (int k = 0; k < 8; k++) r = r & 0x80000000u ? (r << 1) ^ 0x04c11db7u : r << 1;
            table[i] = r;
        }
        ready = 1;
    }
    uint32_t crc = 0;
    for (size_t i = 0; i < n; i++) crc = (crc << 8) ^ table[((crc >> 24) ^ p[i]) & 0xff];
    return crc;
}

static inline void ogg_le32(uint8_t *p, uint32_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24); }

/* Una pagina con `n` pacchetti interi (la somma dei segmenti deve stare in 255). -> byte scritti in `out`
 * (almeno OGG_MAX_PAGE), 0 se i pacchetti non ci stanno. */
static inline size_t ogg_page(ogg_stream_t *s, uint8_t *out, const uint8_t *const *pk, const int *len, int n,
                              uint64_t granule, int flags) {
    int segs = 0;
    for (int i = 0; i < n; i++) segs += len[i] / 255 + 1;
    if (segs > OGG_MAX_SEGS) return 0;
    memcpy(out, "OggS", 4);
    out[4] = 0;
    out[5] = (uint8_t)flags;
    ogg_le32(out + 6, (uint32_t)granule);
    ogg_le32(out + 10, (uint32_t)(granule >> 32));
    ogg_le32(out + 14, s->serial);
    ogg_le32(out + 18, s->seq++);
    ogg_le32(out + 22, 0);
    out[26] = (uint8_t)segs;
    size_t at = 27;
    for (int i = 0; i < n; i++) {
        for (int k = len[i]; k >= 255; k -= 255) out[at++] = 255;
        out[at++] = (uint8_t)(len[i] % 255);
    }
    for (int i = 0; i < n; i++) { memcpy(out + at, pk[i], (size_t)len[i]); at += (size_t)len[i]; }
    ogg_le32(out + 22, ogg_crc(out, at));
    return at;
}

/* Intestazione OpusHead (famiglia 0: mono o stereo). -> OPUS_HEAD_BYTES */
static inline size_t opus_head(uint8_t *out, int channels, uint16_t pre_skip, uint32_t input_rate) {
    memcpy(out, "OpusHead", 8);
    out[8] = 1;
    out[9] = (uint8_t)channels;
    out[10] = (uint8_t)pre_skip;
    out[11] = (uint8_t)(pre_skip >> 8);
    ogg_le32(out + 12, input_rate);
    out[16] = 0;
    out[17] = 0;
    out[18] = 0;
    return OPUS_HEAD_BYTES;
}

/* OpusTags senza commenti. -> byte scritti, 0 se `cap` non basta. */
static inline size_t opus_tags(uint8_t *out, size_t cap, const char *vendor) {
    size_t v = strlen(vendor), n = 8 + 4 + v + 4;
    if (n > cap) return 0;
    memcpy(out, "OpusTags", 8);
    ogg_le32(out + 8, (uint32_t)v);
    memcpy(out + 12, vendor, v);
    ogg_le32(out + 12 + v, 0);
    return n;
}
#endif
