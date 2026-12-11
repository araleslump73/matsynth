/* Prove offline di listen_ogg.h: CRC noto, struttura delle pagine, lacing dei pacchetti lunghi. */
#include <assert.h>
#include <stdio.h>
#include "listen_ogg.h"

int main(void) {
    /* CRC-32/MPEG-2 senza xor finale e con init 0 ("CRC-32/POSIX" senza complemento): "123456789" -> 0x89a1897f */
    assert(ogg_crc((const uint8_t *)"123456789", 9) == 0x89a1897fu);

    ogg_stream_t s;
    ogg_stream_init(&s, 0x11223344u);
    uint8_t head[OPUS_HEAD_BYTES], page[OGG_MAX_PAGE];
    assert(opus_head(head, 2, 312, 48000) == 19 && head[9] == 2 && head[10] == (312 & 0xff) && head[11] == 1);
    const uint8_t *p[1] = { head };
    int l[1] = { 19 };
    size_t n = ogg_page(&s, page, p, l, 1, 0, OGG_BOS);
    assert(n == 27 + 1 + 19);
    assert(!memcmp(page, "OggS", 4) && page[5] == OGG_BOS && page[26] == 1 && page[27] == 19);
    assert(page[14] == 0x44 && page[18] == 0);                  /* serial LE, sequenza 0 */
    uint32_t crc = page[22] | page[23] << 8 | page[24] << 16 | (uint32_t)page[25] << 24;
    page[22] = page[23] = page[24] = page[25] = 0;
    assert(ogg_crc(page, n) == crc);

    /* tre pacchetti, uno da 300 byte (lacing 255 + 45) e uno da 255 esatti (255 + 0) */
    static uint8_t a[300], b[255], c[10];
    const uint8_t *pk[3] = { a, b, c };
    int len[3] = { 300, 255, 10 };
    n = ogg_page(&s, page, pk, len, 3, 2880, 0);
    assert(page[18] == 1 && page[26] == 5);
    assert(page[27] == 255 && page[28] == 45 && page[29] == 255 && page[30] == 0 && page[31] == 10);
    assert(n == 27 + 5 + 565 && page[6] == (2880 & 0xff) && page[7] == (2880 >> 8));

    uint8_t tags[64];
    assert(opus_tags(tags, sizeof tags, "matlisten") == 8 + 4 + 9 + 4);
    assert(opus_tags(tags, 10, "matlisten") == 0);
    puts("listen_ogg: ok");
    return 0;
}
