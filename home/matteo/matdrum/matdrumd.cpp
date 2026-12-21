// matdrumd: Matdrum, la batteria a campioni di MatSynth. Client JACK (out_l/out_r + send rev_l/rev_r) e porta MIDI
// ALSA "Matdrum". Campionatore a colpo singolo pensato per il Pi Zero 2 W: nessuna dipendenza oltre JACK e ALSA,
// nessuna allocazione nel callback. I kit li fa tools/make_matdrum_kit.py (formato in matsynth_web/drum_eq.py).
//
//   matdrumd [--kits CARTELLA] [--client NOME] [--program N] [--jack-connect SX,DX]
//
// CARTELLA contiene una sottocartella per kit (kit.idx + samples.raw); Program Change N sceglie l'N-esimo kit in
// ordine alfabetico (prima quelli di fabbrica, poi i composti: vedi listKits). samples.raw si mappa in memoria (mmap) e si blocca tutto in RAM (mlock): il callback non deve mai
// aspettare la SD. Con il solo attacco bloccato le code (piatti) si leggevano dal disco al primo colpo o dopo che Linux
// le aveva tolte dalla cache: decine di xrun sul Pi. Per lo stesso motivo all'avvio mlockall blocca anche codice, pile
// e la copia "applicata" della Statica, che altrimenti potrebbe finire nello swap.
//
// Strati di dinamica: ogni nota ha piu' registrazioni a forza diversa (strati); la velocity sceglie lo strato e
// dentro lo strato regola il volume. Piu' colpi nello stesso strato = giro (mai lo stesso due volte di fila).
//
// Ogni nota ha il suo pezzo (0 cassa, 1 rullante, 2 charlie, 3 tom, 4 piatti, 5 resto). Le voci suonano nel bus del
// loro pezzo; ogni bus ha la sua catena (matdrum_fx.h: EQ, gate, transient, compressore, saturazione), poi volume,
// pan, send al riverbero (porte rev_l/rev_r), muto e solo. I bus si sommano nel bus del kit (compressore "colla" /
// parallelo), poi CC7/CC10 e limitatore morbido.
//
// Due modalita':
//   Live:    la catena gira sui bus.
//   Statica: "Applica" calcola, fuori dal callback, intonazione ed EQ su ogni colpo dei pezzi che li usano (stesso
//            codice) e mette un kit "applicato" che usa quei campioni nuovi (gli altri restano quelli in mmap); l'EQ
//            si salta. Sono lineari e in testa alla catena: il suono e' lo stesso del Live. Gate, transient,
//            saturazione, compressori, mixer e send restano attivi. Toccare EQ o intonazione torna in Live.
// I kit si scambiano con un puntatore atomico: le voci del kit vecchio si spengono in dissolvenza (kSwapFadeS) e il
// vecchio si libera quando nessuna voce lo usa piu'.
//
// MIDI (qualsiasi canale): note-on (il note-off non taglia), CC7 volume, CC10 pan, CC120/123 tutto spento, Program
// Change = kit. Il resto via SysEx F0 7D 4D 44 <cmd> ... F7 (valori a 14 bit: MSB LSB, 0..16383 -> 0..1):
//   01 p s n v1..vn   parametri dello stadio s del pezzo p (p = 6: bus del kit)
//   02 p s on         stadio acceso/spento
//   03 p k v          mixer del pezzo: k 0 volume (0..1 -> -inf..+6 dB), 1 pan, 2 send, 3 muto, 4 solo,
//                     5 intonazione (0,5 = 0; +-12 semitoni)
//   04 m              modalita': 0 Live, 1 Statica (Applica)
//   05                tutto ai valori di fabbrica
//   06                rilegge l'elenco dei kit (kit composti nuovi, rinominati, tolti); ricarica quello in uso se riscritto
//   07 nome 00 n1..nk anteprima: dal kit `nome` (cartella) solo le note n1..nk, bloccate in RAM solo loro; 07 vuoto = via
//   08 n v            un colpo dell'anteprima (nota, velocity)
// Aftertouch polifonico (pressione > 0) su una nota = choke: ferma in 60 ms le voci del suo gruppo (piatto stoppato).
// Stato (per il pannello): /dev/shm/matdrum.state, riscritto dal thread principale ogni 100 ms (modalita', avanzamento
// di Applica, riduzione di guadagno di gate e compressori, attivita' dei pezzi).
#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <atomic>
#include <algorithm>
#include <dirent.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#if defined(__SSE__)
#include <xmmintrin.h>
#endif
#include "matdrum_fx.h"

namespace {

constexpr int kPieces = 6;
constexpr int kBus = 6;              // indice SysEx del bus del kit
constexpr int kVoices = 24;          // colpi che suonano insieme
constexpr int kSlots = 32;           // piu' qualche posto per i colpi che si spengono in dissolvenza
constexpr int kMaxBlock = 1024;
constexpr float kFadeS = 0.02f;     // dissolvenza di un colpo fermato (charlie chiuso, voce rubata)
constexpr float kSwapFadeS = 0.03f;  // dissolvenza delle voci di un kit sostituito
constexpr float kChokeS = 0.06f;     // piatto stoppato con la mano (aftertouch polifonico): 60 ms, niente click
constexpr float kHold = 0.1f;        // silenzio prima di smettere di calcolare (s)
constexpr float kBusHold = 0.5f;     // un bus senza voci continua la catena per le code (s)
constexpr float kBakeTailS = 0.03f;  // coda aggiunta ai colpi applicati (risonanza dei filtri)
constexpr float kOutTrim = 0.92f;    // -0,7 dB: sul Pi FluidSynth gira a -g 0.9; misurato con tools/engine_levels.py il 2026-12-19
                                     // (Naturale contro lo stesso kit sul canale 10: +0,6 LUFS, +0,4..0,9 dB per colpo)
constexpr int kTuneBit = 1 << 7;     // nella maschera "applicati": intonazione

struct Hit { const int16_t *p; uint32_t len; uint8_t ch; float scale; };
// atten: attenuazione dello strato in dB (generatori SF2, puo' essere negativa); velk: quanto pesa la velocity (1 =
// modulatore standard di 960 cB).
struct Layer { uint8_t vmin, vmax; float atten, velk; uint32_t first, count; };
// tune: intonazione propria della nota (rapporto di passo, kit composti); choke: gruppo che l'aftertouch polifonico
// ferma (0 = solo la nota stessa).
struct Note {
    int8_t piece = -1; float gl = 1.f, gr = 1.f; uint8_t excl = 0, choke = 0; float tune = 1.f;
    uint32_t firstLayer = 0, nLayers = 0;
};

// Un kit: tutto allocato fuori dal callback, poi in sola lettura (tranne rrLast, scritto solo dal callback).
struct Kit {
    std::string name, dir;
    float rate = 48000.f;
    Note notes[128];
    std::vector<Layer> layers;
    std::vector<Hit> hits;
    std::vector<uint32_t> rrLast;
    int baked = 0;                   // stadi gia' applicati ai campioni (MD_* e kTuneBit)
    const int16_t *pcm = nullptr;    // mmap (kit originale)
    size_t bytes = 0;
    bool locked = false;
    std::vector<int16_t> own;        // campioni applicati (kit Statico)
    Kit *parent = nullptr;           // kit Statico: l'originale di cui usa i campioni non rifatti
    int refs = 0;                    // riferimenti (solo thread principale): vedi Kits
    ino_t ino = 0; time_t mtime = 0; // di samples.raw: un kit riscritto (stessa cartella) si riconosce e si ricarica

    std::vector<std::pair<void *, size_t>> maps;   // anteprima: una mappatura per colpo (solo le sue pagine)

