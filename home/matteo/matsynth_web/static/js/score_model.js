/* MatSynth - score_model.js: dal note map allo spartito (Leggio dello Studio).
 * Modulo puro, senza DOM e senza dipendenze: gira nella pagina, nel Web Worker (score_worker.js) e sotto Node
 * (tests/js). Le battute arrivano gia' calcolate da meter_map.js ([{start, length, num, den, groups}], in quarti),
 * cosi' il Worker non deve caricare altro.
 *   quantize      -> inizio e fine delle note sulla griglia della battuta (la griglia dipende dal metro)
 *   compileTrack  -> righi (violino, basso o doppio), eventi nota/pausa con figure, punti, legature e travature
 *   estimateKey   -> tonalita' (Krumhansl-Schmuckler pesato per durata) e armatura
 *   spell         -> nome enarmonico secondo la tonalita' (linea delle quinte)
 *   chordOf/chords-> accordi in notazione inglese (Cmaj7, F#m7b5, G/B) sull'insieme delle tracce
 * Le altezze sono MIDI (60 = Do centrale); i tempi sono in quarti (beat del motore). */
(function (root, factory) {
    'use strict';
    var mod = factory();
    if (typeof module === 'object' && module.exports) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.scoreModel = mod; }
})(typeof self !== 'undefined' ? self : this, function () {
    'use strict';

    var EPS = 1e-6;
    var LETTERS = ['C', 'D', 'E', 'F', 'G', 'A', 'B'];
    var LETTER_PC = [0, 2, 4, 5, 7, 9, 11];

    /* ── Griglia e gruppi dal metro ─────────────────────────────────── */

    // Passo della griglia (in quarti) per una battuta. mode: 'auto' | '8' | '16' | 'tri'.
    // Auto: sedicesimi; in /2 ottavi; con poche pulsazioni lunghe (2/2) resta leggibile.
    function gridFor(bar, mode) {
        var pulse = 4 / (bar.den || 4);
        if (mode === '8') return 0.5;
        if (mode === '16') return 0.25;
        if (mode === 'tri') return pulse / 3;
        return bar.den === 2 ? 0.5 : 0.25;
    }

    function isCompound(bar) {
        return bar.den >= 8 && !bar.groups && bar.num % 3 === 0 && bar.num > 3;
    }

    // Gruppi di travatura (offset dall'inizio della battuta, in quarti): da beat_groups (7/8 = 2+2+3), metri
    // composti a pulsazioni puntate (6/8 = 3+3), altrimenti una pulsazione (4/4 = quarti).
    function groupsOf(bar) {
        var pulse = 4 / (bar.den || 4), sizes = [];
        if (bar.groups && bar.groups.length) sizes = bar.groups.slice();
        else if (isCompound(bar)) for (var i = 0; i < bar.num / 3; i++) sizes.push(3);
        else if (bar.den >= 8) {                                   // 7/8 -> 2+2+3 (come units.js)
            if (bar.num <= 3) sizes.push(bar.num);
            else {
                var n = bar.num;
                while (n > 3 || n === 2) { sizes.push(2); n -= 2; }
                if (n) sizes.push(n);
            }
        } else for (var k = 0; k < bar.num; k++) sizes.push(1);
        var out = [0], acc = 0;
        for (var j = 0; j < sizes.length; j++) { acc += sizes[j] * pulse; out.push(acc); }
        return out;                                                 // confini, da 0 alla lunghezza della battuta
    }

    // Confini "forti" che una figura non attraversa se non parte da li': i gruppi, piu' la meta' battuta in 4/4.
    function strongOf(bar, groups) {
        var s = groups.slice();
        if (bar.num === 4 && bar.den === 4) s = [0, 2, 4];
        return s;
    }

    /* ── Battute ────────────────────────────────────────────────────── */

    function barIndexAt(bars, beat) {
        var lo = 0, hi = bars.length - 1, r = 0;
        while (lo <= hi) { var mid = (lo + hi) >> 1; if (bars[mid].start <= beat + EPS) { r = mid; lo = mid + 1; } else hi = mid - 1; }
        return r;
    }

    // Allinea `beat` alla griglia della battuta che lo contiene.
    function snap(bars, beat, mode) {
        var b = bars[barIndexAt(bars, beat)], step = gridFor(b, mode);
        return b.start + Math.round((beat - b.start) / step) * step;
    }

    // [[pitch, start, end]] -> [[pitch, qStart, qEnd]] ordinate per inizio; durata minima un passo.
    function quantize(notes, bars, mode) {
        var out = [];
        for (var i = 0; i < notes.length; i++) {
            var n = notes[i], a = snap(bars, n[1], mode), e = snap(bars, n[2], mode);
            if (e <= a + EPS) e = a + gridFor(bars[barIndexAt(bars, a)], mode);
            out.push([n[0], round6(a), round6(e)]);
        }
        out.sort(function (x, y) { return x[1] - y[1] || x[0] - y[0]; });
        return out;
    }

    /* ── Tonalita' e nomi ───────────────────────────────────────────── */

    var MAJOR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88];
    var MINOR = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17];

    function corr(x, prof, rot) {
        var mx = 0, mp = 0, i;
        for (i = 0; i < 12; i++) { mx += x[i]; mp += prof[i]; }
        mx /= 12; mp /= 12;
        var num = 0, dx = 0, dp = 0;
        for (i = 0; i < 12; i++) {
            var a = x[(i + rot) % 12] - mx, b = prof[i] - mp;
            num += a * b; dx += a * a; dp += b * b;
        }
        return dx && dp ? num / Math.sqrt(dx * dp) : 0;
    }

    // Quinte (-7..7) della tonalita' maggiore con tonica `pc`, con meno alterazioni possibile.
    function fifthsOfMajor(pc) {
        var k = (pc * 7) % 12;
        return k > 6 ? k - 12 : k;
    }

    // Tonalita' da una o piu' liste di note: {tonic, mode: 'major'|'minor', fifths, name}.
    function estimateKey(lists) {
        var w = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], any = false;
        lists.forEach(function (notes) {
            for (var i = 0; i < notes.length; i++) {
                var n = notes[i];
                w[((n[0] % 12) + 12) % 12] += Math.max(0.05, Math.min(4, n[2] - n[1]));
                any = true;
            }
        });
        if (!any) return keyFrom(0, 'major');
        var best = -2, tonic = 0, mode = 'major';
        for (var r = 0; r < 12; r++) {
            var a = corr(w, MAJOR, r), b = corr(w, MINOR, r);
            if (a > best + 1e-9) { best = a; tonic = r; mode = 'major'; }
            if (b > best + 1e-9) { best = b; tonic = r; mode = 'minor'; }
        }
        return keyFrom(tonic, mode);
    }

    function keyFrom(tonic, mode) {
        var f = fifthsOfMajor(mode === 'minor' ? (tonic + 3) % 12 : tonic);
        var name = pcName(tonic, f) + (mode === 'minor' ? 'm' : '');
        return { tonic: tonic, mode: mode, fifths: f, name: name };
    }

    // Tonalita' scritta a mano ("Bb", "F#m"); null se non valida.
    function parseKey(text) {
        var m = /^([A-G])([#b]?)(m?)$/.exec(String(text || '').trim());
        if (!m) return null;
        var acc = m[2] === '#' ? 1 : m[2] === 'b' ? -1 : 0;
        var pc = LETTER_PC[LETTERS.indexOf(m[1])] + acc;
        var fifths = 'FCGDAEB'.indexOf(m[1]) - 1 + 7 * acc - (m[3] ? 3 : 0);
        if (Math.abs(fifths) > 7) return null;
        return { tonic: (pc + 12) % 12, mode: m[3] ? 'minor' : 'major', fifths: fifths, name: m[0] };
    }

    // Tonalita' per la scelta a mano, comprese le coppie enarmoniche ai due estremi.
    function keyList() {
        var out = [];
        for (var f = -6; f <= 6; f++) out.push(parseKey(nameAtFifth(f)));
        for (var g = -6; g <= 6; g++) out.push(parseKey(nameAtFifth(g + 3) + 'm'));
        return out;
    }

    // Posizione k sulla linea delle quinte (C=0, G=1, F=-1) per la classe `pc`, la piu' vicina al centro della
    // tonalita'; a parita' diesis nelle tonalita' coi diesis, bemolle in quelle coi bemolle. In minore il pari
    // e' tra la sensibile e il suo enarmonico (C#/Db in Re minore): vince sempre il diesis.
    function fifthPos(pc, fifths, minor) {
        var k0 = (((pc % 12) + 12) % 12) * 7 % 12, center = (fifths || 0) + 2;
        var best = null;
        for (var k = k0 - 24; k <= k0 + 24; k += 12) {
            var d = Math.abs(k - center);
            if (best === null || d < best.d - EPS || (Math.abs(d - best.d) < EPS && (fifths >= 0 || minor ? k > best.k : k < best.k))) best = { k: k, d: d };
        }
        return best.k;
    }
    function letterOf(k) { return [0, 4, 1, 5, 2, 6, 3][((k % 7) + 7) % 7]; }
    function accOf(k) { return Math.floor((k + 1) / 7); }

    function pcName(pc, fifths, minor) {
        return nameAtFifth(fifthPos(pc, fifths, minor));
    }
    function nameAtFifth(k) {
        var a = accOf(k);
        return LETTERS[letterOf(k)] + (a > 0 ? repeat('#', a) : a < 0 ? repeat('b', -a) : '');
    }

    // {letter (0=C..6=B), acc (-2..2), octave, step (gradino diatonico: ottava*7+lettera), name}
    function spell(pitch, fifths, minor) {
        var pc = ((pitch % 12) + 12) % 12, k = fifthPos(pc, fifths, minor), L = letterOf(k), a = accOf(k);
        var octave = Math.round((pitch - LETTER_PC[L] - a) / 12) - 1;
        return { letter: L, acc: a, octave: octave, step: octave * 7 + L, name: LETTERS[L] };
    }
    // Gradino diatonico: C4 = 4*7 + 0 = 28, E4 = 30, G2 = 18.
    function stepOf(sp) { return sp.octave * 7 + sp.letter; }

    // Alterazione in chiave per la lettera L con `fifths` quinte.
    var SHARP_ORDER = [3, 0, 4, 1, 5, 2, 6];      // F C G D A E B
    var FLAT_ORDER = [6, 2, 5, 1, 4, 0, 3];       // B E A D G C F
    function keyAcc(letter, fifths) {
        if (fifths > 0) return SHARP_ORDER.indexOf(letter) < fifths ? 1 : 0;
        if (fifths < 0) return FLAT_ORDER.indexOf(letter) < -fifths ? -1 : 0;
        return 0;
    }

    /* ── Accordi ────────────────────────────────────────────────────── */

    // [suffisso, note base, estensioni]: intervalli come passi sulla linea delle quinte dalla fondamentale
    // (3M=4, 3m=-3, 5=1, 5b=-6, 5#=8, 7=-2, 7M=5, 6/13=3, 7dim=-9, 9=2, b9=-5, #9=9, 11/sus4=-1, #11=6), cosi'
    // la sigla sa anche come si scrive ogni nota (E/G#, non E/Ab). L'ordine conta a parita' di punteggio.
    // Le estensioni (9, 11, 13...) non possono stare al basso: F/G, non Fadd9/G.
    var CHORD_DEFS = [
        ['', [0, 4, 1]], ['m', [0, -3, 1]], ['7', [0, 4, 1, -2]], ['maj7', [0, 4, 1, 5]], ['m7', [0, -3, 1, -2]],
        ['5', [0, 1]], ['dim', [0, -3, -6]], ['aug', [0, 4, 8]], ['sus4', [0, -1, 1]], ['sus2', [0, 2, 1]],
        ['6', [0, 4, 1, 3]], ['m6', [0, -3, 1, 3]], ['m7b5', [0, -3, -6, -2]], ['dim7', [0, -3, -6, -9]],
        ['m(maj7)', [0, -3, 1, 5]], ['9', [0, 4, 1, -2], [2]], ['maj9', [0, 4, 1, 5], [2]], ['m9', [0, -3, 1, -2], [2]],
        ['add9', [0, 4, 1], [2]], ['7sus4', [0, -1, 1, -2]], ['madd9', [0, -3, 1], [2]], ['6/9', [0, 4, 1, 3], [2]],
        ['13', [0, 4, 1, -2], [3]], ['7b9', [0, 4, 1, -2], [-5]], ['7#9', [0, 4, 1, -2], [9]],
        ['m11', [0, -3, 1, -2], [-1]], ['maj7#11', [0, 4, 1, 5], [6]]
    ];
    function semis(k) { return ((k * 7) % 12 + 12) % 12; }
    var CHORDS = CHORD_DEFS.map(function (d) {
        var off = d[1].concat(d[2] || []), extMask = 0;
        (d[2] || []).forEach(function (k) { extMask |= 1 << semis(k); });
        var iv = off.map(semis);
        // senza settima la quinta regge l'accordo: C-E-A e' Am/C, non un C6 senza quinta
        var has7 = iv.indexOf(10) >= 0 || iv.indexOf(11) >= 0 || d[0] === 'dim7';
        return { suffix: d[0], iv: iv, off: off, extMask: extMask, missFifth: has7 ? 0.2 : 0.7 };
    });
    function chordDef(suffix) {
        for (var c = 0; c < CHORDS.length; c++) if (CHORDS[c].suffix === suffix) return CHORDS[c];
        return null;
    }

    // Posizione della fondamentale sulla linea delle quinte: quella che scrive le note dell'accordo piu' vicine
    // alla tonalita' (Ab e Db in Do maggiore, G#dim in La minore, F#m7b5 in Do), evitando Fb/Cb/E#/B#
    // se non sono della scala.
    function rootPos(pc, def, fifths) {
        var center = (fifths || 0) + 2, k0 = semis(pc), best = null;   // pc*7 mod 12: anche semitoni -> quinte
        for (var k = k0 - 24; k <= k0 + 24; k += 12) {
            var cost = 0;
            for (var j = 0; j < def.off.length; j++) cost += Math.abs(k + def.off[j] - center);
            if ((k <= -7 || k >= 11) && (k < center - 3 || k > center + 3)) cost += 20;
            if (!best || cost < best.cost - EPS || (Math.abs(cost - best.cost) < EPS && Math.abs(k) < Math.abs(best.k))) best = { k: k, cost: cost };
        }
        return best.k;
    }
    function chordName(root, def, bass, fifths, showBass, minor) {
        var k = rootPos(root, def, fifths), name = nameAtFifth(k) + def.suffix;
        if (!showBass) return name;
        for (var j = 0; j < def.off.length; j++) {
            if ((root + def.iv[j]) % 12 === bass) return name + '/' + nameAtFifth(k + def.off[j]);
        }
        return name + '/' + pcName(bass, fifths, minor);
    }

    // Accordo da pesi per classe di altezza (12 numeri) e basso (classe della nota piu' grave, o -1).
    // Restituisce {root, suffix, bass, name} oppure null (niente da dire, anche con una nota sola).
    // Due note a distanza di quinta sono un power chord (C5). Un basso che non sta nell'accordo non conta come
    // nota estranea (si scrive con lo slash, F/G).
    // Modalita' "principali" (simple): estensioni e sus con settima tornano alla forma base, il basso con slash
    // resta solo se e' un vero rivolto (una nota dell'accordo).
    var SIMPLE = {
        '9': '7', 'maj9': 'maj7', 'm9': 'm7', 'add9': '', '7sus4': '7', 'madd9': 'm', '6/9': '6',
        '13': '7', '7b9': '7', '7#9': '7', 'm11': 'm7', 'maj7#11': 'maj7'
    };
    function chordOf(weights, bass, fifths, simple, minor) {
        var max = 0, i;
        for (i = 0; i < 12; i++) max = Math.max(max, weights[i]);
        if (max <= 0) return null;
        var w = [], present = 0, pcs = [];
        for (i = 0; i < 12; i++) { w[i] = weights[i] / max; if (w[i] >= 0.12) { present++; pcs.push(i); } else w[i] = 0; }
        if (present === 2) {
            var d = (pcs[1] - pcs[0] + 12) % 12;
            if (d !== 7 && d !== 5) return null;
            var pr = d === 7 ? pcs[0] : pcs[1], pdef = chordDef('5');
            return { root: pr, suffix: '5', bass: bass, name: chordName(pr, pdef, bass, fifths, bass >= 0 && bass !== pr, minor) };
        }
        if (present < 3) return null;
        var best = null;
        for (var r = 0; r < 12; r++) {
            if (!w[r]) continue;                                    // la fondamentale deve suonare
            for (var c = 0; c < CHORDS.length; c++) {
                var ch = CHORDS[c], iv = ch.iv, inS = 0, miss = 0, missFifth = 0, mask = 0;
                if (bass >= 0 && bass !== r && (ch.extMask & (1 << ((bass - r + 12) % 12)))) continue;
                for (var j = 0; j < iv.length; j++) {
                    var pc = (r + iv[j]) % 12;
                    mask |= 1 << pc;
                    if (w[pc]) inS += w[pc];
                    else if (iv[j] === 7) missFifth++;
                    else miss++;
                }
                var out = 0, slash = bass >= 0 && bass !== r && !(mask & (1 << bass));
                for (i = 0; i < 12; i++) if (w[i] && !(mask & (1 << i)) && !(slash && i === bass)) out += w[i];
                var score = inS - 1.2 * out - 0.7 * miss - ch.missFifth * missFifth + (bass === r ? 0.4 : 0) - (slash ? 0.35 : 0)
                    - 0.06 * iv.length - 0.001 * c;
                if (!best || score > best.score) best = { score: score, root: r, def: ch };
            }
        }
        if (!best || best.score <= 0.3) return null;
        var def = best.def;
        if (simple && SIMPLE[def.suffix] !== undefined) def = chordDef(SIMPLE[def.suffix]);
        var showBass = bass >= 0 && bass !== best.root;
        if (showBass && simple) {
            showBass = false;
            for (var j2 = 0; j2 < def.iv.length; j2++) if ((best.root + def.iv[j2]) % 12 === bass) showBass = true;
        }
        return { root: best.root, suffix: def.suffix, bass: bass, name: chordName(best.root, def, bass, fifths, showBass, minor) };
    }

    // Linea degli accordi: una finestra per gruppo di travatura (pulsazione o gruppo dei metri dispari),
    // le finestre uguali consecutive si fondono. lists = liste di note quantizzate di tutte le tracce.
    // -> [{start, end, name}] (name '' = niente accordo)
    function chords(lists, bars, fifths, detail, minor) {
        return finish(chordSteps(lists, bars, fifths, detail, minor));
    }

    // Finestre "principali": al massimo due per battuta, spezzate sul confine di gruppo piu' vicino a meta' battuta.
    function mainGroups(gs, length) {
        if (gs.length <= 3) return gs;
        if (length <= 3 + EPS) return [gs[0], gs[gs.length - 1]];
        var mid = gs[1];
        for (var i = 1; i < gs.length - 1; i++) if (Math.abs(gs[i] - length / 2) < Math.abs(mid - length / 2)) mid = gs[i];
        return [gs[0], mid, gs[gs.length - 1]];
    }

    // Accordi piu' corti di un tempo si fondono con quello prima (il primo, con quello dopo); poi le uguali adiacenti.
    function absorbShort(line) {
        var out = [];
        for (var i = 0; i < line.length; i++) {
            var c = { start: line[i].start, end: line[i].end, name: line[i].name };
            var last = out[out.length - 1];
            if (last && last.name === c.name && Math.abs(last.end - c.start) < EPS) { last.end = c.end; continue; }
            if (last && c.end - c.start < 1 - EPS && Math.abs(last.end - c.start) < EPS) { last.end = c.end; continue; }
            out.push(c);
        }
        if (out.length > 1 && out[0].end - out[0].start < 1 - EPS && Math.abs(out[0].end - out[1].start) < EPS) {
            out[1].start = out[0].start; out.shift();
        }
        return out;
    }

    function* chordSteps(lists, bars, fifths, detail, minor) {
        var simple = detail === 'main';
        var all = [];
        lists.forEach(function (l) { for (var i = 0; i < l.length; i++) all.push(l[i]); });
        all.sort(function (a, b) { return a[1] - b[1]; });
        var maxLen = 0;
        for (var m = 0; m < all.length; m++) maxLen = Math.max(maxLen, all[m][2] - all[m][1]);
        var out = [], from = 0, w = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
        for (var bi = 0; bi < bars.length; bi++) {
            if (bi && bi % 32 === 0) yield;
            var bar = bars[bi];
            var gs = groupsOf(bar);
            if (simple) gs = mainGroups(gs, bar.length);
            for (var g = 0; g < gs.length - 1; g++) {
                var a = bar.start + gs[g], b = bar.start + gs[g + 1], len = b - a;
                for (var q = 0; q < 12; q++) w[q] = 0;
                var low = 999, only = -1;
                while (from < all.length && all[from][1] < a - maxLen - EPS) from++;
                for (var i = from; i < all.length && all[i][1] < b - EPS; i++) {
                    var n = all[i], ov = Math.min(b, n[2]) - Math.max(a, n[1]);
                    if (ov <= EPS) continue;
                    var weight = ov / len + (n[1] >= a - EPS ? 0.25 : 0);       // chi attacca nella finestra pesa di piu'
                    var pc = n[0] % 12;
                    if (only === -1) only = pc;
                    else if (only !== pc) only = -2;
                    w[pc] += weight;
                    if (ov >= len * 0.25 - EPS && n[0] < low) low = n[0];
                }
                var ch = chordOf(w, low < 999 ? low % 12 : -1, fifths, simple, minor);
                var name = ch ? ch.name : only >= 0 ? pcName(only, fifths, minor) : '';
                var last = out[out.length - 1];
                if (last && last.name === name && Math.abs(last.end - a) < EPS) last.end = b;
                else out.push({ start: a, end: b, name: name });
            }
        }
        out = out.filter(function (c) { return c.name; });
        return simple ? absorbShort(out) : out;
    }

    /* ── Righi e figure ─────────────────────────────────────────────── */

    // Chiave per le note di una traccia: 'treble' | 'bass' | 'grand'.
    function clefFor(notes) {
        if (!notes.length) return 'treble';
        var lo = 127, hi = 0;
        for (var i = 0; i < notes.length; i++) { lo = Math.min(lo, notes[i][0]); hi = Math.max(hi, notes[i][0]); }
        if (lo >= 53) return 'treble';
        if (hi <= 67) return 'bass';
        return 'grand';
    }

    // Figure scrivibili (in quarti): [durata, base, punti, terzina]
    var FIGS = [[4, 4, 0], [3, 2, 1], [2, 2, 0], [1.5, 1, 1], [1, 1, 0], [0.75, 0.5, 1], [0.5, 0.5, 0],
        [0.375, 0.25, 1], [0.25, 0.25, 0], [0.125, 0.125, 0]];
    var TRI = [[4 / 3, 2], [2 / 3, 1], [1 / 3, 0.5], [1 / 6, 0.25]];

    // Spezza [off, off+len) (offset dalla battuta) in figure: nessuna attraversa un confine forte se non parte da
    // un confine e finisce su un confine. -> [{off, dur, base, dots, tri}]
    function splitDurations(off, len, bar, mode) {
        var groups = groupsOf(bar), strong = strongOf(bar, groups), out = [], p = off, end = off + len;
        var tri = mode === 'tri', pulse = 4 / (bar.den || 4);
        var guard = 0;
        while (end - p > EPS && guard++ < 64) {
            var rem = end - p, pick = null;
            var onStrong = strong.some(function (s) { return Math.abs(s - p) < EPS; });
            var onGroup = groups.some(function (s) { return Math.abs(s - p) < EPS; });
            var nextStrong = Infinity, nextGroup = Infinity;
            strong.forEach(function (s) { if (s > p + EPS) nextStrong = Math.min(nextStrong, s); });
            groups.forEach(function (s) { if (s > p + EPS) nextGroup = Math.min(nextGroup, s); });
            var cands = [];
            FIGS.forEach(function (f) { cands.push({ dur: f[0], base: f[1], dots: f[2], tri: false }); });
            if (tri) TRI.forEach(function (f) { cands.push({ dur: f[0], base: f[1], dots: 0, tri: true }); });
            cands.sort(function (a, b) { return b.dur - a.dur; });
            for (var i = 0; i < cands.length; i++) {
                var c = cands[i], q = p + c.dur;
                if (c.dur > rem + EPS) continue;
                if (c.dur > bar.length + EPS) continue;
                if (tri && !c.tri && !isMult(c.dur, pulse)) continue;     // a terzine: i valori normali solo a pulsazioni intere
                if (c.tri && (c.dur > pulse + EPS || Math.floor((p + EPS) / pulse) !== Math.floor((q - EPS) / pulse))) continue;
                // le terzine solo dentro una pulsazione, e i valori normali non cadono fuori dalla griglia delle terzine
                if (q > nextStrong + EPS && !(onStrong && endsOn(strong, q))) continue;
                if (q > nextGroup + EPS && !onGroup) continue;           // in levare non si scavalca la pulsazione
                if (c.dots && !onGroup && c.dur > 0.5 + EPS) continue;     // niente semiminima puntata in levare
                pick = c; break;
            }
            if (!pick) pick = { dur: Math.min(rem, 0.125), base: 0.125, dots: 0, tri: false };
            out.push({ off: round6(p), dur: pick.dur, base: pick.base, dots: pick.dots, tri: pick.tri });
            p += pick.dur;
        }
        return out;
    }
    function isMult(x, unit) { var r = x / unit; return Math.abs(r - Math.round(r)) < 1e-6; }
    function endsOn(list, q) { return list.some(function (s) { return Math.abs(s - q) < EPS; }); }

    // Eventi di un rigo: segmenti tra tutti i confini (inizi, fini, stanghette) con l'insieme di note che suona;
    // una nota che continua oltre un confine diventa una legatura. Le pause consecutive si uniscono.
    // notes: quantizzate, gia' filtrate per rigo. -> [{start, end, pitches:[{p, tieIn}]}]
    function segments(notes, bars, fromBeat, toBeat) {
        var cuts = {};
        function cut(b) { cuts[round6(b)] = true; }
        cut(fromBeat); cut(toBeat);
        for (var i = 0; i < notes.length; i++) { cut(notes[i][1]); cut(notes[i][2]); }
        bars.forEach(function (b) { cut(b.start); });
        var pts = Object.keys(cuts).map(Number).filter(function (x) { return x >= fromBeat - EPS && x <= toBeat + EPS; })
            .sort(function (a, b) { return a - b; });
        var out = [], idx = 0, active = [];
        for (var k = 0; k < pts.length - 1; k++) {
            var a = pts[k], b = pts[k + 1];
            if (b - a < EPS) continue;
            active = active.filter(function (n) { return n[2] > a + EPS; });
            while (idx < notes.length && notes[idx][1] <= a + EPS) { if (notes[idx][2] > a + EPS) active.push(notes[idx]); idx++; }
            var ps = active.map(function (n) { return { p: n[0], tieIn: n[1] < a - EPS, n: n }; });
            // stessa altezza due volte: resta quella che attacca
            var seen = {};
            ps = ps.filter(function (x) { if (seen[x.p]) return false; seen[x.p] = true; return true; });
            ps.sort(function (x, y) { return x.p - y.p; });
            var last = out[out.length - 1];
            if (!ps.length && last && !last.pitches.length && !crossesBar(bars, last.start, b)) { last.end = b; continue; }
            out.push({ start: a, end: b, pitches: ps });
        }
        return out;
    }
    function crossesBar(bars, a, b) {
        var i = barIndexAt(bars, a);
        return i + 1 < bars.length && bars[i + 1].start < b - EPS;
    }

    // Una traccia -> righi con battute di eventi gia' pronti per il disegno.
    // input: {notes: [[p, s, e]] (grezze), clef?: forzata}; bars: [{start, length, num, den, groups}]
    // -> {clef, qnotes, staves: [{clef, items: [...]}], heads: [{start, end, staff, step, pitch}]}
    // item: {start, dur, base, dots, tri, rest, heads:[{pitch, step, acc (da mostrare o null), tieOut}], bar, group}
    function compileTrack(input, bars, mode, fifths, minor) {
        return finish(trackSteps(input, bars, mode, fifths, minor));
    }

    function* trackSteps(input, bars, mode, fifths, minor) {
        var q = quantize(input.notes || [], bars, mode);
        var clef = input.clef || clefFor(q);
        var parts = clef === 'grand'
            ? [{ clef: 'treble', notes: q.filter(function (n) { return n[0] >= 60; }) }, { clef: 'bass', notes: q.filter(function (n) { return n[0] < 60; }) }]
            : [{ clef: clef, notes: q }];
        var from = bars.length ? bars[0].start : 0, to = bars.length ? bars[bars.length - 1].start + bars[bars.length - 1].length : 0;
        var staves = [];
        for (var i = 0; i < parts.length; i++) {
            var part = parts[i];
            var items = yield* staffItems(part.notes, bars, mode, fifths, from, to, minor);
            staves.push({ clef: part.clef, items: items });
        }
        return { clef: clef, qnotes: q, staves: staves };
    }

    function* staffItems(notes, bars, mode, fifths, from, to, minor) {
        var segs = segments(notes, bars, from, to), items = [];
        var barAcc = null, barNo = -1;
        for (var s = 0; s < segs.length; s++) {
            if (s && s % 256 === 0) yield;
            var sg = segs[s], bi = barIndexAt(bars, sg.start), bar = bars[bi];
            if (bi !== barNo) { barNo = bi; barAcc = {}; }
            var off = round6(sg.start - bar.start), len = round6(Math.min(sg.end, bar.start + bar.length) - sg.start);
            var rest = !sg.pitches.length;
            var groups = groupsOf(bar);
            // battuta intera di pausa: una sola pausa di semibreve al centro
            if (rest && off < EPS && Math.abs(len - bar.length) < EPS) {
                items.push({ start: sg.start, dur: len, base: 4, dots: 0, tri: false, rest: true, whole: true, heads: [], bar: bi, group: -1 });
                continue;
            }
            var figs = splitDurations(off, len, bar, mode);
            var spelled = rest ? [] : sg.pitches.map(function (x) {
                var sp = spell(x.p, fifths, minor);
                return { pitch: x.p, step: stepOf(sp), letter: sp.letter, acc: sp.acc, tieIn: x.tieIn, n: x.n };
            });
            for (var f = 0; f < figs.length; f++) {
                var fg = figs[f], start = round6(bar.start + fg.off), heads = [];
                for (var h = 0; h < spelled.length; h++) {
                    var x = spelled[h], tied = f > 0 || x.tieIn;
                    var show = null;
                    if (!tied) {
                        var cur = barAcc[x.step] !== undefined ? barAcc[x.step] : keyAcc(x.letter, fifths);
                        if (cur !== x.acc) { show = x.acc; barAcc[x.step] = x.acc; }
                    } else if (f === 0 && barAcc[x.step] === undefined) barAcc[x.step] = x.acc;
                    var tieOut = f < figs.length - 1 || x.n[2] > round6(bar.start + fg.off + fg.dur) + EPS;
                    heads.push({ pitch: x.pitch, step: x.step, acc: show, tieOut: tieOut });
                }
                var gi = 0;
                for (var g = 0; g < groups.length - 1; g++) if (fg.off >= groups[g] - EPS) gi = g;
                items.push({ start: start, dur: fg.dur, base: fg.base, dots: fg.dots, tri: fg.tri, rest: rest, heads: heads, bar: bi, group: gi });
            }
        }
        return items;
    }

    // Firma economica di una lista di note: cambia se cambia qualunque nota (per la cache per traccia).
    function signature(notes) {
        var h = notes.length * 2654435761 % 4294967296;
        for (var i = 0; i < notes.length; i++) {
            var n = notes[i];
            h = (h * 31 + n[0] * 7 + Math.round(n[1] * 960) * 13 + Math.round(n[2] * 960)) % 4294967296;
        }
        return notes.length + ':' + h;
    }

    // Tutto in una chiamata (Worker o ripiego nella pagina), con cache per traccia.
    // req: {bars, mode, key: 'auto'|'Bb'..., tracks: [{id, sig, notes, drums}]} -> {key, tracks:[{id, ...}], chords}
    function compile(req, cache, key) {
        return finish(compileSteps(req, cache, key));
    }

    function finish(steps) {
        var item;
        do { item = steps.next(); } while (!item.done);
        return item.value;
    }

    function chooseKey(req) {
        return parseKey(req.key) || estimateKey(req.tracks.filter(function (t) { return !t.drums; })
            .map(function (t) { return t.notes; }));
    }

    function preview(req, key) {
        var bars = req.bars.slice(req.preview.from, req.preview.to);
        var from = bars[0].start, last = bars[bars.length - 1], end = last.start + last.length;
        var tracks = req.tracks.map(function (t) {
            return {
                id: t.id, drums: t.drums, hidden: t.hidden, clef: clefFor(t.notes),
                notes: t.notes.filter(function (n) { return n[2] >= from - 0.5 && n[1] < end + 0.5; })
            };
        });
        return { bars: bars, result: compile({ bars: bars, mode: req.mode, chordDetail: req.chordDetail, tracks: tracks }, null, key) };
    }

    function* compileSteps(req, cache, key) {
        cache = cache || {};
        var bars = req.bars || [], mode = req.mode || 'auto';
        key = key || chooseKey(req);
        var minor = key.mode === 'minor';
        var barsSig = JSON.stringify(bars.map(function (b) { return [b.start, b.length, b.num, b.den, b.groups]; }));
        var tracks = [], lists = [];
        for (var i = 0; i < req.tracks.length; i++) {
            var t = req.tracks[i];
            // hidden: traccia che non si disegna, serve solo agli accordi (basta la quantizzazione)
            var ck = t.id + '|' + t.sig + '|' + mode + '|' + key.fifths + (minor ? 'm' : '') + '|' + barsSig + '|' + (t.drums ? 'd' : t.hidden ? 'h' : '');
            var hit = cache[t.id];
            var value;
            if (hit && hit.key === ck) value = hit.value;
            else {
                value = t.drums ? { drums: true, hits: drumHits(t.notes, bars, mode) }
                    : t.hidden ? { qnotes: quantize(t.notes || [], bars, mode) }
                    : yield* trackSteps(t, bars, mode, key.fifths, minor);
                value.id = t.id;
                cache[t.id] = { key: ck, value: value };
                yield;
            }
            if (!t.hidden) tracks.push(value);
            if (!t.drums) lists.push(value.qnotes);
        }
        var line = yield* chordSteps(lists, bars, key.fifths, req.chordDetail, minor);
        return { key: key, tracks: tracks, chords: line };
    }

    // Batteria: solo i colpi (rombi su una riga), senza altezze.
    function drumHits(notes, bars, mode) {
        var q = quantize(notes || [], bars, mode), seen = {}, out = [];
        q.forEach(function (n) { var k = round6(n[1]); if (!seen[k]) { seen[k] = true; out.push({ start: n[1], end: n[1] + gridFor(bars[barIndexAt(bars, n[1])], mode) }); } });
        return out;
    }

    function round6(v) { return Math.round(v * 1e6) / 1e6; }
    function repeat(s, n) { var o = ''; for (var i = 0; i < n; i++) o += s; return o; }

    return {
        gridFor: gridFor, groupsOf: groupsOf, quantize: quantize, splitDurations: splitDurations,
        estimateKey: estimateKey, parseKey: parseKey, keyList: keyList, keyAcc: keyAcc, spell: spell, stepOf: stepOf,
        pcName: pcName, chordOf: chordOf, chords: chords, absorbShort: absorbShort, clefFor: clefFor, compileTrack: compileTrack,
        compile: compile, compileSteps: compileSteps, chooseKey: chooseKey, preview: preview, signature: signature, barIndexAt: barIndexAt
    };
});
