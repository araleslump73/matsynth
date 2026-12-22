"""Bassista della band dal vivo (band_player.py): che nota suonare su un movimento, dato l'accordo.

Prima versione (fase A del piano "Band dal vivo"): la nota del basso dell'accordo (la fondamentale, o il basso
del rivolto: C/E suona E) su ogni movimento, nell'ottava piu' vicina alla nota di prima, dentro il registro
del basso. Gli stili veri (quinta, walking, passaggi) arrivano dopo.

Fase C: stili. API per band_player (una chiamata a battuta, nel thread di generazione):

    events = plan_bar(style, chord, next_chord, chord_age_beats, bar_q, beats_q, kick_beats, prev_note, rng,
                      intensity)
        -> lista ordinata di (beat_q, ruolo, durata_q, velocity); beat_q in quarti dall'inizio della battuta
           (0 <= beat_q < bar_q). La NOTA NON e' decisa qui: e' un ruolo rispetto all'accordo.
    note = resolve(ruolo, chord, next_chord, prev_note)
        -> nota MIDI 28-55 vicina a prev_note (None senza accordo). Va chiamata al momento dell'invio con
           l'accordo di quell'istante (gli accordi cambiano dal vivo); poi prev_note = nota restituita.

    style           uno di STYLES
    chord/next_chord  chord_live.Chord (next_chord None se ignoto)
    chord_age_beats da quanti movimenti dura l'accordo (all'inizio della battuta): i passaggi ('approach')
                    solo se >= STABLE_BEATS e next_chord noto e diverso
    bar_q, beats_q  lunghezza battuta e inizi dei movimenti, in quarti (beat_positions: 7/8 -> [0, 1, 2], 3.5)
    kick_beats      posizioni (quarti) della cassa del batterista in questa battuta (puo' essere vuoto/None)
    intensity       0-1 (dalla dinamica): piu' note e velocity piu' alte
    rng             random.Random: deterministico a parita' di seme

Ruoli: 'root' (basso dello slash), 'fifth', 'third', 'seventh', 'octave' (fondamentale +-1 ottava),
'ghost' (fondamentale smorzata, velocity bassa), 'approach' (semitono sotto/sopra la nota dell'accordo dopo).
Se al momento dell'invio non c'e' un accordo dopo valido, 'approach' ricade sulla quinta.

Stile 'phrase' (bass_phrases.py, caricato solo quando serve): frasi da 2/4 battute con riempimenti a fine frase,
che seguono il metro (anche dispari e a impulsi) e lo stile della batteria. plan_bar ha argomenti in piu', con
valori predefiniti (le chiamate di prima non cambiano):

    plan_bar(style, chord, next_chord, chord_age_beats, bar_q, beats_q, kick_beats, prev_note, rng, intensity,
             bar_index=0, drum_style='rock', section='verse', history=None)

    bar_index   numero di battuta del brano (le frasi si allineano a gruppi di 4)
    drum_style  stile della batteria (drummer.STYLES) -> famiglia di frasi (bass_phrases.STYLE_FAMILY)
    section     'intro' | 'verse' | 'chorus' | 'bridge' | 'outro': densita' e registro
    history     bass_phrases.History() tenuta da band-gen (None = battute scelte una per una)

Ruoli nuovi (resolve), relativi a qualunque tipo di accordo:
'fifth_up' / 'fifth_low' (quinta sopra / sotto la fondamentale), 'deg2' / 'deg4' / 'deg6' (gradi della scala
coerente col tipo: ionica, misolidia, dorica, locria, esatonale...; sus: la nota sospesa), 'b7' (settima giusta
per il tipo: minore, maggiore su maj7, diminuita su dim), approcci alla fondamentale di next_chord (o, se None,
dell'accordo corrente: dal vivo il dopo non si sa): 'chrom' (semitono, dal lato piu' vicino), 'chrom_up' (da
sotto), 'chrom_down' (da sopra), 'diat' / 'diat_up' / 'diat_down' (grado di scala vicino), 'passing' (nota di
scala fra la nota di prima e la fondamentale), 'approach5' (quinta della fondamentale). Gli approcci scelgono
l'ottava in modo che la fondamentale dopo (ruolo 'root') arrivi a un passo.

Modulo puro.
"""

LOW = 28        # E1
HIGH = 52       # E3: piu' su non e' piu' un basso (era G3; l'utente lo sentiva un'ottava troppo alto, 12-22)
REST = 40       # fin qui (E2) il basso sta comodo; sopra ogni semitono pesa GRAVITY: le frasi non restano in alto
GRAVITY = 1.1
JUMP_TOP = 48   # C3: ottava e quinta sopra la fondamentale salgono al massimo fin qui, se no scendono
HOME = 36       # C2: dove sta la prima nota, senza una nota prima