    ~Kit() {
        if (pcm) { if (locked) munlock(pcm, bytes); munmap((void *)pcm, bytes); }
        for (auto &m : maps) munmap(m.first, m.second);
    }

    // only: se c'e', si caricano solo le note segnate (anteprima di un pezzo) e si bloccano in RAM solo i loro colpi.
    bool load(const std::string &d, std::string &err, const bool *only = nullptr) {
        dir = d;
        FILE *f = fopen((dir + "/kit.idx").c_str(), "r");
        if (!f) { err = "manca kit.idx"; return false; }
        std::vector<uint32_t> offs;
        char line[8192];
        int version = 0;
        bool bad = false;
        while (!bad && fgets(line, sizeof line, f)) {
            char key[16] = {0};
            int used = 0;
            if (sscanf(line, "%15s%n", key, &used) != 1) continue;
            const char *p = line + used;
            if (!strcmp(key, "matdrum")) sscanf(p, "%d", &version);
            else if (!strcmp(key, "name")) { char b[256] = {0}; if (sscanf(p, "%255s", b) == 1) name = b; }
            else if (!strcmp(key, "rate")) sscanf(p, "%f", &rate);
            else if (!strcmp(key, "note")) {
                int n, piece, excl, choke = 0; float gl, gr, tune = 1.f;
                if (sscanf(p, "%d %d %f %f %d %f %d", &n, &piece, &gl, &gr, &excl, &tune, &choke) >= 5 && n >= 0
                        && n < 128 && piece >= 0 && piece < kPieces && (!only || only[n])) {
                    notes[n].piece = (int8_t)piece; notes[n].gl = gl; notes[n].gr = gr; notes[n].excl = (uint8_t)excl;
                    notes[n].tune = tune > .25f && tune < 4.f ? tune : 1.f;
                    notes[n].choke = (uint8_t)std::max(0, std::min(255, choke));
                }
            } else if (!strcmp(key, "layer")) {
                int n, vmin, vmax; float a, velcb = 960.f;
                if (sscanf(p, "%d %d %d %f %f", &n, &vmin, &vmax, &a, &velcb) >= 4 && n >= 0 && n < 128
                        && (!only || only[n])) {
                    Note &no = notes[n];
                    if (no.nLayers == 0) no.firstLayer = (uint32_t)layers.size();
                    else if (no.firstLayer + no.nLayers != layers.size()) { err = "strati non contigui"; bad = true; }
                    layers.push_back({(uint8_t)vmin, (uint8_t)vmax, a, velcb / 960.f, 0, 0});
                    no.nLayers++;
                }
            } else if (!strcmp(key, "hit")) {
                int n, li, ch; unsigned off, len; float sc = 1.f;
                if (sscanf(p, "%d %d %u %u %d %f", &n, &li, &off, &len, &ch, &sc) >= 5 && n >= 0 && n < 128
                        && (!only || only[n]) && li >= 0 && (uint32_t)li < notes[n].nLayers && (ch == 1 || ch == 2)) {
                    Layer &l = layers[notes[n].firstLayer + li];
                    if (l.count == 0) l.first = (uint32_t)hits.size();
                    else if (l.first + l.count != hits.size()) { err = "colpi non contigui"; bad = true; }
                    hits.push_back({nullptr, len, (uint8_t)ch, sc});
                    offs.push_back(off);
                    l.count++;
                }
            }
        }
        fclose(f);
        if (bad) return false;
        if (version != 2) { err = "versione di kit.idx non supportata (serve 2)"; return false; }
        rrLast.assign(layers.size(), UINT32_MAX);

        int fd = open((dir + "/samples.raw").c_str(), O_RDONLY);
        if (fd < 0) { err = "manca samples.raw"; return false; }
        struct stat st;
        if (fstat(fd, &st) || st.st_size <= 0) { close(fd); err = "samples.raw vuoto"; return false; }
        bytes = (size_t)st.st_size;
        ino = st.st_ino; mtime = st.st_mtime;
        const size_t total = bytes / 2;
        for (size_t i = 0; i < hits.size(); i++)
            if (hits[i].len < 2 || (size_t)offs[i] + (size_t)hits[i].len * hits[i].ch > total) {
                close(fd); err = "colpo oltre la fine di samples.raw"; return false;
            }
        size_t inRam = 0;
        if (!only) {
            void *m = mmap(nullptr, bytes, PROT_READ, MAP_SHARED, fd, 0);
            close(fd);
            if (m == MAP_FAILED) { err = "mmap fallita"; return false; }
            pcm = (const int16_t *)m;
            for (size_t i = 0; i < hits.size(); i++) hits[i].p = pcm + offs[i];
            locked = mlock(pcm, bytes) == 0;       // legge tutto adesso, fuori dal callback
            inRam = bytes;
        } else {
            // Anteprima: con mlockall(MCL_FUTURE) una mappatura intera si bloccherebbe tutta (il kit sorgente intero
            // in RAM, secondi di lettura): si mappano solo le pagine di ogni colpo.
            const size_t pg = (size_t)sysconf(_SC_PAGESIZE);
            locked = true;
            for (size_t i = 0; i < hits.size(); i++) {
                size_t from = (size_t)offs[i] * 2, to = from + (size_t)hits[i].len * hits[i].ch * 2;
                size_t base = from & ~(pg - 1), len = to - base;
                void *m = mmap(nullptr, len, PROT_READ, MAP_SHARED, fd, (off_t)base);
                if (m == MAP_FAILED) { close(fd); err = "mmap fallita"; return false; }
                maps.push_back({m, len});
                if (mlock(m, len)) locked = false;
                hits[i].p = (const int16_t *)((const char *)m + (from - base));
                inRam += len;
            }
            close(fd);
        }
        fprintf(stderr, "matdrumd: kit %s: %zu strati, %zu colpi, %.1f MB%s\n", name.c_str(), layers.size(),
                hits.size(), inRam / 1048576.0, locked ? " in RAM" : " (mlock non riuscita: limite memlock)");
        return true;
    }
};

struct Voice {
    const Kit *kit = nullptr;
    const Hit *hit = nullptr;
    double pos = 0.0, step = 1.0;
    float gl = 0.f, gr = 0.f;
    float bl = 0.f, br = 0.f, att = 0.f;   // guadagni senza CC7 e attenuazione (dB) prima del CC7
    float fade = 1.f, fadeStep = 0.f;
    int8_t piece = 0;
    uint8_t excl = 0, choke = 0, note = 0;
    uint32_t age = 0;
    bool active = false;
};

// Mixer di un pezzo: scritto dal thread principale, letto dal callback.
struct Strip {
    std::atomic<float> vol{1.f}, panL{1.f}, panR{1.f}, send{0.f}, tune{1.f};
    std::atomic<bool> mute{false}, solo{false};
};

class Matdrum {
public:
    void init(float sr) {
        sr_ = sr;
        fadeStep_ = 1.f / std::max(1.f, kFadeS * sr);
        swapFadeStep_ = 1.f / std::max(1.f, kSwapFadeS * sr);
        chokeStep_ = 1.f / std::max(1.f, kChokeS * sr);
        for (int p = 0; p < kPieces; p++) chain_[p] = md_chain_new(sr);
        bus_ = md_chain_new(sr);
        for (int i = 0; i < 128; i++) curve_[i] = i ? 40.f * std::log10(127.f / i) : 200.f;   // 40 log10(127/x) dB
        volume_ = 100; pan_ = 64; gains();
    }
    md_chain *chain(int p) { return p == kBus ? bus_ : (p >= 0 && p < kPieces ? chain_[p] : nullptr); }
    Strip &strip(int p) { return strip_[p]; }
    float sampleRate() const { return sr_; }

