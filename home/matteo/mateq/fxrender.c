/* fxrender.c - banco di taratura offline degli effetti di matfx (senza JACK).
 *   gcc -O2 -I. fxrender.c -o fxrender -lm
 *   fxrender in.wav out.wav "comp:0.4,0.45 > amp:0.6,0.5 > delay:0.3,0.3,0.6,0.25,0" [--tail SEC]
 *            [--param-change "SEC:ID:v1,v2,..."]...
 *   fxrender --bypass in.wav out.wav
 * Catena in serie, blocchi da 256 frame (il periodo del Pi), stereo; un WAV mono va su L=R identico.
 * ID di --param-change: indice (0 = prima istanza) o nome del tipo (prima istanza di quel tipo).
 * Il cambio vale dal blocco successivo al tempo indicato. Ingresso PCM 16/24/32 o float32; uscita float32 stereo.
 * Alla fine stampa i ns/campione di ogni istanza. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdatomic.h>
#include <math.h>
#include <time.h>
#include "fxtypes.h"

#define BLK 256
#define MAXCH 16
#define MAXPC 64

typedef struct { int type, np; double p[FX_MAXP]; void *st; double ns; } inst_t;
typedef struct { double t; int idx, np; double p[FX_MAXP]; int done; } pc_t;

static void die(const char *m, const char *a) { fprintf(stderr, "fxrender: %s%s%s\n", m, a ? ": " : "", a ? a : ""); exit(1); }

static float *read_wav(const char *path, int *nfr, int *sr, int *ch_in) {
    FILE *f = fopen(path, "rb");
    if (!f) die("non riesco ad aprire", path);
    uint8_t h[12];
    if (fread(h, 1, 12, f) != 12 || memcmp(h, "RIFF", 4) || memcmp(h + 8, "WAVE", 4)) die("non e' un WAV", path);
    int fmt = 0, ch = 0, bits = 0; uint32_t rate = 0; uint8_t *data = NULL; uint32_t dlen = 0;
    uint8_t ck[8];
    while (fread(ck, 1, 8, f) == 8) {
        uint32_t len = ck[4] | ck[5] << 8 | ck[6] << 16 | (uint32_t)ck[7] << 24;
        if (!memcmp(ck, "fmt ", 4)) {
            uint8_t b[40] = {0}; uint32_t r = len < 40 ? len : 40;
            if (fread(b, 1, r, f) != r) die("fmt troncato", path);
            if (len > r) fseek(f, len - r, SEEK_CUR);
            fmt = b[0] | b[1] << 8; ch = b[2] | b[3] << 8;
            rate = b[4] | b[5] << 8 | b[6] << 16 | (uint32_t)b[7] << 24; bits = b[14] | b[15] << 8;
            if (fmt == 0xFFFE) fmt = b[24] | b[25] << 8;   /* EXTENSIBLE: sottoformato */
        } else if (!memcmp(ck, "data", 4)) {
            data = malloc(len ? len : 1); dlen = (uint32_t)fread(data, 1, len, f); break;
        } else fseek(f, len + (len & 1), SEEK_CUR);
    }
    fclose(f);
    if (!data || !ch) die("WAV senza data/fmt", path);
    if (rate != 48000) { fprintf(stderr, "fxrender: %s e' a %u Hz: serve 48000 (ricampiona con ffmpeg -ar 48000)\n", path, rate); exit(1); }
    if (ch > 2) die("solo mono o stereo", path);
    int bps = bits / 8;
    if (!((fmt == 1 && (bits == 16 || bits == 24 || bits == 32)) || (fmt == 3 && bits == 32))) die("formato non supportato (PCM 16/24/32 o float32)", path);
    int n = dlen / (bps * ch);
    float *x = malloc((size_t)n * 2 * sizeof(float));
    for (int i = 0; i < n; i++) {
        float v[2];
        for (int c = 0; c < ch; c++) {
            const uint8_t *q = data + ((size_t)i * ch + c) * bps;
            if (fmt == 3) { float t; memcpy(&t, q, 4); v[c] = t; }
            else if (bits == 16) v[c] = (int16_t)(q[0] | q[1] << 8) / 32768.f;
            else if (bits == 24) v[c] = (int32_t)(q[0] << 8 | q[1] << 16 | (uint32_t)q[2] << 24) / 2147483648.f;
            else v[c] = (int32_t)(q[0] | q[1] << 8 | q[2] << 16 | (uint32_t)q[3] << 24) / 2147483648.f;
        }
        x[2 * i] = v[0]; x[2 * i + 1] = ch == 2 ? v[1] : v[0];
    }
    free(data);
    *nfr = n; *sr = (int)rate; *ch_in = ch;
    return x;
}

