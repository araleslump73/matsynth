"""Clip del batterista nel DAW (mixin di MultiTrackDAW).

Una clip batterista e' una clip MIDI con in piu' `clip['drums']` (impostazioni di
drummer.normalize_settings). Le sue note sono normali eventi della traccia con
l'ID della clip, riscritte quando cambia qualcosa che le determina: impostazioni,
posizione, clip batterista vicine, metro, e la musica delle altre tracce che il
batterista ascolta (drum_follow). Il confronto e' fatto fra prima e dopo ogni
modifica (`_edit`), cosi' sposta, ridimensiona, dividi, modifiche alle note ecc.
non devono saperne nulla. Aprendo un progetto e alla fine di una registrazione
le clip batterista si rigenerano tutte.

`clip['drums']` non si modifica mai sul posto: si assegna un dict nuovo (gli
snapshot di Annulla copiano le clip in modo superficiale).

Una clip bloccata (`drums['locked']`) non si rigenera mai: le sue note restano quelle
che c'erano quando e' stata bloccata, qualunque cosa cambi nel brano (musica, clip
vicine, metro, tempo). Per questo le sue note si modificano a mano (piano roll, eventi,
automazioni) come quelle di una clip MIDI; sbloccandola le modifiche si perdono. Sposta, dividi, duplica, copia la trattano come una clip MIDI
(le note viaggiano con lei); le sue impostazioni non si cambiano finche' non la si
sblocca, e sbloccandola torna a seguire il brano (si rigenera).
"""

import time
from array import array

import drum_follow
import drummer
import project_store
import sound_ring

MAX_DRUM_BEATS = 2048.0
TRACK_MIX = ('cymbals', 'dynamics') + tuple(drummer.VOLUME_PARTS)   # di tutta la traccia, non della singola clip


def is_locked(clip):
    """La clip batterista e' bloccata: le sue note non si rigenerano."""
    return bool(clip.get('drums') and clip['drums'].get('locked'))


def _sound(drums):
    """Le impostazioni che decidono le note (il blocco no: bloccare una clip non cambia le vicine)."""
    return {k: v for k, v in drums.items() if k != 'locked'}


def _pedal(events):
    """[(giu', su)] del pedale del sustain (CC 64) in una lista di eventi."""
    out, down = [], None
    for beat, data in events:
        if not isinstance(data, (list, tuple)) or len(data) < 3 or (data[0] & 0xF0) != 0xB0 or data[1] != 64:
            continue
        if data[2] >= 64 and down is None:
            down = beat
        elif data[2] < 64 and down is not None:
            if beat > down:
                out.append((down, beat))
            down = None
    if down is not None and events:
        out.append((down, max(down, events[-1][0])))
    return out