    // Il kit lo mette il thread principale; il callback lo prende all'inizio di un blocco. Un kit messo e non ancora
    // preso torna al chiamante. retired(): kit che il callback non usa piu' (nessuna voce), da liberare.
    Kit *setKit(Kit *k) { return pending_.exchange(k, std::memory_order_acq_rel); }
    Kit *retired() { return retired_.exchange(nullptr, std::memory_order_acq_rel); }
    // Kit di anteprima (un pezzo di un altro kit, per sceglierlo nel costruttore): stesso giro del kit principale,
    // suona solo con previewOn. nullptr = toglierlo.
    Kit *setPreview(Kit *k) {
        Kit *old = prevPending_.exchange(k, std::memory_order_acq_rel);
        prevSet_.store(true, std::memory_order_release);
        return old;
    }
    Kit *retiredPreview() { return prevRetired_.exchange(nullptr, std::memory_order_acq_rel); }
    // c'e' ancora un cambio di kit in corso (da prendere o da lasciare)? Lettura approssimata, solo per attendere.
    bool busy() const { return pending_.load(std::memory_order_acquire) || retired_.load(std::memory_order_acquire); }
    float activity(int p) { return act_[p].exchange(0.f, std::memory_order_relaxed); }

    void cc(int c, int v) {
        v &= 0x7F;
        switch (c) {
        case 7: volume_ = v; for (auto &x : voices_) if (x.active) level(x); break;
        case 10: pan_ = v; gains(); break;
        case 120: case 123: for (auto &x : voices_) if (x.active) stop(x, fadeStep_); break;
        }
    }

    void noteOn(int note, int velocity) { noteOnIn(kit_, note, velocity); }
    void previewOn(int note, int velocity) { noteOnIn(prev_, note, velocity); }

    // Aftertouch polifonico (pressione > 0) su una nota: ferma in fretta le voci del suo gruppo di choke (la mano
    // che stoppa il piatto). Gruppo 0: solo le voci di quella nota.
    void choke(int note) {
        if (note < 0 || note > 127) return;
        for (Kit *k : {kit_, prev_}) {
            if (!k) continue;
            const Note &no = k->notes[note];
            for (auto &x : voices_)
                if (x.active && x.kit == k && (no.choke ? x.choke == no.choke : x.note == note)) stop(x, chokeStep_);
        }
    }

    void noteOnIn(Kit *k, int note, int velocity) {
        if (!k || velocity <= 0 || note < 0 || note > 127) return;
        const Note &no = k->notes[note];
        if (no.piece < 0 || no.nLayers == 0) return;
        const Layer *L = nullptr; uint32_t li = 0; int best = 1000;
        for (uint32_t i = 0; i < no.nLayers; i++) {      // lo strato della velocity, se no il piu' vicino
            const Layer &l = k->layers[no.firstLayer + i];
            int d = velocity < l.vmin ? l.vmin - velocity : velocity > l.vmax ? velocity - l.vmax : 0;
            if (d < best) { best = d; L = &l; li = no.firstLayer + i; if (!d) break; }
        }
        if (!L || L->count == 0) return;
        uint32_t pick = 0;
        if (L->count > 1) {                               // giro: a caso, mai lo stesso due volte di fila
            rng_ = rng_ * 1664525u + 1013904223u;
            pick = (rng_ >> 8) % (L->count - 1);
            uint32_t last = k->rrLast[li];
            if (last < L->count && pick >= last) pick++;
        }
        k->rrLast[li] = pick;
        if (no.excl)                                      // charlie: il chiuso e il pedale fermano l'aperto
            for (auto &x : voices_) if (x.active && x.kit == k && x.excl == no.excl) stop(x, fadeStep_);
        int full = 0; Voice *oldest = nullptr, *v = nullptr;
        for (auto &x : voices_) {
            if (!x.active) { if (!v) v = &x; continue; }
            if (x.fadeStep == 0.f) { full++; if (!oldest || x.age < oldest->age) oldest = &x; }
        }
        if (full >= kVoices && oldest) stop(*oldest, fadeStep_);
        if (!v) {
            for (auto &x : voices_) if (x.fadeStep != 0.f && (!v || x.age < v->age)) v = &x;
            if (!v) v = oldest ? oldest : &voices_[0];
        }
        const Hit *h = &k->hits[L->first + pick];
        v->kit = k; v->hit = h;
        v->att = L->atten + L->velk * curve_[velocity];
        v->bl = h->scale * (h->ch == 1 ? no.gl : 1.f);
        v->br = h->scale * (h->ch == 1 ? no.gr : 1.f);
        level(*v);
        v->pos = 0.0;
        v->step = k->rate / sr_ * no.tune * ((k->baked & kTuneBit) ? 1.f : strip_[no.piece].tune.load(std::memory_order_relaxed));
        if (std::fabs(v->step - 1.0) < 1e-6) v->step = 1.0;
        v->fade = 1.f; v->fadeStep = 0.f;
        v->piece = no.piece; v->excl = no.excl; v->choke = no.choke; v->note = (uint8_t)note;
        v->age = ++clock_; v->active = true;
        busLeft_[no.piece] = (int)(kBusHold * sr_);
    }

    void render(float *l, float *r, float *sl, float *sr, int n) {
        if (!prevRetired_.load(std::memory_order_acquire) && !prevDraining_ && prevSet_.load(std::memory_order_acquire)) {
            prevSet_.store(false, std::memory_order_release);
            Kit *nk = prevPending_.exchange(nullptr, std::memory_order_acq_rel);
            if (prev_) {
                prevDraining_ = prev_;
                for (auto &x : voices_) if (x.active && x.kit == prev_) stop(x, swapFadeStep_);
            }
            prev_ = nk;
        }
        if (prevDraining_) {
            bool used = false;
            for (auto &x : voices_) if (x.active && x.kit == prevDraining_) { used = true; break; }
            if (!used) { prevRetired_.store(prevDraining_, std::memory_order_release); prevDraining_ = nullptr; }
        }
        if (!retired_.load(std::memory_order_acquire) && !draining_) {
            if (Kit *nk = pending_.exchange(nullptr, std::memory_order_acq_rel)) {
                if (kit_) {
                    draining_ = kit_;
                    for (auto &x : voices_) if (x.active) stop(x, swapFadeStep_);
                }
                kit_ = nk;
                gains();
            }
        }
        if (draining_) {          // il vecchio kit si libera quando nessuna voce lo usa piu'
            bool used = false;
            for (auto &x : voices_) if (x.active && x.kit == draining_) { used = true; break; }
            if (!used) { retired_.store(draining_, std::memory_order_release); draining_ = nullptr; }
        }
        bool playing = false;
        for (const auto &v : voices_) if (v.active) { playing = true; break; }
        for (int p = 0; p < kPieces && !playing; p++) if (busLeft_[p] > 0) playing = true;
        if (playing) quiet_ = 0;
        else if (quiet_ >= (int)(kHold * sr_)) {
            memset(l, 0, n * sizeof(float)); memset(r, 0, n * sizeof(float));
            memset(sl, 0, n * sizeof(float)); memset(sr, 0, n * sizeof(float));
            return;
        }
        for (int done = 0; done < n; ) {
            int m = std::min(n - done, kMaxBlock);
            block(l + done, r + done, sl + done, sr + done, m);
            done += m;
        }
        if (!playing) {
            float peak = 0.f;
            for (int i = 0; i < n; i++) peak = std::fmax(peak, std::fmax(std::fabs(l[i]), std::fabs(r[i])));
            quiet_ = peak <= 1e-6f ? quiet_ + n : 0;
        }
    }

private:
    void stop(Voice &v, float step) { if (v.fadeStep == 0.f || step > v.fadeStep) v.fadeStep = step; }

