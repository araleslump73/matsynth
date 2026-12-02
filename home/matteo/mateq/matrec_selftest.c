/* Prova offline di wav.h (intestazione e conversione), senza JACK. La esegue build.sh. */
#include <assert.h>
#include <stdio.h>

#include "wav.h"

static uint32_t le32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

int main(void) {
    uint8_t h[WAV_HEADER_BYTES];
    wav_header(h, 48000, 1000);
    assert(!memcmp(h, "RIFF", 4) && !memcmp(h + 8, "WAVEfmt ", 8) && !memcmp(h + 36, "data", 4));
    assert(le32(h + 4) == 36 + 4000 && le32(h + 40) == 4000);
    assert(le32(h + 24) == 48000 && le32(h + 28) == 192000);
    assert(h[20] == 1 && h[22] == 2 && h[32] == 4 && h[34] == 16);

    wav_stats_t st = { 1u, 0, 0.0f };
    assert(wav_sample(0.0f, &st) == 0 && st.peak == 0.0f);
    assert(wav_sample(NAN, &st) == 0);
    for (int i = 0; i < 1000; i++) {                            /* dither: al massimo 1 LSB dal valore esatto */
        int v = wav_sample(0.5f, &st);
        assert(v >= 16382 && v <= 16385);
    }
    assert(st.clipped == 0 && st.peak == 0.5f);
    assert(wav_sample(1.5f, &st) == 32767 && wav_sample(-1.5f, &st) == -32768);
    assert(st.clipped == 2 && st.peak == 1.5f);
    puts("matrec_selftest: ok");
    return 0;
}