def beat_positions(num, den, groups=None):
    """Inizi dei movimenti nella battuta, in quarti: le pulsazioni in /4 e /2, gli inizi dei gruppi in /8 e /16
    (7/8 = 2+2+3 -> 0, 1, 2)."""
    import meter
    m = meter.normalize(num, den, groups)
    pulse = meter.pulse_beats(m.den)
    if m.den <= 4:
        return [i * pulse for i in range(m.num)]
    out, at = [], 0
    for g in m.effective_groups:
        out.append(at * pulse)
        at += g
    return out


def note_for(chord, prev=None, low=LOW, high=HIGH):
    """Nota MIDI per `chord` (chord_live.Chord), vicina a `prev`; None senza accordo."""
    if chord is None:
        return None
    pc = chord.bass if chord.bass is not None and chord.bass >= 0 else chord.root
    target = HOME if prev is None else prev
    best = None
    for n in range(low, high + 1):
        if n % 12 == pc and (best is None or abs(n - target) < abs(best - target)
                             or (abs(n - target) == abs(best - target) and n < best)):
            best = n
    return best


# ---------------------------------------------------------------------------------------------- stili

STYLES = ('root', 'root5', 'octaves', 'walking', 'pedal', 'funk', 'ballad', 'phrase')
STABLE_BEATS = 2        # movimenti di accordo fermo prima di concedere un passaggio verso il prossimo
_KICK_TOL = 0.13        # quarti: una cassa "cade" su una posizione se ci sta cosi' vicino


def _near(pc, target, low=LOW, high=HIGH):
    """La nota di classe `pc` nel registro piu' vicina a `target` (a parita', la piu' grave), tirata verso il basso:
    senza, ogni nota cerca la piu' vicina a quella prima e una frase che sale non torna piu' giu'."""
    best = None
    for n in range(low, high + 1):
        if n % 12 == pc:
            cost = abs(n - target) + GRAVITY * max(0, n - REST)
            if best is None or cost < best[0]:
                best = (cost, n)
    return best[1] if best else None


def _bass_pc(chord):
    return chord.bass if chord.bass is not None and chord.bass >= 0 else chord.root


def _interval_pc(chord, intervals):
    """Prima classe dell'accordo a uno degli `intervals` (semitoni dalla fondamentale), o None."""
    have = {(t - chord.root) % 12 for t in chord.tones}
    for i in intervals:
        if i in have:
            return (chord.root + i) % 12
    return None


# ------------------------------------------------------------------- ruoli nuovi (gradi, approcci)

_APPROACH = frozenset(('chrom', 'chrom_up', 'chrom_down', 'diat', 'diat_up', 'diat_down', 'passing', 'approach5'))
_NEW_ROLES = frozenset(('fifth_up', 'fifth_low', 'deg2', 'deg4', 'deg6', 'b7')) | _APPROACH
_SCALES = {}


def _scale(chord):
    """Gradi (intervalli dalla fondamentale) della scala coerente con l'accordo: dict 1..7 -> semitoni."""
    key = (chord.root, chord.tones)
    sc = _SCALES.get(key)
    if sc is not None:
        return sc
    iv = {(t - chord.root) % 12 for t in chord.tones}
    minor = 3 in iv and 4 not in iv
    dimin = minor and 6 in iv and 7 not in iv                  # dim, dim7, m7b5
    third = 4 if 4 in iv else 3 if 3 in iv else 5 if 5 in iv else 2 if 2 in iv else 7
    fifth = 7 if 7 in iv else 6 if 6 in iv else 8 if 8 in iv else 7
    second = 1 if 1 in iv else 2
    fourth = 6 if (6 in iv and 7 in iv and not minor) else 5   # #11 su maj7#11
    sixth = 9 if 9 in iv else 8 if (dimin or 8 in iv) else 9
    if 10 in iv:
        seventh = 10
    elif 11 in iv:
        seventh = 11
    elif 9 in iv and dimin:
        seventh = 9                                            # dim7
    elif minor or third in (5, 2):
        seventh = 10
    else:
        seventh = 11 if 4 in iv and not dimin else 10
    sc = {1: 0, 2: second, 3: third, 4: fourth, 5: fifth, 6: sixth, 7: seventh}
    if len(_SCALES) > 256:
        _SCALES.clear()
    _SCALES[key] = sc
    return sc


def _root_note(chord, prev):
    """La fondamentale come la suona il ruolo 'root' dopo `prev` (torna verso casa se e' salita)."""
    return _near(_bass_pc(chord), prev - 12 if prev - HOME > 8 else prev)