    // Volume di un colpo come in FluidSynth: attenuazione = max(0, strato + velocity + CC7), le ultime due a
    // 40 log10(127/x) dB. Il "max" conta: un kit con l'attenuazione negativa (alzato con kit_gain) non supera 0 dB.
    void level(Voice &v) {
        float a = v.att + curve_[volume_];
        float g = a <= 0.f ? 1.f : std::pow(10.f, -a / 20.f);
        v.gl = v.bl * g; v.gr = v.br * g;
    }

    void gains() {   // CC10 a potenza costante, 1 al centro (il CC7 sta nelle voci)
        const float vol = kOutTrim;
        if (pan_ == 64) { masterL_ = masterR_ = vol; return; }
        float th = (pan_ / 127.f) * 1.5707963f;
        masterL_ = vol * std::cos(th) * 1.4142135f;
        masterR_ = vol * std::sin(th) * 1.4142135f;
    }

    void voiceInto(Voice &v, float *bl, float *br, int n) {
        const Hit &h = *v.hit;
        const int16_t *s = h.p;
        const float k = 1.f / 32768.f;
        if (v.step == 1.0) {
            uint32_t pos = (uint32_t)v.pos;
            for (int i = 0; i < n && pos < h.len; i++, pos++) {
                float f = 1.f;
                if (v.fadeStep != 0.f) { f = v.fade -= v.fadeStep; if (f <= 0.f) { v.active = false; return; } }
                float a, b;
                if (h.ch == 1) a = b = s[pos] * k; else { a = s[2 * pos] * k; b = s[2 * pos + 1] * k; }
                bl[i] += a * v.gl * f; br[i] += b * v.gr * f;
            }
            v.pos = pos;
            if (pos >= h.len) v.active = false;
        } else {
            double pos = v.pos;
            for (int i = 0; i < n; i++, pos += v.step) {
                uint32_t p0 = (uint32_t)pos;
                if (p0 + 1 >= h.len) { v.active = false; break; }
                float fr = (float)(pos - p0);
                float f = 1.f;
                if (v.fadeStep != 0.f) { f = v.fade -= v.fadeStep; if (f <= 0.f) { v.active = false; return; } }
                float a, b;
                if (h.ch == 1) { a = s[p0] * k; a += (s[p0 + 1] * k - a) * fr; b = a; }
                else {
                    a = s[2 * p0] * k; a += (s[2 * p0 + 2] * k - a) * fr;
                    b = s[2 * p0 + 1] * k; b += (s[2 * p0 + 3] * k - b) * fr;
                }
                bl[i] += a * v.gl * f; br[i] += b * v.gr * f;
            }
            v.pos = pos;
        }
    }

    void block(float *outL, float *outR, float *sendL, float *sendR, int n) {
        bool live[kPieces];
        for (int p = 0; p < kPieces; p++) {
            live[p] = busLeft_[p] > 0;
            if (live[p]) { memset(busL_[p], 0, n * sizeof(float)); memset(busR_[p], 0, n * sizeof(float)); }
        }
        for (auto &v : voices_) if (v.active) { live[v.piece] = true; voiceInto(v, busL_[v.piece], busR_[v.piece], n); }
        bool anySolo = false;
        for (int p = 0; p < kPieces; p++) if (strip_[p].solo.load(std::memory_order_relaxed)) anySolo = true;
        memset(outL, 0, n * sizeof(float)); memset(outR, 0, n * sizeof(float));
        memset(sendL, 0, n * sizeof(float)); memset(sendR, 0, n * sizeof(float));
        const int skip = kit_ ? kit_->baked : 0;
        for (int p = 0; p < kPieces; p++) {
            if (!live[p]) { md_chain_quiet(chain_[p]); continue; }
            bool voices = false;
            for (const auto &v : voices_) if (v.active && v.piece == p) { voices = true; break; }
            if (voices) busLeft_[p] = (int)(kBusHold * sr_); else busLeft_[p] -= n;
            float *bl = busL_[p], *br = busR_[p];
            md_chain_process(chain_[p], bl, br, (uint32_t)n, skip);
            const Strip &s = strip_[p];
            bool on = !s.mute.load(std::memory_order_relaxed) && (!anySolo || s.solo.load(std::memory_order_relaxed));
            float v = on ? s.vol.load(std::memory_order_relaxed) : 0.f;
            float gL = v * s.panL.load(std::memory_order_relaxed), gR = v * s.panR.load(std::memory_order_relaxed);
            float snd = s.send.load(std::memory_order_relaxed) * v;
            float pk = 0.f;
            for (int i = 0; i < n; i++) {
                float a = bl[i] * gL, b = br[i] * gR;
                outL[i] += a; outR[i] += b;
                float m = std::fabs(a) + std::fabs(b);
                if (m > pk) pk = m;
            }
            if (snd > 0.f) for (int i = 0; i < n; i++) { sendL[i] += bl[i] * gL * snd / std::max(v, 1e-9f); sendR[i] += br[i] * gR * snd / std::max(v, 1e-9f); }
            float old = act_[p].load(std::memory_order_relaxed);
            if (pk > old) act_[p].store(pk, std::memory_order_relaxed);
        }
        md_chain_process(bus_, outL, outR, (uint32_t)n, 0);
        for (int i = 0; i < n; i++) {
            outL[i] = soft(outL[i] * masterL_);
            outR[i] = soft(outR[i] * masterR_);
            sendL[i] *= masterL_;
            sendR[i] *= masterR_;
        }
    }

    static inline float soft(float x) {      // limitatore morbido razionale: trasparente sotto ~0,5
        if (x > 3.f) x = 3.f; else if (x < -3.f) x = -3.f;
        return x * (27.f + x * x) / (27.f + 9.f * x * x);
    }