class DrummerClipsMixin:

    _drum_before = None      # firme all'ingresso della modifica; None = non rigenerare
    _drum_live_gen = 0       # sale a ogni rigenerazione: il Play in corso ricarica gli eventi
    _drum_ctx = {}           # {id clip: SongContext} dell'ultimo piano
    soundfont_path = None    # funzione -> percorso del SoundFont caricato (la imposta app.py), o None

    # ── rigenerazione ─────────────────────────────────────────────────

    def _drum_meter(self):
        """drummer.drum_meter del metro del brano: come lo suona il batterista (DrumShape), o None se non lo suona."""
        return drummer.drum_meter(self.beats_per_measure, getattr(self, 'beat_unit', 4), getattr(self, 'beat_groups', None))

    def _drum_playable(self):
        """Il batterista sa suonare almeno uno dei metri del brano (con i cambi di metro: un tratto in un metro che
        non sa suonare resta muto, il resto suona)."""
        return any(drummer.drum_meter(*m) is not None for _bar, m in self.meter_map.key)

    def _refuse_drum_meter(self):
        """True (con errore DRUM_METER) se il batterista non sa suonare nessun metro del brano."""
        if self._drum_playable():
            return False
        text = f"{self.beats_per_measure}/{getattr(self, 'beat_unit', 4)}"
        self._nope('DRUM_METER', f'Il batterista non suona in {text}: la battuta deve avere almeno due pulsazioni',
                   {'meter': text})
        return True

    def _drum_music(self):
        """{canale: [(nota, vel, inizio, fine)]} delle tracce MIDI che il batterista puo'
        ascoltare: attive, con note, senza clip batterista. Le note di un canale si
        ricalcolano solo se la sua lista di eventi e' cambiata (le modifiche ne
        creano una nuova; la registrazione la allunga)."""
        cache = self.__dict__.setdefault('_drum_notes_cache', {})
        out, pedal = {}, {}
        for ch in range(16):
            events = self.tracks.get(ch)
            if not events or not self.track_active[ch] or any('drums' in c for c in self.clips[ch]):
                cache.pop(ch, None)
                continue
            hit = cache.get(ch)
            if hit is None or hit[0] is not events or hit[1] != len(events):
                notes = self._build_notes_full(events)[0]
                hit = cache[ch] = (events, len(events), [(n, v, s, e) for n, v, s, e, _a, _b in notes if v > 0],
                                   _pedal(events))
            out[ch] = hit[2]
            if hit[3]:
                pedal[ch] = hit[3]
        self._drum_pedal = pedal
        self._drum_rings = self._drum_ring_sources(out)
        return out

    def _drum_ring_sources(self, channels):
        """{canale: (chiave, altezza -> secondi)} per le tracce di cui si conosce il suono:
        quanto tiene una nota prima di spegnersi (sound_ring). Le altre mancano."""
        rings = {}
        try:
            parts = self.router.get_parts() if self.router is not None else []
            path = self.soundfont_path() if callable(self.soundfont_path) else None
        except Exception:                                  # il suono e' un di piu': senza, si segue come prima
            return rings
        for ch in channels:
            if ch < len(parts):
                try:
                    got = sound_ring.ring_for(parts[ch], path, self._sound_analyzed)
                except Exception:
                    got = None
                if got is not None:
                    rings[ch] = got
        return rings

    def _drum_context(self, follow, music, made, shape, origin=0.0):
        """Il SongContext per una scelta di "Segui": 'auto' = tutte le tracce
        tranne il canale 10 (di solito batteria), un numero = quella traccia. `shape` = drummer.drum_meter: il
        contesto e' nei movimenti del batterista (la musica divisa per shape.scale, battute da shape.bar).
        `origin` = inizio (quarti) del tratto a metro costante: le battute si contano da li' (cambi di metro), e
        della musica conta quella da li' in poi."""
        if follow == 'none':
            return None
        mk = (follow, shape, origin)
        if mk in made:
            return made[mk]
        if follow == 'auto':
            source, guide = {ch: n for ch, n in music.items() if ch != 9}, None
        else:
            source, guide = ({follow: music[follow]} if follow in music else {}), follow
        rings = {ch: r for ch, r in getattr(self, '_drum_rings', {}).items() if ch in source}
        # quanto tiene un suono, in battiti: al tempo del brano (beat 0), anche con la traccia Tempo
        key = (follow, shape.bar, shape.scale, origin, tuple((ch, id(n)) for ch, n in sorted(source.items())),
               float(self.bpm), tuple(sorted((ch, r[0]) for ch, r in rings.items())))
        cache = self.__dict__.setdefault('_drum_ctx_cache', {})
        if key not in cache:
            if len(cache) > 32:
                cache.clear()
            pedal = {ch: p for ch, p in getattr(self, '_drum_pedal', {}).items() if ch in source}
            k = shape.scale
            ring = {ch: sound_ring.in_beats(r[1], float(self.bpm) / k) for ch, r in rings.items()}
            if origin:
                o = origin
                source = {ch: [(n, v, s - o, e - o) for n, v, s, e in notes if s >= o - 1e-9]
                          for ch, notes in source.items()}
                source = {ch: notes for ch, notes in source.items() if notes}
                pedal = {ch: [(a - o, b - o) for a, b in p if b > o] for ch, p in pedal.items()}
            if k != 1:
                source = {ch: [(n, v, s / k, e / k) for n, v, s, e in notes] for ch, notes in source.items()}
                pedal = {ch: [(a / k, b / k) for a, b in p] for ch, p in pedal.items()}
            cache[key] = drum_follow.build(source, shape.bar, guide, pedal, ring) if source else None
        made[mk] = cache[key]
        return made[mk]

    def _drum_plan(self):
        """{id clip: argomenti della generazione} per tutte le clip batterista; in
        `self._drum_ctx` il brano ascoltato da ogni tratto. Gli argomenti contengono la
        firma di cio' che la clip ascolta: se la musica intorno cambia, cambiano.
        Una clip bloccata ha None: non si rigenera mai (e sbloccandola si rigenera).

        Una clip che attraversa cambi di metro si suona a TRATTI, uno per metro: argomenti =
        (canale, ((inizio, fine, origine, shape, bpm, impostazioni, prima, dopo, end_fill, firma), ...)).
        Ogni tratto conta le battute dalla sua origine (l'inizio del metro); fra un tratto e l'altro il
        batterista continua (niente intro, fill prima del cambio); intro solo nel primo, finale solo
        nell'ultimo. Un tratto in un metro che non sa suonare ha shape None: resta muto."""
        per_channel = {ch: sorted((c for c in self.clips[ch] if 'drums' in c),
                                  key=lambda c: (c['start_beat'], c['id'])) for ch in range(16)}
        if not any(per_channel.values()):
            self._drum_ctx = {}
            return {}
        if not self._drum_playable():
            # Metro che il batterista non sa suonare: le clip restano come sono (firma vuota) e tornano a seguire
            # il brano appena si torna a un metro supportato (la firma cambia, quindi si rigenerano).
            self._drum_ctx = {}
            return {int(c['id']): None for clips in per_channel.values() for c in clips}
        mm = self.meter_map
        music, made = self._drum_music(), {}
        plan, contexts = {}, {}
        for ch, clips in per_channel.items():
            for i, c in enumerate(clips):
                cid = int(c['id'])
                if is_locked(c):
                    plan[cid] = None
                    continue
                prev = clips[i - 1] if i else None
                nxt = clips[i + 1] if i + 1 < len(clips) else None
                start = float(c['start_beat'])
                end = min(float(c['end_beat']), start + MAX_DRUM_BEATS)
                end_fill = True
                if prev is not None and float(prev['end_beat']) < start - 1e-6:
                    prev = None                                 # c'e' un vuoto: la clip prima non conta
                if nxt is not None and float(nxt['start_beat']) <= end + 1e-6:
                    # La clip dopo entra qui: se anticipa, il lancio lo fa lei.
                    end = float(nxt['start_beat'])
                    end_fill = abs(mm.bar_floor(end) - end) < 1e-6
                else:
                    nxt = None
                follow = c['drums'].get('follow', 'auto')
                own = _sound(c['drums'])
                segs = [(max(start, s0), min(end, s1), s0, m) for s0, s1, _bar, m in mm.segments(start, end)]
                segs = [g for g in segs if g[1] > g[0] + 1e-9] or [(start, end, segs[0][2], segs[0][3])]
                parts = []
                for j, (a, b, origin, m) in enumerate(segs):
                    first, last = j == 0, j == len(segs) - 1
                    dm = drummer.drum_meter(*m)
                    if dm is None:
                        parts.append((a, b, origin, None, 0.0, None, None, None, True, None))
                        continue
                    ctx = self._drum_context(follow if follow != ch else 'none', music, made, dm, origin)
                    contexts[(cid, j)] = ctx
                    # Il tempo all'inizio del tratto: abbellimenti, tasca e umanizzazione sono in ms, quindi un
                    # cambio di tempo riscrive le note.
                    p_prev = (_sound(prev['drums']) if prev else None) if first else own
                    p_next = (_sound(nxt['drums']) if nxt else None) if last else own
                    parts.append((a, b, origin, dm, float(self.tempo.bpm_at(a)), own, p_prev, p_next,
                                  end_fill if last else True,
                                  ctx.signature((a - origin) / dm.scale, (b - origin) / dm.scale) if ctx else None))
                plan[cid] = (ch, tuple(parts))
        self._drum_ctx = contexts
        return plan

    def _drum_generate(self, cid, ch, parts):
        """Le note di una clip batterista dai suoi tratti (_drum_plan), in quarti del brano."""
        out = []
        for j, (a, b, origin, shape, bpm, settings, prev, nxt, end_fill, _sig) in enumerate(parts):
            if shape is None:
                continue                                        # metro che il batterista non sa suonare: tace
            notes = drummer.generate_in(shape, settings, a - origin, b - origin, bpm, channel=ch,
                                        prev_settings=prev, next_settings=nxt, end_fill=end_fill,
                                        context=self._drum_ctx.get((cid, j)))
            out += [(round(beat + origin, 6), data) for beat, data in notes] if origin else notes
        return out

    def _sync_drums_locked(self):
        """Riscrive le note delle clip batterista cambiate durante la modifica."""
        before = self._drum_before
        if before is None or self.is_recording:
            return
        plan = self._drum_plan()
        if not self._drum_playable():
            self._drum_synced = plan                    # niente da suonare: le note restano quelle di prima
            return False
        # Le clip bloccate (args None) restano come sono.
        changed = {cid: args for cid, args in plan.items() if args is not None and before.get(cid) != args}
        for ch in sorted({args[0] for args in changed.values()}):
            mine = {cid: args for cid, args in changed.items() if args[0] == ch}
            events, ids = self.tracks[ch], self._ids(ch)
            keep = [i for i, cid in enumerate(ids) if cid not in mine]
            new_events = [events[i] for i in keep]
            new_ids = array('H', [ids[i] for i in keep])
            for cid, (_ch, parts) in mine.items():
                generated = self._drum_generate(cid, ch, parts)
                new_events += generated
                new_ids += array('H', [cid]) * len(generated)
            self._set_sorted(ch, new_events, new_ids)
            self._density_dirty = True
        self._drum_synced = plan
        if changed:
            # Le note in coda sono nuove: un Play in corso deve passare a queste.
            self._drum_live_gen += 1
        return changed

    def _sound_analyzed(self):
        """Finita in un thread l'analisi di un suono: il batterista ora sa se tiene o si spegne."""
        try:
            self.refresh_drums_for_sound()
        except Exception as e:
            print(f"[DAW] batterista: aggiornamento dopo l'analisi del suono fallito: {e}")

    def refresh_drums_for_sound(self):
        """Cambiato il suono di una traccia o il SoundFont: il batterista che la ascolta
        sente se l'accordo tiene o si spegne, quindi le sue clip si rigenerano (solo
        quelle per cui cambia qualcosa). Nessun Annulla: non e' una modifica del brano."""
        if not any('drums' in c for ch in range(16) for c in self.clips[ch]):
            return
        with self._edit():
            self._drum_before = getattr(self, '_drum_synced', None) or {}
            self._emit_state_change()
        if self.is_playing:
            channels = [ch for ch in range(16) if any('drums' in c for c in self.clips[ch])]
            self.router.release_tracks(channels)

    def _drum_clip_ids(self, channel):
        """Gli ID delle clip batterista della traccia (bloccate o no): le operazioni su tutta la traccia
        (quantizza, trasponi, cancella intervallo) non toccano le loro note."""
        return {int(c['id']) for c in self.clips.get(channel, ()) if 'drums' in c}

    def _drum_readonly_ids(self, channel):
        """Gli ID delle clip batterista non bloccate: le loro note si rigenerano, quindi non si toccano a mano."""
        return {int(c['id']) for c in self.clips.get(channel, ()) if 'drums' in c and not is_locked(c)}

    def _refuse_drum_edit(self, channel, indices):
        """True (con errore) se fra gli eventi `indices` ce n'e' di una clip batterista."""
        drum_ids = self._drum_readonly_ids(channel)
        if drum_ids:
            ids = self._ids(channel)
            if any(isinstance(i, int) and 0 <= i < len(ids) and ids[i] in drum_ids for i in indices):
                self._nope('DRUM_CLIP', 'Note del batterista: blocca la clip per modificarle')
                return True
        return False

    # ── operazioni ────────────────────────────────────────────────────

    def set_drum_clip(self, channel, clip_id=None, start_beat=None, end_beat=None, drums=None,
                      reroll=False, expected_revision=None):
        """Crea (senza `clip_id`, con l'intervallo) o modifica una clip batterista.
        `drums` contiene solo le impostazioni da cambiare; `reroll` chiede una
        variante. Ritorna {clip} o None con last_error."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        if drums is not None and not isinstance(drums, dict):
            return self._nope('BAD_REQUEST', 'drums: oggetto atteso', {'field': 'drums'})
        changes = dict(drums or {})
        if self._refuse_drum_meter():
            return None
        if 'kit' in changes and not isinstance(changes['kit'], dict):
            return self._nope('BAD_REQUEST', 'drums.kit: oggetto atteso', {'field': 'drums.kit'})
        span = None
        if clip_id is None:
            span = self._range_ok(start_beat, end_beat)
            if span is None:
                return None
            if span[1] > project_store.MAX_BEAT or span[1] - span[0] > MAX_DRUM_BEATS:
                return self._nope('BAD_REQUEST', 'Clip troppo lunga', {'field': 'end_beat'})
        # Modificare una clip esistente si puo' anche durante il Play: le note si
        # riscrivono subito e il playback riparte dal punto attuale. Creare una
        # clip nuova no.
        live = clip_id is not None
        changed = False
        with self._edit():
            if self._refuse_transport(allow_playing=live) or not self.check_revision(expected_revision):
                return None
            if clip_id is None:
                # Una clip nuova non ha ancora note da tenere: nasce sbloccata.
                settings = drummer.normalize_settings(
                    {'v': drummer.SETTINGS_VERSION, **self._drum_track_mix(channel), **changes, 'locked': False})
                new_id = self._alloc_clip_id()              # PRIMA dell'undo
                self._push_undo(label='Nuova clip batterista')
                self.track_active[channel] = True
                self._update_audible()
                clip = {'id': new_id, 'start_beat': span[0], 'end_beat': span[1],
                        'name': f'Batteria {new_id}', 'created_at': time.time(), 'drums': settings}
                self.clips[channel].append(clip)
            else:
                clip = self._get_clip(channel, clip_id)
                if clip is None:
                    return None
                old = clip.get('drums')
                if old is None:
                    return self._nope('BAD_REQUEST', 'Non e\' una clip del batterista', {'field': 'clip_id'})
                merged = {**old, **changes, 'kit': {**old['kit'], **changes.get('kit', {})}}
                if merged.get('style') != old['style'] and 'swing' not in changes:
                    merged.pop('swing', None)               # lo swing di base del nuovo stile
                if reroll:
                    merged['seed'] = old['seed'] + 1
                settings = drummer.normalize_settings(merged)
                if settings['locked'] and _sound(settings) != _sound(drummer.normalize_settings(old)):
                    # Bloccata (o bloccata adesso): le note sono quelle, quindi anche le impostazioni.
                    return self._nope('DRUM_LOCKED', 'Clip del batterista bloccata: sbloccala per cambiarla',
                                      {'clip_id': int(clip['id'])})
                updates = [(clip, settings)] if settings != old else []
                shared = {k: settings[k] for k in TRACK_MIX if k in changes}
                if shared:
                    # Sono volumi, non scelte della sezione: valgono per tutte le clip della traccia. Una clip
                    # bloccata li prende nelle impostazioni (le note restano), e li usa quando la si sblocca.
                    updates += [(c, {**c['drums'], **shared}) for c in self.clips[channel]
                                if c is not clip and 'drums' in c
                                and any(c['drums'].get(k) != v for k, v in shared.items())]
                if updates:
                    label = 'Modifica batterista'
                    if settings['locked'] != bool(old.get('locked')):
                        label = 'Blocca batterista' if settings['locked'] else 'Sblocca batterista'
                    self._push_undo(label=label)
                    for target, new in updates:
                        target['drums'] = new
                    changed = not settings['locked']        # bloccare non riscrive nulla
            self._emit_state_change()
        if changed and self.is_playing:
            # Le note in coda sono state riscritte: chiude quelle ancora aperte
            # sul canale, che non avrebbero piu' il loro note-off.
            self.router.release_tracks([channel])
        return {'clip': dict(clip)}

    def _drum_track_mix(self, channel):
        """Le impostazioni comuni alle clip batterista della traccia, per una clip nuova."""
        for c in self.clips[channel]:
            if 'drums' in c:
                return {k: c['drums'][k] for k in TRACK_MIX if k in c['drums']}
        return {}

    def add_drum_track(self, channel, name=None, bars=8, expected_revision=None):
        """Traccia "Batterista" sullo slot `channel`: se era libero lo attiva; aggiunge una clip batterista di
        `bars` battute dopo quel che c'e' gia'. Un solo Annulla. Ritorna {channel, clip, new_track} o None."""
        self.last_error = None
        if not self._channel_ok(channel) or self._refuse_drum_meter():
            return None
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            new_track = not self.track_active[channel]
            mm = self.meter_map                                   # battute vere, anche coi cambi di metro
            last = max((float(c['end_beat']) for c in self.clips[channel]), default=0.0)
            if self.tracks[channel]:
                last = max(last, self.tracks[channel][-1][0])
            start = float(mm.bar_ceil(last))
            end = float(mm.add_bars(start, bars))
            if end > project_store.MAX_BEAT:
                return self._nope('BAD_REQUEST', 'Non c\'e\' piu\' spazio sulla traccia', {'field': 'channel'})
            new_id = self._alloc_clip_id()                  # PRIMA dell'undo
            self._push_undo(label='Aggiungi batterista')
            if new_track:
                self.track_active[channel] = True
                self.track_names[channel] = str(name or 'Batteria')[:32]
                self.track_colors[channel] = channel
                self.muted[channel] = self.solo[channel] = False
                self._update_audible()
            clip = {'id': new_id, 'start_beat': start, 'end_beat': end, 'name': f'Batteria {new_id}',
                    'created_at': time.time(),
                    'drums': drummer.normalize_settings(self._drum_track_mix(channel))}
            self.clips[channel].append(clip)
            self._emit_state_change()
        return {'channel': channel, 'clip': dict(clip), 'new_track': new_track}

    def convert_drum_clip(self, channel, clip_id, expected_revision=None):
        """"Converti in MIDI": le note restano, la clip diventa una clip normale."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            clip = self._get_clip(channel, clip_id)
            if clip is None:
                return None
            if 'drums' not in clip:
                return self._nope('BAD_REQUEST', 'Non e\' una clip del batterista', {'field': 'clip_id'})
            self._push_undo(label='Converti in MIDI')
            del clip['drums']
            # Le clip vicine non si toccano: la conversione non deve cambiare cio' che si sente.
            self._drum_before = None
            self._emit_state_change()
        return {'clip': dict(clip)}