def _approach_cands(role, tc, chord, prev, t):
    if role == 'chrom_up':
        return [t - 1]
    if role == 'chrom_down':
        return [t + 1]
    if role == 'chrom':
        return [t - 1, t + 1]
    sc = _scale(tc)
    below, above = 12 - sc[7], sc[2]
    if role == 'diat_up':
        return [t - below]
    if role == 'diat_down':
        return [t + above]
    if role == 'diat':
        return [t - below, t + above]
    if role == 'approach5':
        f = sc[5]
        return [t - (12 - f), t + f]
    # passing: le note della scala dell'accordo corrente fra prev e t (resolve sceglie quella a meta' strada)
    lo, hi = (prev, t) if prev <= t else (t, prev)
    root, cs = chord.root, set(_scale(chord).values())
    inner = [n for n in range(lo + 1, hi) if (n - root) % 12 in cs]
    if inner:
        return inner
    return [t - 1] if prev < t else [t + 1] if prev > t else [t - 1, t + 1]


def _resolve_new(role, chord, next_chord, prev):
    if role in _APPROACH:
        tc = next_chord if next_chord is not None else chord
        t0 = _root_note(tc, prev)
        for t in sorted((t0, t0 - 12, t0 + 12), key=lambda x: abs(x - prev)):      # l'ottava piu' vicina
            if not LOW <= t <= HIGH:
                continue
            cs = [n for n in _approach_cands(role, tc, chord, prev, t)
                  if LOW <= n <= HIGH and n != t and _root_note(tc, n) == t]
            if cs:      # il passaggio sta a meta' strada, gli altri approcci vicino alla nota di prima
                mid = (prev + t) / 2.0 if role == 'passing' else prev
                return min(cs, key=lambda n: (abs(n - mid), n))
        cs = [n for n in _approach_cands(role, tc, chord, prev, t0) if LOW <= n <= HIGH]
        return min(cs, key=lambda n: (abs(n - prev), n)) if cs else t0
    sc = _scale(chord)
    if role in ('fifth_up', 'fifth_low'):
        r = _root_note(chord, prev)
        up = r + ((chord.root + sc[5] - r) % 12 or 12)
        low = up - 12
        if role == 'fifth_up':
            return up if up <= JUMP_TOP else low
        return low if low >= LOW else up
    if role == 'b7':        # settima "da basso": minore, salvo maj7 (maggiore) e dim7 (diminuita)
        iv = sc[7] if sc[7] == 9 or ((chord.root + 11) % 12 in chord.tones) else 10
        return _near((chord.root + iv) % 12, prev)
    return _near((chord.root + sc[{'deg2': 2, 'deg4': 4, 'deg6': 6}[role]]) % 12, prev)


def resolve(role, chord, next_chord, prev_note):
    """Nota MIDI (28-52) per `role` sull'accordo `chord`, vicina a `prev_note`; None senza accordo."""
    if chord is None:
        return None
    prev = HOME if prev_note is None else prev_note
    if role in _NEW_ROLES:
        return _resolve_new(role, chord, next_chord, prev)
    if role in ('root', 'ghost', 'octave'):
        pc = _bass_pc(chord)
        target = prev - 12 if prev - HOME > 8 else prev      # la fondamentale torna verso casa
        r = _near(pc, target)
        if role != 'octave':
            return r
        return r + 12 if r + 12 <= JUMP_TOP or r - 12 < LOW else r - 12
    if role == 'approach':
        if next_chord is None or next_chord.root == chord.root and _bass_pc(next_chord) == _bass_pc(chord):
            role = 'fifth'
        else:
            t = note_for(next_chord, prev)
            cands = [n for n in (t - 1, t + 1) if LOW <= n <= HIGH]
            if not cands:
                return t
            return min(cands, key=lambda n: (abs(n - prev), n))
    if role == 'third':
        pc = _interval_pc(chord, (4, 3, 7))
    elif role == 'seventh':
        pc = _interval_pc(chord, (10, 11, 9, 7))
    else:   # fifth
        pc = _interval_pc(chord, (7, 6, 8))
    if pc is None:
        pc = _bass_pc(chord)
    return _near(pc, prev)


# Forza: da ~62 (pp) a ~100 (ff). 68-108 sembrava piatto, 45-110 esagerato (12-22)
VEL_BASE, VEL_SPAN = 52, 50


def _vel(rng, intensity, accent=0, ghost=False):
    base = VEL_BASE + VEL_SPAN * intensity + accent
    if ghost:
        base = 26 + 24 * intensity
    return max(1, min(127, int(base + rng.randint(-3, 3))))


def _lens(beats_q, bar_q):
    return [(b, (beats_q[i + 1] if i + 1 < len(beats_q) else bar_q) - b) for i, b in enumerate(beats_q)]


def _on_kick(pos, kicks):
    return any(abs(pos - k) <= _KICK_TOL for k in kicks)