    float sr_ = 48000.f, fadeStep_ = 0.01f, swapFadeStep_ = 0.001f, chokeStep_ = 0.001f;
    std::atomic<Kit *> pending_{nullptr}, retired_{nullptr};
    Kit *kit_ = nullptr, *draining_ = nullptr;
    Kit *prev_ = nullptr, *prevDraining_ = nullptr;
    std::atomic<Kit *> prevPending_{nullptr}, prevRetired_{nullptr};
    std::atomic<bool> prevSet_{false};   // c'e' un'anteprima nuova (anche nullptr) da prendere
    Voice voices_[kSlots];
    md_chain *chain_[kPieces] = {}, *bus_ = nullptr;
    Strip strip_[kPieces];
    std::atomic<float> act_[kPieces];
    int busLeft_[kPieces] = {};
    uint32_t clock_ = 0, rng_ = 12345;
    int volume_ = 100, pan_ = 64, quiet_ = 0;
    float curve_[128];
    float masterL_ = 1.f, masterR_ = 1.f;
    float busL_[kPieces][kMaxBlock], busR_[kPieces][kMaxBlock];
};

inline void flushDenormals() {
#if defined(__SSE__)
    _mm_setcsr(_mm_getcsr() | 0x8040);
#elif defined(__aarch64__)
    uint64_t fpcr;
    asm volatile("mrs %0, fpcr" : "=r"(fpcr));
    fpcr |= (1ull << 24);
    asm volatile("msr fpcr, %0" : : "r"(fpcr));
#endif
}

[[maybe_unused]] std::vector<std::string> listKits(const std::string &root) {
    std::vector<std::string> out;
    if (DIR *d = opendir(root.c_str())) {
        while (dirent *e = readdir(d)) {
            if (e->d_name[0] == '.') continue;
            std::string p = root + "/" + e->d_name;
            if (access((p + "/kit.idx").c_str(), R_OK) == 0) out.push_back(p);
        }
        closedir(d);
    }
    // prima i kit di fabbrica, poi quelli composti (file `composed`): un kit composto nuovo non sposta i numeri dei
    // kit di fabbrica (Program Change da tastiere esterne, scene vecchie)
    auto composed = [](const std::string &p) { return access((p + "/composed").c_str(), F_OK) == 0; };
    std::sort(out.begin(), out.end(), [&](const std::string &a, const std::string &b) {
        bool ca = composed(a), cb = composed(b);
        return ca != cb ? cb : a < b;
    });
    return out;
}

Kit *loadKit(const std::string &dir) {
    Kit *k = new Kit;
    std::string err;
    if (!k->load(dir, err)) { fprintf(stderr, "matdrumd: kit %s non caricato: %s\n", dir.c_str(), err.c_str()); delete k; return nullptr; }
    return k;
}

Matdrum g_synth;

// "Applica": un kit che condivide note e strati con `src` e, per i pezzi con stadi da applicare (o intonati), ha
// colpi nuovi calcolati con la catena del pezzo; gli altri colpi restano quelli di `src` (che deve vivere piu' a lungo).
// progress: 0..1 per lo stato. Ritorna nullptr se non c'e' niente da applicare.
Kit *bakeKit(const Kit *src, std::atomic<float> &progress) {
    float sr = g_synth.sampleRate();
    int mask[kPieces]; float tune[kPieces]; bool any = false;
    for (int p = 0; p < kPieces; p++) {
        mask[p] = md_chain_active_mask(g_synth.chain(p)) & MD_BAKEABLE;
        tune[p] = g_synth.strip(p).tune.load();
        if (mask[p] || std::fabs(tune[p] - 1.f) > 1e-6f) any = true;
    }
    if (!any) return nullptr;
    Kit *k = new Kit;
    k->name = src->name; k->dir = src->dir; k->rate = sr;          // i colpi nuovi sono a frequenza di JACK
    for (int i = 0; i < 128; i++) k->notes[i] = src->notes[i];
    k->layers = src->layers;
    k->hits = src->hits;
    k->rrLast.assign(k->layers.size(), UINT32_MAX);
    k->baked = MD_BAKEABLE | kTuneBit;
    // pezzo di ogni colpo (i colpi condivisi fra note dello stesso pezzo si rifanno una volta)
    std::vector<int> pieceOf(src->hits.size(), -1);
    for (int n = 0; n < 128; n++) {
        const Note &no = src->notes[n];
        for (uint32_t i = 0; i < no.nLayers; i++) {
            const Layer &l = src->layers[no.firstLayer + i];
            for (uint32_t h = 0; h < l.count; h++) pieceOf[l.first + h] = no.piece;
        }
    }
    // dimensione: i colpi da rifare, ricampionati, con la coda
    const double rateK = src->rate / sr;
    std::vector<uint32_t> newLen(src->hits.size(), 0);
    size_t total = 0;
    for (size_t i = 0; i < src->hits.size(); i++) {
        int p = pieceOf[i];
        if (p < 0) continue;
        bool redo = mask[p] || std::fabs(tune[p] - 1.f) > 1e-6f || std::fabs(rateK - 1.0) > 1e-9;
        if (!redo) continue;
        double step = rateK * tune[p];
        newLen[i] = (uint32_t)((src->hits[i].len - 1) / step) + (uint32_t)(kBakeTailS * sr);
        total += (size_t)newLen[i] * src->hits[i].ch;
    }
    k->own.resize(total);
    md_chain *work[kPieces];
    for (int p = 0; p < kPieces; p++) work[p] = mask[p] ? md_chain_clone(g_synth.chain(p), sr) : nullptr;
    std::vector<float> in, out;
    size_t at = 0, done = 0;
    for (size_t i = 0; i < src->hits.size(); i++) {
        if (!newLen[i]) { done++; continue; }
        const Hit &h = src->hits[i];
        int p = pieceOf[i], ch = h.ch;
        double step = rateK * tune[p];
        uint32_t n = (uint32_t)((h.len - 1) / step), outn = newLen[i];
        in.assign((size_t)n * ch, 0.f);
        const float k16 = h.scale / 32768.f;               // EQ lineare: la scala si porta dentro e si rinormalizza
        for (uint32_t j = 0; j < n; j++) {                   // ricampionamento lineare (lo stesso della voce)
            double pos = j * step; uint32_t p0 = (uint32_t)pos; float fr = (float)(pos - p0);
            for (int c = 0; c < ch; c++) {
                float a = h.p[p0 * ch + c], b = h.p[(p0 + 1) * ch + c];
                in[(size_t)j * ch + c] = (a + (b - a) * fr) * k16;
            }
        }
        out.assign((size_t)outn * ch, 0.f);
        if (work[p]) md_bake(work[p], in.data(), n, ch, out.data(), outn, mask[p]);
        else std::copy(in.begin(), in.end(), out.begin());
        float peak = 1e-9f;
        for (float x : out) peak = std::max(peak, std::fabs(x));
        const float q = 32767.f / peak;
        int16_t *dst = k->own.data() + at;
        for (size_t j = 0; j < out.size(); j++) dst[j] = (int16_t)std::lrint(out[j] * q);
        k->hits[i] = {dst, outn, (uint8_t)ch, peak * 32768.f / 32767.f};
        at += out.size();
        if ((++done & 31) == 0) progress.store((float)done / src->hits.size());
    }
    for (auto *w : work) if (w) md_chain_free(w);
    // i colpi non rifatti restano nel kit di partenza: stessa frequenza (rateK == 1) e scala
    progress.store(1.f);
    fprintf(stderr, "matdrumd: applicato (%.1f MB di colpi nuovi)\n", total * 2 / 1048576.0);
    return k;
}

[[maybe_unused]] void factory() {
    for (int p = 0; p <= kBus; p++) {
        md_chain *c = g_synth.chain(p);
        for (int s = 0; s < MD_STAGES; s++) md_chain_enable(c, s, 0);
        if (p < kPieces) {
            Strip &st = g_synth.strip(p);
            st.vol = 1.f; st.panL = 1.f; st.panR = 1.f; st.send = 0.f; st.tune = 1.f; st.mute = false; st.solo = false;
        }
    }
}

}  // namespace

// Comandi SysEx 01-03 (stadi, interruttori, mixer), comuni al daemon e alla prova offline. a = argomenti senza F7.
// Restituisce true se tocca qualcosa che la Statica applica ai campioni (EQ, intonazione): si deve tornare in Live.
static float v14(const uint8_t *p) { return ((p[0] & 0x7F) << 7 | (p[1] & 0x7F)) / 16383.f; }

static bool applyCmd(uint8_t cmd, const uint8_t *a, unsigned left) {
    if (cmd == 1 && left >= 3) {
        int p = a[0], s = a[1], np = a[2];
        md_chain *c = g_synth.chain(p);
        if (!c || s >= MD_STAGES || np > MD_MAXP || left < 3u + 2u * np) return false;
        double v[MD_MAXP];
        for (int i = 0; i < np; i++) v[i] = v14(a + 3 + 2 * i);
        md_chain_set(c, s, v, np);
        return p < kPieces && ((MD_BAKEABLE >> s) & 1);     // toccare uno stadio applicato torna in Live
    } else if (cmd == 2 && left >= 3) {
        md_chain *c = g_synth.chain(a[0]);
        if (!c || a[1] >= MD_STAGES) return false;
        md_chain_enable(c, a[1], a[2]);
        return a[0] < kPieces && ((MD_BAKEABLE >> a[1]) & 1);
    } else if (cmd == 3 && left >= 4) {
        int p = a[0], k = a[1];
        if (p >= kPieces) return false;
        float v = v14(a + 2);
        Strip &s = g_synth.strip(p);
        switch (k) {
        case 0: s.vol = v <= 0.f ? 0.f : std::pow(10.f, (v * 66.f - 60.f) / 20.f); break;   // -60..+6 dB, 0 = muto
        case 1: {
            float th = v * 1.5707963f;
            bool mid = std::fabs(v - .5f) < 1e-3f;
            s.panL = mid ? 1.f : std::cos(th) * 1.4142135f;
            s.panR = mid ? 1.f : std::sin(th) * 1.4142135f;
            break;
        }
        case 2: s.send = v; break;
        case 3: s.mute = v >= .5f; break;
        case 4: s.solo = v >= .5f; break;
        case 5: s.tune = std::exp2((v - .5f) * 2.f); return true;   // +-12 semitoni (si applica ai campioni)
        }
    }
    return false;
}