static void write_wav(const char *path, const float *x, int n, int sr) {
    FILE *f = fopen(path, "wb");
    if (!f) die("non riesco a scrivere", path);
    uint32_t dl = (uint32_t)n * 8, v;
    uint16_t s;
    fwrite("RIFF", 1, 4, f); v = 36 + dl; fwrite(&v, 4, 1, f); fwrite("WAVEfmt ", 1, 8, f);
    v = 16; fwrite(&v, 4, 1, f); s = 3; fwrite(&s, 2, 1, f); s = 2; fwrite(&s, 2, 1, f);
    v = sr; fwrite(&v, 4, 1, f); v = sr * 8; fwrite(&v, 4, 1, f); s = 8; fwrite(&s, 2, 1, f); s = 32; fwrite(&s, 2, 1, f);
    fwrite("data", 1, 4, f); fwrite(&dl, 4, 1, f);
    fwrite(x, 8, n, f);
    fclose(f);
}

static int parse_params(const char *s, double *p, int max) {
    int n = 0; char *e;
    while (*s) {
        if (n >= max) die("troppi parametri", s);
        p[n++] = strtod(s, &e);
        if (e == s) die("parametro non numerico", s);
        s = e; if (*s == ',') s++;
    }
    return n;
}

static int type_by_name(const char *nm, size_t len) {
    for (int i = 0; i < FX_NTYPES; i++)
        if (strlen(FX_TYPES[i].name) == len && !strncmp(FX_TYPES[i].name, nm, len)) return i;
    return -1;
}

static double now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e9 + t.tv_nsec; }

static void apply(inst_t *in, const double *p, int np) {
    const fx_typemeta_t *m = &FX_TYPES[in->type];
    if (np < m->np_min || np > m->np_max) {
        fprintf(stderr, "fxrender: %s vuole %d..%d parametri, dati %d\n", m->name, m->np_min, m->np_max, np); exit(1);
    }
    FX_DSP[in->type].set(in->st, 48000.0, p, np);
}