def plan_bar(style, chord, next_chord, chord_age_beats, bar_q, beats_q, kick_beats, prev_note, rng,
             intensity, bar_index=0, drum_style='rock', section='verse', history=None):
    """Linea di basso di una battuta: [(beat_q, ruolo, durata_q, velocity)], vedi docstring del modulo."""
    if chord is None or bar_q <= 0:
        return []
    beats = [b for b in (beats_q or [0]) if 0 <= b < bar_q] or [0]
    kicks = list(kick_beats or ())
    intensity = max(0.0, min(1.0, intensity))
    if style == 'phrase':
        import bass_phrases
        return bass_phrases.plan_bar(chord, next_chord, chord_age_beats, bar_q, sorted(beats), kicks, rng,
                                     intensity, bar_index, drum_style, section, history)
    mv = _lens(beats, bar_q)
    out = []

    if style == 'pedal':
        out.append((0, 'root', bar_q * 0.98, _vel(rng, intensity, 6)))
        if intensity > 0.7 and len(beats) >= 4:
            half = min(beats, key=lambda b: abs(b - bar_q / 2))
            out[0] = (0, 'root', half - 0.02, out[0][3])
            out.append((half, 'root', bar_q - half - 0.02, _vel(rng, intensity)))
    elif style == 'root5':
        for i, (b, d) in enumerate(mv):
            out.append((b, 'root' if i % 2 == 0 else 'fifth', d * 0.9, _vel(rng, intensity, 6 if i == 0 else 0)))
    elif style == 'octaves':
        step = 0.5 if intensity >= 0.25 else None
        for i, (b, d) in enumerate(mv):
            if step is None or d <= step:
                out.append((b, 'root', d * 0.9, _vel(rng, intensity, 6 if i == 0 else 0)))
                continue
            t, k = b, 0
            while t < b + d - 1e-6:
                out.append((t, 'root' if k % 2 == 0 else 'octave', step * 0.9,
                            _vel(rng, intensity, 6 if (i == 0 and k == 0) else 0)))
                t += step
                k += 1
    elif style == 'walking':
        stable = chord_age_beats >= STABLE_BEATS and next_chord is not None and (
            next_chord.root != chord.root or _bass_pc(next_chord) != _bass_pc(chord))
        last_role = None
        for i, (b, d) in enumerate(mv):
            if i == 0:
                role = 'root'
            elif i == len(mv) - 1 and stable and rng.random() < 0.6 + 0.4 * intensity:
                role = 'approach'
            else:
                opts = [r for r in ('third', 'fifth', 'seventh' if intensity > 0.6 else 'octave')
                        if r != last_role]
                role = rng.choice(opts)
            last_role = role
            out.append((b, role, d * 0.95, _vel(rng, intensity, 6 if i == 0 else 0)))
    elif style == 'funk':
        p_scale = 0.6 + 0.8 * intensity
        t, n = 0.0, 0
        while t < bar_q - 1e-6:
            on_mv = any(abs(t - b) < 1e-6 for b in beats)
            on_kick = _on_kick(t, kicks)
            eighth = abs(t * 2 - round(t * 2)) < 1e-6
            if t == 0:
                p = 1.0
            elif on_kick:
                p = 0.95
            elif on_mv:
                p = 0.6 * p_scale
            elif eighth:
                p = 0.4 * p_scale
            else:
                p = 0.3 * p_scale
            if rng.random() < p:
                if on_kick or on_mv:
                    role, vel, d = 'root', _vel(rng, intensity, 8 if t == 0 else 2), 0.3
                elif eighth and rng.random() < 0.5:
                    role, vel, d = 'octave', _vel(rng, intensity), 0.2
                else:
                    role, vel, d = 'ghost', _vel(rng, intensity, ghost=True), 0.15
                out.append((t, role, min(d, bar_q - t), vel))
            t += 0.25
            n += 1
    else:   # 'ballad' (e per uno stile ignoto anche 'root')
        if style != 'ballad':
            for i, (b, d) in enumerate(mv):
                out.append((b, 'root', d * 0.9, _vel(rng, intensity, 6 if i == 0 else 0)))
        else:
            pts = [0.0]
            if len(beats) >= 4:
                pts.append(min(beats[1:], key=lambda b: abs(b - bar_q / 2)))
            if intensity >= 0.3:
                for b in beats[1:]:
                    if _on_kick(b, kicks) and all(abs(b - p) > 0.9 for p in pts):
                        pts.append(b)
            pts.sort()
            for i, p in enumerate(pts):
                end = pts[i + 1] if i + 1 < len(pts) else bar_q
                role = 'fifth' if (i > 0 and p != pts[1] and intensity > 0.6) else 'root'
                out.append((p, role, max(0.1, end - p - 0.1), _vel(rng, intensity, 6 if i == 0 else 0)))
    out.sort(key=lambda e: e[0])
    return out