#ifdef MATDRUM_OFFLINE
// Prova senza JACK: 4 battute di rock a 120 BPM con sedicesimi di charlie, fill di tom e crash, piu' una raffica di
// 32 colpi in un blocco (furto di voci). Scrive un WAV stereo a 16 bit; stampa picco, NaN e CPU.
//   g++ -O2 -DMATDRUM_OFFLINE -I../mateq matdrumd.cpp matdrum_fx.c -o matdrum_test
//   ./matdrum_test KIT_DIR out.wav [frequenza] [preset|file]     preset: 0 niente, 1 catena completa Live, 2 Statica, 3 solo EQ Live, 4 solo EQ Statica
#include <chrono>
int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "uso: matdrum_test KIT_DIR out.wav [frequenza] [preset]\n"); return 2; }
    // preset puo' essere anche un file: una riga per SysEx in esadecimale senza F0/F7 (7D 4D 44 cmd ...), come quelli
    // del server (tools/matdrum_render.py). 04 01 = Statica.
    const char *pfile = argc > 4 && !isdigit((unsigned char)argv[4][0]) ? argv[4] : nullptr;
    const int sr = argc > 3 ? atoi(argv[3]) : 48000, secs = 10, preset = argc > 4 && !pfile ? atoi(argv[4]) : 0;
    flushDenormals();
    g_synth.init((float)sr);
    Kit *k = loadKit(argv[1]);
    if (!k) return 1;
    if (preset) {     // tutto acceso: gate, transient, EQ, comp, drive su ogni pezzo + colla sul bus
        const double gate[5] = {.3, .2, .2, .4, .6}, tr[2] = {.75, .35}, comp[6] = {.5, .4, .3, .4, .2, .7},
                     drv[6] = {.25, .6, .5, 0, .5, .5}, glue[6] = {.6, .2, .6, .5, .1, 1};
        double eq[18] = {1, .35, .25, .2311, .55, .3333, .5, .45, .4, .4, .5, .7, .6, .4, .75, .8, .5, .3333};
        for (int p = 0; p < kPieces; p++) {
            md_chain *c = g_synth.chain(p);
            md_chain_set(c, MD_GATE, gate, 5); md_chain_set(c, MD_TRANS, tr, 2); md_chain_set(c, MD_EQ, eq, 18);
            md_chain_set(c, MD_COMP, comp, 6); md_chain_set(c, MD_DRIVE, drv, 6);
            for (int s = 0; s < MD_STAGES; s++) md_chain_enable(c, s, preset >= 3 ? s == MD_EQ : 1);
            g_synth.strip(p).send = .3f;
        }
        md_chain_set(g_synth.chain(kBus), MD_COMP, glue, 6); md_chain_enable(g_synth.chain(kBus), MD_COMP, preset < 3);
    }
    bool fileStatic = false;
    if (pfile) {
        FILE *pf = fopen(pfile, "r");
        if (!pf) { fprintf(stderr, "non leggo %s\n", pfile); return 1; }
        char line[4096];
        while (fgets(line, sizeof line, pf)) {
            uint8_t m[1024]; unsigned n = 0; char *q = line, *end;
            for (long v; n < sizeof m && (v = strtol(q, &end, 16), end != q); q = end) m[n++] = (uint8_t)v;
            if (n < 4 || m[0] != 0x7D || m[1] != 0x4D || m[2] != 0x44) continue;
            if (m[3] == 4 && n > 4) fileStatic = m[4] != 0;
            else applyCmd(m[3], m + 4, n - 4);
        }
        fclose(pf);
    }
    if (preset == 2 || preset == 4 || fileStatic) {
        std::atomic<float> prog{0.f};
        auto t0 = std::chrono::steady_clock::now();
        Kit *b = bakeKit(k, prog);
        printf("Applica: %.2f s\n", std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
        if (b) { delete g_synth.setKit(b); } else delete g_synth.setKit(k);
    } else delete g_synth.setKit(k);
    struct Ev { double beat; int note, vel; };
    std::vector<Ev> ev;
    for (int bar = 0; bar < 4; bar++) {
        double b0 = bar * 4.0;
        for (int s = 0; s < 16; s++) ev.push_back({b0 + s * .25, s == 14 && bar == 1 ? 46 : 42, s % 4 == 0 ? 100 : s % 2 ? 55 : 80});
        ev.push_back({b0, 36, 110}); ev.push_back({b0 + 2.5, 36, 95});
        ev.push_back({b0 + 1, 38, 105}); ev.push_back({b0 + 3, 38, 110}); ev.push_back({b0 + 3.75, 38, 30});
        if (bar == 3) for (int s = 0; s < 4; s++) ev.push_back({b0 + 3 + s * .25, s < 2 ? 48 : 43, 100});
    }
    ev.push_back({0, 49, 120}); ev.push_back({16, 49, 127}); ev.push_back({16, 36, 120});
    for (int i = 0; i < 32; i++) ev.push_back({17.0, 38 + (i % 12), 90});
    std::sort(ev.begin(), ev.end(), [](const Ev &a, const Ev &b) { return a.beat < b.beat; });
    const int block = 256;
    float bl[block], br[block], sl[block], sr2[block];
    std::vector<int16_t> out;
    double busy = 0; float peak = 0; bool bad = false; size_t e = 0;
    g_synth.render(bl, br, sl, sr2, block);   // a vuoto: il callback prende il kit (come all'avvio del daemon)
    for (int b = 0; b < sr * secs / block; b++) {
        double beatNow = (double)(b + 1) * block / sr * 2.0;
        while (e < ev.size() && ev[e].beat < beatNow) { g_synth.noteOn(ev[e].note, ev[e].vel); e++; }
        auto t0 = std::chrono::steady_clock::now();
        g_synth.render(bl, br, sl, sr2, block);
        busy += std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        delete g_synth.retired();
        for (int i = 0; i < block; i++) {
            if (!std::isfinite(bl[i]) || !std::isfinite(br[i]) || !std::isfinite(sl[i])) bad = true;
            peak = std::fmax(peak, std::fmax(std::fabs(bl[i]), std::fabs(br[i])));
            out.push_back((int16_t)std::lrint(std::fmax(-1.f, std::fmin(1.f, bl[i])) * 32767));
            out.push_back((int16_t)std::lrint(std::fmax(-1.f, std::fmin(1.f, br[i])) * 32767));
        }
    }
    FILE *f = fopen(argv[2], "wb");
    if (!f) { fprintf(stderr, "non scrivo %s\n", argv[2]); return 1; }
    uint32_t nb = out.size() * 2, v32; uint16_t v16;
    fwrite("RIFF", 1, 4, f); v32 = 36 + nb; fwrite(&v32, 4, 1, f); fwrite("WAVEfmt ", 1, 8, f);
    v32 = 16; fwrite(&v32, 4, 1, f); v16 = 1; fwrite(&v16, 2, 1, f); v16 = 2; fwrite(&v16, 2, 1, f);
    v32 = sr; fwrite(&v32, 4, 1, f); v32 = sr * 4; fwrite(&v32, 4, 1, f); v16 = 4; fwrite(&v16, 2, 1, f);
    v16 = 16; fwrite(&v16, 2, 1, f); fwrite("data", 1, 4, f); fwrite(&nb, 4, 1, f);
    fwrite(out.data(), 2, out.size(), f);
    fclose(f);
    printf("picco %.3f, NaN/inf: %s, CPU: %.2f%% di un core (%d Hz, preset %s)\n", peak, bad ? "SI" : "no",
           100.0 * busy / secs, sr, pfile ? pfile : std::to_string(preset).c_str());
    return bad ? 1 : 0;
}
#else
#include <alsa/asoundlib.h>
#include <jack/jack.h>

