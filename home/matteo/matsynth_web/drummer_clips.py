"""Clip del batterista nel DAW (mixin di MultiTrackDAW).

Una clip batterista e' una clip MIDI con in piu' `clip['drums']` (impostazioni di
drummer.normalize_settings). Le sue note sono normali eventi della traccia con
l'ID della clip, riscritte quando cambia qualcosa che le determina: impostazioni,
posizione, clip batterista vicine, metro. Il confronto e' fatto fra prima e dopo
ogni modifica (`_edit`), cosi' sposta, ridimensiona, dividi, ecc. non devono
saperne nulla, e un progetto riaperto tiene le note salvate.

`clip['drums']` non si modifica mai sul posto: si assegna un dict nuovo (gli
snapshot di Annulla copiano le clip in modo superficiale).
"""

import math
import time
from array import array

import drummer
import project_store

MAX_DRUM_BEATS = 2048.0


class DrummerClipsMixin:

    _drum_before = None      # firme all'ingresso della modifica; None = non rigenerare
    _drum_live_gen = 0       # sale a ogni rigenerazione: il Play in corso ricarica gli eventi

    # ── rigenerazione ─────────────────────────────────────────────────

    def _drum_plan(self):
        """{id clip: argomenti della generazione} per tutte le clip batterista."""
        bpb = self.beats_per_measure
        plan = {}
        for ch in range(16):
            clips = sorted((c for c in self.clips[ch] if 'drums' in c),
                           key=lambda c: (c['start_beat'], c['id']))
            for i, c in enumerate(clips):
                prev = clips[i - 1] if i else None
                nxt = clips[i + 1] if i + 1 < len(clips) else None
                start = float(c['start_beat'])
                end = min(float(c['end_beat']), start + MAX_DRUM_BEATS)
                end_fill = True
                if nxt is not None and float(nxt['start_beat']) <= end + 1e-6:
                    # La clip dopo entra qui: se anticipa, il lancio lo fa lei.
                    end = float(nxt['start_beat'])
                    off_grid = end % bpb
                    end_fill = min(off_grid, bpb - off_grid) < 1e-6
                plan[int(c['id'])] = (ch, start, end, bpb, c['drums'],
                                      prev['drums'] if prev else None,
                                      nxt['drums']['loudness'] if nxt else None, end_fill)
        return plan

    def _sync_drums_locked(self):
        """Riscrive le note delle clip batterista cambiate durante la modifica."""
        before = self._drum_before
        if before is None or self.is_recording:
            return
        plan = self._drum_plan()
        changed = {cid: args for cid, args in plan.items() if before.get(cid) != args}
        for ch in sorted({args[0] for args in changed.values()}):
            mine = {cid: args for cid, args in changed.items() if args[0] == ch}
            events, ids = self.tracks[ch], self._ids(ch)
            keep = [i for i, cid in enumerate(ids) if cid not in mine]
            new_events = [events[i] for i in keep]
            new_ids = array('H', [ids[i] for i in keep])
            for cid, (_ch, start, end, bpb, settings, prev, next_loudness, end_fill) in mine.items():
                generated = drummer.generate(
                    settings, start, end, bpb, self.bpm, channel=ch, prev_settings=prev,
                    next_settings=None if next_loudness is None else {'loudness': next_loudness},
                    end_fill=end_fill)
                new_events += generated
                new_ids += array('H', [cid]) * len(generated)
            self._set_sorted(ch, new_events, new_ids)
            self._density_dirty = True
        if changed:
            # Le note in coda sono nuove: un Play in corso deve passare a queste.
            self._drum_live_gen += 1

    def _refuse_drum_edit(self, channel, indices):
        """True (con errore) se fra gli eventi `indices` ce n'e' di una clip batterista."""
        drum_ids = {int(c['id']) for c in self.clips.get(channel, ()) if 'drums' in c}
        if drum_ids:
            ids = self._ids(channel)
            if any(isinstance(i, int) and 0 <= i < len(ids) and ids[i] in drum_ids for i in indices):
                self._nope('DRUM_CLIP', 'Note del batterista: usa "Converti in MIDI" per modificarle')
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
                settings = drummer.normalize_settings(changes)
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
                if merged.get('drummer') != old['drummer'] and 'swing' not in changes:
                    merged.pop('swing', None)               # lo swing di base del nuovo batterista
                if reroll:
                    merged['seed'] = old['seed'] + 1
                settings = drummer.normalize_settings(merged)
                if settings != old:
                    self._push_undo(label='Modifica batterista')
                    clip['drums'] = settings
                    changed = True
            self._emit_state_change()
        if changed and self.is_playing:
            # Le note in coda sono state riscritte: chiude quelle ancora aperte
            # sul canale, che non avrebbero piu' il loro note-off.
            self.router.release_tracks([channel])
        return {'clip': dict(clip)}

    def add_drum_track(self, channel, name=None, bars=8, expected_revision=None):
        """Traccia "Batterista" sullo slot `channel`: se era libero lo attiva; aggiunge una clip batterista di
        `bars` battute dopo quel che c'e' gia'. Un solo Annulla. Ritorna {channel, clip, new_track} o None."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            new_track = not self.track_active[channel]
            bpb = self.beats_per_measure
            last = max((float(c['end_beat']) for c in self.clips[channel]), default=0.0)
            if self.tracks[channel]:
                last = max(last, self.tracks[channel][-1][0])
            start = float(math.ceil(last / bpb - 1e-9) * bpb)
            end = start + bars * bpb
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
                    'created_at': time.time(), 'drums': drummer.normalize_settings()}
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