int main(int argc, char **argv) {
    if (argc >= 4 && !strcmp(argv[1], "--bypass")) {
        int n, sr, ch; float *x = read_wav(argv[2], &n, &sr, &ch);
        write_wav(argv[3], x, n, sr); return 0;
    }
    if (argc < 4) { fprintf(stderr, "uso: fxrender in.wav out.wav \"tipo:p1,p2 > tipo:...\" [--tail SEC] [--param-change \"SEC:ID:v1,v2\"]...\n       fxrender --bypass in.wav out.wav\n"); return 2; }
    double tail = 1.0; pc_t pcs[MAXPC]; int npc = 0;
    for (int i = 4; i < argc; i++) {
        if (!strcmp(argv[i], "--tail") && i + 1 < argc) tail = atof(argv[++i]);
        else if (!strcmp(argv[i], "--param-change") && i + 1 < argc) {
            char *s = argv[++i], *c1 = strchr(s, ':'), *c2 = c1 ? strchr(c1 + 1, ':') : NULL;
            if (!c2 || npc >= MAXPC) die("--param-change atteso SEC:ID:v1,v2", s);
            pc_t *q = &pcs[npc++]; memset(q, 0, sizeof *q);
            q->t = atof(s);
            char id[32]; size_t il = (size_t)(c2 - c1 - 1); if (il >= sizeof id) il = sizeof id - 1;
            memcpy(id, c1 + 1, il); id[il] = 0; q->idx = -1000;
            q->np = parse_params(c2 + 1, q->p, FX_MAXP);
            if (isdigit((unsigned char)id[0])) q->idx = atoi(id);
            else { q->idx = -1 - type_by_name(id, strlen(id)); if (q->idx == 0 || type_by_name(id, strlen(id)) < 0) die("tipo sconosciuto in --param-change", id); }
        } else die("opzione sconosciuta", argv[i]);
    }
    /* catena */
    inst_t ch[MAXCH]; int nch = 0;
    char *spec = strdup(argv[3]);
    for (char *tok = strtok(spec, ">"); tok; tok = strtok(NULL, ">")) {
        while (isspace((unsigned char)*tok)) tok++;
        char *e = tok + strlen(tok); while (e > tok && isspace((unsigned char)e[-1])) *--e = 0;
        char *co = strchr(tok, ':'); size_t nl = co ? (size_t)(co - tok) : strlen(tok);
        int t = type_by_name(tok, nl);
        if (t < 0) { fprintf(stderr, "fxrender: tipo sconosciuto '%.*s' (validi:", (int)nl, tok); for (int i = 0; i < FX_NTYPES; i++) fprintf(stderr, " %s", FX_TYPES[i].name); fprintf(stderr, ")\n"); return 1; }
        if (nch >= MAXCH) die("troppe istanze", NULL);
        inst_t *in = &ch[nch++]; memset(in, 0, sizeof *in); in->type = t;
        in->np = co ? parse_params(co + 1, in->p, FX_MAXP) : 0;
        void *mem = NULL;
        if (posix_memalign(&mem, 64, FX_DSP[t].size + 64)) die("memoria", NULL);
        memset(mem, 0, FX_DSP[t].size); in->st = mem;
        if (FX_DSP[t].init(in->st, 48000.0)) die("init fallita per", FX_TYPES[t].name);
        apply(in, in->p, in->np);
    }
    if (!nch) die("catena vuota", NULL);
    for (int i = 0; i < npc; i++) {   /* risolvi nome tipo -> indice */
        if (pcs[i].idx < 0) { int t = -1 - pcs[i].idx, f = -1; for (int k = 0; k < nch; k++) if (ch[k].type == t) { f = k; break; }
            if (f < 0) die("--param-change: tipo non in catena", FX_TYPES[t].name);
            pcs[i].idx = f; }
        if (pcs[i].idx >= nch) die("--param-change: indice fuori catena", NULL);
    }
    int nin, sr, chin; float *x = read_wav(argv[1], &nin, &sr, &chin);
    int n = nin + (int)(tail * sr);
    float *y = calloc((size_t)n * 2, sizeof(float));
    float *bufA[2], *bufB[2];
    for (int c = 0; c < 2; c++) { bufA[c] = calloc(BLK, 4); bufB[c] = calloc(BLK, 4); }
    long nonfinite = 0;
    for (int pos = 0; pos < n; pos += BLK) {
        int m = n - pos < BLK ? n - pos : BLK;
        double t0 = (double)pos / sr;
        for (int i = 0; i < npc; i++)
            if (!pcs[i].done && pcs[i].t <= t0 + 1e-9) { apply(&ch[pcs[i].idx], pcs[i].p, pcs[i].np); pcs[i].done = 1; }
        memset(bufA[0], 0, BLK * 4); memset(bufA[1], 0, BLK * 4);
        for (int i = 0; i < m; i++) if (pos + i < nin) { bufA[0][i] = x[2 * (pos + i)]; bufA[1][i] = x[2 * (pos + i) + 1]; }
        float **a = bufA, **b = bufB;
        for (int k = 0; k < nch; k++) {
            double t1 = now_ns();
            FX_DSP[ch[k].type].proc(ch[k].st, a[0], a[1], b[0], b[1], (uint32_t)BLK);   /* sempre blocchi pieni (come JACK) */
            ch[k].ns += now_ns() - t1;
            float **tmp = a; a = b; b = tmp;
        }
        for (int i = 0; i < m; i++) {
            float l = a[0][i], r = a[1][i];
            if (!isfinite(l) || !isfinite(r)) nonfinite++;
            y[2 * (pos + i)] = l; y[2 * (pos + i) + 1] = r;
        }
    }
    write_wav(argv[2], y, n, sr);
    int nblk = (n + BLK - 1) / BLK;
    double tot = 0;
    printf("fxrender: %d frame (%.2f s) -> %s%s\n", n, (double)n / sr, argv[2], nonfinite ? "  ATTENZIONE: valori non finiti" : "");
    for (int k = 0; k < nch; k++) {
        double v = ch[k].ns / ((double)nblk * BLK); tot += v;
        printf("  [%d] %-7s %7.1f ns/campione (%.2f%% di un core a 48k)\n", k, FX_TYPES[ch[k].type].name, v, v * 48000 / 1e7);
        if (FX_DSP[ch[k].type].done) FX_DSP[ch[k].type].done(ch[k].st);
    }
    printf("  totale  %7.1f ns/campione (%.2f%% di un core)\n", tot, tot * 48000 / 1e7);
    return nonfinite ? 3 : 0;
}