#include <csignal>
#include <malloc.h>

static std::atomic<bool> g_run{true};
static std::atomic<int> g_wantProgram{-1};
static jack_client_t *g_client;
static jack_port_t *g_out[4];
static snd_seq_t *g_seq;

// SysEx dal callback al thread principale: coda a un produttore e un consumatore.
constexpr int kQ = 512, kMsg = 96;
static uint8_t g_q[kQ][kMsg];
static uint8_t g_qLen[kQ];
static std::atomic<unsigned> g_qHead{0}, g_qTail{0};

static void pushSysex(const uint8_t *p, unsigned n) {
    unsigned h = g_qHead.load(std::memory_order_relaxed);
    if (h - g_qTail.load(std::memory_order_acquire) >= kQ || n > kMsg) return;   // piena o troppo lungo: si perde
    memcpy(g_q[h % kQ], p, n);
    g_qLen[h % kQ] = (uint8_t)n;
    g_qHead.store(h + 1, std::memory_order_release);
}

static int process(jack_nframes_t nframes, void *) {
    static bool fz = false;
    if (!fz) { flushDenormals(); fz = true; }
    snd_seq_event_t *ev = nullptr;
    while (snd_seq_event_input(g_seq, &ev) >= 0 && ev) {
        switch (ev->type) {
        case SND_SEQ_EVENT_NOTEON: g_synth.noteOn(ev->data.note.note, ev->data.note.velocity); break;
        case SND_SEQ_EVENT_CONTROLLER: g_synth.cc(ev->data.control.param, ev->data.control.value); break;
        case SND_SEQ_EVENT_KEYPRESS: if (ev->data.note.velocity > 0) g_synth.choke(ev->data.note.note); break;
        case SND_SEQ_EVENT_PGMCHANGE: g_wantProgram.store(ev->data.control.value); break;
        case SND_SEQ_EVENT_SYSEX: {
            const uint8_t *m = (const uint8_t *)ev->data.ext.ptr;
            unsigned n = ev->data.ext.len;
            if (n >= 7 && m[0] == 0xF0 && m[1] == 0x7D && m[2] == 0x4D && m[3] == 0x44 && m[4] == 0x08)
                g_synth.previewOn(m[5] & 0x7F, m[6] & 0x7F);   // colpo dell'anteprima: le voci sono del callback
            else pushSysex(m, n);
            break;
        }
        default: break;
        }
    }
    float *b[4];
    for (int i = 0; i < 4; i++) b[i] = (float *)jack_port_get_buffer(g_out[i], nframes);
    g_synth.render(b[0], b[1], b[2], b[3], (int)nframes);
    return 0;
}

static void onSignal(int) { g_run = false; }

// Kit: li crea e li libera solo il thread principale, con un conteggio di riferimenti: uno per chi li tiene
// (g_k.orig, g_k.baked), uno finche' il callback li puo' usare (da setKit fino al ritorno da retired() o da setKit),
// uno per ogni kit applicato che ne usa i campioni (parent).
struct Kits {
    std::vector<std::string> dirs;
    std::string root;
    int current = 0;
    Kit *orig = nullptr, *baked = nullptr;
    bool statica = false;
    std::atomic<float> progress{1.f};
};
static Kits g_k;

static void unref(Kit *k) {
    while (k && --k->refs == 0) { Kit *p = k->parent; delete k; k = p; }
}

static void play(Kit *k) {           // al callback
    k->refs++;
    unref(g_synth.setKit(k));
}

static void goLive() {
    if (!g_k.statica) return;
    g_k.statica = false;
    if (g_k.orig) play(g_k.orig);
    unref(g_k.baked); g_k.baked = nullptr;
}

static void goStatic() {
    if (!g_k.orig) return;
    g_k.progress = 0.f;
    Kit *b = bakeKit(g_k.orig, g_k.progress);
    g_k.statica = true;
    Kit *old = g_k.baked;
    g_k.baked = nullptr;
    if (b) {
        b->parent = g_k.orig; g_k.orig->refs++;
        b->refs = 1; g_k.baked = b;
        play(b);
    } else { g_k.progress = 1.f; play(g_k.orig); }   // niente da applicare: suona l'originale
    unref(old);
}

// 06: rilegge l'elenco dei kit (uno nuovo, rinominato o tolto) e tiene quello in uso se c'e' ancora; se e' stato
// riscritto (stessa cartella, file nuovi) lo ricarica. Il server poi rimanda il Program Change col numero nuovo.
static void switchTo(int want);
static void rescan() {
    std::string cur = g_k.current >= 0 && g_k.current < (int)g_k.dirs.size() ? g_k.dirs[g_k.current] : "";
    std::vector<std::string> d = listKits(g_k.root);
    if (d.empty()) return;
    g_k.dirs = d;
    auto it = std::find(d.begin(), d.end(), cur);
    struct stat st;
    bool same = it != d.end() && g_k.orig && stat((cur + "/samples.raw").c_str(), &st) == 0
                && st.st_ino == g_k.orig->ino && st.st_mtime == g_k.orig->mtime;
    if (it != d.end()) g_k.current = (int)(it - d.begin());
    if (!same) {
        // Kit in uso riscritto: in Statica prima si lascia la copia applicata (decine di MB) e si aspetta che il
        // callback la molli, poi si carica il kit nuovo e si riapplica. Altrimenti per un attimo starebbero in RAM
        // kit vecchio, sua copia applicata e kit nuovo (sul Pi: swap e xrun, misurato il 2026-12-21).
        bool wasStatic = g_k.statica;
        if (wasStatic) {
            goLive();
            for (int i = 0; i < 50; i++) {
                usleep(10000);
                bool freed = false;
                while (Kit *r = g_synth.retired()) { unref(r); freed = true; }
                if (freed && !g_synth.busy()) break;
            }
            malloc_trim(0);
        }
        int w = it != d.end() ? g_k.current : 0;
        g_k.current = -1;
        switchTo(w);
        if (wasStatic && !g_k.statica) goStatic();
    }
}

// 07 <nome della cartella in ASCII> 00 <note>: kit di anteprima con le sole note date (un pezzo di un altro kit, da
// ascoltare nel costruttore senza caricarlo tutto); senza nome si toglie. 08 <nota> <velocity>: un colpo
// dell'anteprima, suonato direttamente dal callback (vedi process).
static std::string g_previewName;    // per lo stato: il server aspetta che l'anteprima sia pronta prima del colpo

static void loadPreview(const uint8_t *a, unsigned left) {
    std::string dir;
    unsigned i = 0;
    for (; i < left && a[i]; i++) dir += (char)a[i];
    bool only[128] = {false};
    for (i++; i < left; i++) only[a[i] & 0x7F] = true;
    Kit *k = nullptr;
    if (!dir.empty() && dir.find('/') == std::string::npos && dir != "." && dir != "..") {   // anche .derived-<kit>
        std::string err;
        k = new Kit;
        if (!k->load(g_k.root + "/" + dir, err, only)) {
            fprintf(stderr, "matdrumd: anteprima %s non caricata: %s\n", dir.c_str(), err.c_str());
            delete k; k = nullptr;
        }
    }
    if (k) k->refs = 1;
    unref(g_synth.setPreview(k));
    g_previewName = k ? dir : "";
}

static void switchTo(int want) {
    if (Kit *k = loadKit(g_k.dirs[want])) {
        // In Statica prima si passa al kit nuovo cosi' com'e' e si aspetta che il callback lasci il vecchio
        // (e la sua copia applicata), poi si applica: altrimenti per un attimo stanno in RAM due kit e due
        // copie (fino a ~100 MB bloccati) e il Pi va nello swap (xrun di tutti gli altri motori).
        bool wasStatic = g_k.statica;
        Kit *oldOrig = g_k.orig, *oldBaked = g_k.baked;
        k->refs = 1;
        g_k.orig = k; g_k.baked = nullptr; g_k.current = want; g_k.statica = false;
        play(k);
        unref(oldBaked);
        unref(oldOrig);
        for (int i = 0; i < 50 && (oldOrig || oldBaked); i++) {      // al piu' ~0,5 s (dissolvenza: 30 ms)
            usleep(10000);
            bool freed = false;
            while (Kit *r = g_synth.retired()) { unref(r); freed = true; }
            if (freed && !g_synth.busy()) break;
        }
        malloc_trim(0);
        if (wasStatic) { g_k.statica = false; goStatic(); }   // la modalita' resta: si riapplica sul kit nuovo
    }
    malloc_trim(0);
}

static void handleSysex(const uint8_t *m, unsigned n) {
    if (n < 6 || m[0] != 0xF0 || m[1] != 0x7D || m[2] != 0x4D || m[3] != 0x44) return;
    const uint8_t cmd = m[4];
    const uint8_t *a = m + 5;
    unsigned left = n - 5;
    if (left && a[left - 1] == 0xF7) left--;
    if (cmd >= 1 && cmd <= 3) {
        if (applyCmd(cmd, a, left)) goLive();
    } else if (cmd == 4 && left >= 1) {
        if (a[0]) goStatic(); else goLive();
    } else if (cmd == 5) {
        goLive(); factory();
    } else if (cmd == 6) {
        rescan();
    } else if (cmd == 7) {
        loadPreview(a, left);
    }
}

static void writeState() {
    char buf[512];
    int n = snprintf(buf, sizeof buf, "mode %s\nprogress %.2f\nkit %s\n", g_k.statica ? "static" : "live",
                     g_k.progress.load(), g_k.orig ? g_k.orig->name.c_str() : "-");
    for (int p = 0; p < kPieces && n < (int)sizeof buf - 64; p++)
        n += snprintf(buf + n, sizeof buf - n, "piece %d %.4f %.1f %.1f\n", p, g_synth.activity(p),
                      md_chain_gr(g_synth.chain(p), MD_GATE), md_chain_gr(g_synth.chain(p), MD_COMP));
    n += snprintf(buf + n, sizeof buf - n, "bus %.1f\n", md_chain_gr(g_synth.chain(kBus), MD_COMP));
    if (!g_previewName.empty() && n < (int)sizeof buf - 60)
        n += snprintf(buf + n, sizeof buf - n, "preview %.40s\n", g_previewName.c_str());
    FILE *f = fopen("/dev/shm/matdrum.state.tmp", "w");
    if (!f) return;
    fwrite(buf, 1, n, f);
    fclose(f);
    rename("/dev/shm/matdrum.state.tmp", "/dev/shm/matdrum.state");
}

int main(int argc, char **argv) {
    std::string name = "Matdrum", connect, root = "/home/matteo/matdrum/kits";
    int program = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--client" && i + 1 < argc) name = argv[++i];
        else if (a == "--program" && i + 1 < argc) program = atoi(argv[++i]);
        else if (a == "--jack-connect" && i + 1 < argc) connect = argv[++i];
        else if (a == "--kits" && i + 1 < argc) root = argv[++i];
        else { fprintf(stderr, "uso: matdrumd [--kits CARTELLA] [--client NOME] [--program N] [--jack-connect SX,DX]\n"); return 2; }
    }
    g_k.root = root;
    g_k.dirs = listKits(root);
    if (g_k.dirs.empty()) { fprintf(stderr, "matdrumd: nessun kit in %s\n", root.c_str()); return 1; }

    // Blocchi grandi (kit applicati, decine di MB) sempre con mmap: liberati tornano al sistema. Con la soglia dinamica
    // di glibc dopo il primo finirebbero nello heap e, bloccati da mlockall, resterebbero in RAM per sempre.
    mallopt(M_MMAP_THRESHOLD, 256 * 1024);
    if (mlockall(MCL_CURRENT | MCL_FUTURE))
        fprintf(stderr, "matdrumd: mlockall non riuscita (%s): possibili xrun\n", strerror(errno));
    g_client = jack_client_open(name.c_str(), JackNoStartServer, nullptr);
    if (!g_client) { fprintf(stderr, "matdrumd: JACK non raggiungibile\n"); return 1; }
    const char *pn[4] = {"out_l", "out_r", "rev_l", "rev_r"};
    for (int i = 0; i < 4; i++) g_out[i] = jack_port_register(g_client, pn[i], JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);

    if (snd_seq_open(&g_seq, "default", SND_SEQ_OPEN_INPUT, SND_SEQ_NONBLOCK) < 0) {
        fprintf(stderr, "matdrumd: ALSA seq non disponibile\n"); return 1;
    }
    snd_seq_set_client_name(g_seq, name.c_str());
    // All'accensione il server manda tutta la configurazione (~100 SysEx) di colpo e il callback legge solo a ogni
    // blocco: con i buffer di serie una parte si perderebbe.
    snd_seq_set_client_pool_input(g_seq, 2000);
    snd_seq_set_input_buffer_size(g_seq, 1 << 18);
    if (snd_seq_create_simple_port(g_seq, name.c_str(), SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
                                   SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION) < 0) {
        fprintf(stderr, "matdrumd: porta ALSA non creata\n"); return 1;
    }

    g_synth.init((float)jack_get_sample_rate(g_client));
    g_k.current = program >= 0 && program < (int)g_k.dirs.size() ? program : 0;
    g_k.orig = loadKit(g_k.dirs[g_k.current]);
    if (g_k.orig) { g_k.orig->refs = 1; play(g_k.orig); }

    jack_set_process_callback(g_client, process, nullptr);
    if (jack_activate(g_client)) { fprintf(stderr, "matdrumd: attivazione JACK fallita\n"); return 1; }
    size_t comma = connect.find(',');
    if (comma != std::string::npos) {
        jack_connect(g_client, jack_port_name(g_out[0]), connect.substr(0, comma).c_str());
        jack_connect(g_client, jack_port_name(g_out[1]), connect.substr(comma + 1).c_str());
    }
    fprintf(stderr, "matdrumd: pronto (%s, %u Hz, %zu kit)\n", name.c_str(), jack_get_sample_rate(g_client), g_k.dirs.size());

    signal(SIGINT, onSignal);
    signal(SIGTERM, onSignal);
    int tick = 0;
    while (g_run) {
        usleep(10000);
        unsigned t = g_qTail.load(std::memory_order_relaxed);
        while (t != g_qHead.load(std::memory_order_acquire)) {
            handleSysex(g_q[t % kQ], g_qLen[t % kQ]);
            g_qTail.store(++t, std::memory_order_release);
        }
        bool freed = false;
        while (Kit *r = g_synth.retired()) { unref(r); freed = true; }
        if (freed) malloc_trim(0);
        int want = g_wantProgram.exchange(-1);
        if (want >= 0 && want < (int)g_k.dirs.size() && want != g_k.current) switchTo(want);
        while (Kit *r = g_synth.retiredPreview()) { unref(r); malloc_trim(0); }
        if (++tick % 10 == 0) writeState();
    }
    jack_client_close(g_client);
    snd_seq_close(g_seq);
    return 0;
}
#endif
