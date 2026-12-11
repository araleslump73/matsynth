"""Operazioni di gruppo dello Studio: piu' clip (anche su tracce diverse, MIDI e audio) e piu' tracce.

Ogni operazione e' un gesto solo: un solo `_edit()`, un solo passo di annulla (`_undo_group`), un solo
daw_state_update. Se un passo fallisce a meta' si torna allo stato di prima (tutto o niente).
Prestazioni (Pi): ogni traccia toccata viene riscritta UNA volta, qualunque sia il numero di clip.

Numerazione delle tracce: 0..15 MIDI, AUDIO_BASE + id le tracce audio (come in Studio).
Gli elementi sono {track, id}. Mixin di MultiTrackDAW (usa i suoi helper "_locked").
"""
import time
from array import array

import project_store
from audio_tracks import AUDIO_BASE, MAX_SECONDS, _round, end_of, place

MAX_BATCH = 256          # clip per gesto
ROWS = AUDIO_BASE + 8    # righe di Studio (16 MIDI + 8 audio)
OPS = ('delete', 'duplicate', 'transpose', 'move', 'copy', 'cut')
LABELS = {'delete': 'Elimina clip', 'duplicate': 'Duplica clip', 'transpose': 'Trasponi clip',
          'move': 'Sposta clip', 'cut': 'Taglia', 'paste': 'Incolla', 'clear': 'Svuota tracce'}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


class StudioBatchMixin:
    _multi_clipboard = ()    # elementi degli appunti di gruppo (validi solo con meta kind 'clips')

    # ── risoluzione degli elementi ──

    def _batch_resolve(self, items):
        """[{track, id}] -> [(track, clip)] senza doppioni, nell'ordine dato; None (last_error) se qualcosa manca."""
        if not isinstance(items, list) or not items:
            return self._nope('BAD_REQUEST', 'Nessuna clip selezionata', {'field': 'items'})
        if len(items) > MAX_BATCH:
            return self._nope('BAD_REQUEST', f'Al massimo {MAX_BATCH} clip per volta', {'field': 'items'})
        by_track = {}
        out, seen = [], set()
        for k, it in enumerate(items):
            t = it.get('track') if isinstance(it, dict) else None
            cid = it.get('id') if isinstance(it, dict) else None
            if not _is_int(t) or not 0 <= t < ROWS or not _is_int(cid):
                return self._nope('BAD_REQUEST', f'items[{k}]: {{track, id}} atteso', {'field': f'items[{k}]'})
            if (t, cid) in seen:
                continue
            seen.add((t, cid))
            if t not in by_track:
                if t < AUDIO_BASE:
                    by_track[t] = {int(c['id']): c for c in self.clips[t]}
                else:
                    tr = self._audio_find(t - AUDIO_BASE)
                    if tr is None:
                        return self._audio_missing(t - AUDIO_BASE)
                    by_track[t] = {c['id']: c for c in tr['clips']}
            clip = by_track[t].get(cid)
            if clip is None:
                return self._nope('NOT_FOUND', 'Clip non trovato', {'kind': 'clip', 'channel': t, 'clip_id': cid})
            out.append((t, clip))
        return out

    def _batch_beats(self, t, clip):
        """(inizio, fine) della clip in battiti."""
        if t < AUDIO_BASE:
            return float(clip['start_beat']), float(clip['end_beat'])
        return self.tempo.s2b(clip['start_s']), self.tempo.s2b(end_of(clip))

    def _batch_dest_ok(self, src, dest):
        """La riga di arrivo esiste ed e' dello stesso tipo di quella di partenza."""
        if src < AUDIO_BASE:
            return 0 <= dest < AUDIO_BASE
        return AUDIO_BASE <= dest < ROWS and self._audio_find(dest - AUDIO_BASE) is not None

    def _batch_start(self, expected_revision):
        """Prologo sotto _edit: trasporto fermo e revisione."""
        return not (self._refuse_transport() or not self.check_revision(expected_revision))

    @staticmethod
    def _group(resolved):
        """[(track, clip)] -> {track: [clip]} (ordine di arrivo)."""
        out = {}
        for t, c in resolved:
            out.setdefault(t, []).append(c)
        return out

    def _audio_clips_now(self, tracks):
        """{track: lista clip attuale} per le righe audio date."""
        return {t: list(self._audio_find(t - AUDIO_BASE)['clips']) for t in tracks}

    def _audio_commit_rows(self, rows, label):
        """{riga audio: clip} -> _audio_commit (una volta sola per tutte le tracce)."""
        if not rows:
            return True
        return self._audio_commit({t - AUDIO_BASE: clips for t, clips in rows.items()}, label)

    # ── punto d'ingresso ──

    def clips_batch(self, op, items, expected_revision=None, semitones=None, delta_beats=None, delta_tracks=0):
        """Un comando su piu' clip. Ritorna il dict del risultato o None (last_error)."""
        self.last_error = None
        if op not in OPS:
            return self._nope('BAD_REQUEST', f'op: una di {", ".join(OPS)}', {'field': 'op'})
        if op == 'copy':
            return self._batch_copy(items)
        with self._edit(), self._undo_group(LABELS[op]):
            if not self._batch_start(expected_revision):
                return None
            resolved = self._batch_resolve(items)
            if resolved is None:
                return None
            if op == 'delete':
                res = self._batch_delete(resolved)
            elif op == 'transpose':
                res = self._batch_transpose(resolved, semitones)
            elif op == 'move':
                res = self._batch_move(resolved, delta_beats, delta_tracks)
            elif op == 'duplicate':
                res = self._batch_duplicate(resolved)
            else:                                            # cut
                self._batch_to_clipboard(resolved)
                res = self._batch_delete(resolved)
                if res is not None:
                    res['clipboard'] = self.clipboard_info()
            if res is None:
                self._undo_group_rollback()
            return res

    # ── elimina / trasponi ──

    def _batch_delete(self, resolved):
        groups = self._group(resolved)
        audio_rows = {}
        for t, clips in groups.items():
            gone = {int(c['id']) for c in clips} if t < AUDIO_BASE else {c['id'] for c in clips}
            if t >= AUDIO_BASE:
                audio_rows[t] = [c for c in self._audio_find(t - AUDIO_BASE)['clips'] if c['id'] not in gone]
                continue
            self._push_undo()
            events, ids = self.tracks[t], self._ids(t)
            keep = [i for i, c in enumerate(ids) if c not in gone]
            if len(keep) != len(events):
                self._set_track(t, [events[i] for i in keep], array('H', [ids[i] for i in keep]))
            self.clips[t] = [c for c in self.clips[t] if int(c['id']) not in gone]
            self._density_dirty = True
        if not self._audio_commit_rows(audio_rows, LABELS['delete']):
            return None
        self._emit_state_change()
        return {'deleted': len(resolved)}

    def _batch_transpose(self, resolved, semitones):
        if not _is_int(semitones) or not -24 <= semitones <= 24:
            return self._nope('BAD_REQUEST', 'semitones: intero -24..24 atteso', {'field': 'semitones'})
        skipped, modified = 0, 0
        for t, clips in self._group(resolved).items():
            if t >= AUDIO_BASE:
                skipped += len(clips)
                continue
            mine = {int(c['id']) for c in clips if 'drums' not in c}
            skipped += len(clips) - len(mine)
            if not mine or not semitones:
                continue
            events, ids = self.tracks[t], self._ids(t)
            updated = None
            for i, c in enumerate(ids):
                if c not in mine:
                    continue
                beat, d = events[i]
                if (d[0] & 0xF0) in (0x80, 0x90) and len(d) > 2:
                    n = max(0, min(127, d[1] + semitones))
                    if n != d[1]:
                        if updated is None:
                            updated = list(events)
                        updated[i] = (beat, [d[0], n, d[2]])
                        modified += 1
            if updated is not None:
                self._push_undo()
                self._set_track(t, updated, ids)
                self._density_dirty = True
        if modified:
            self._emit_state_change()
        return {'modified': modified, 'skipped': skipped}

    # ── sposta ──

    def _batch_move(self, resolved, delta_beats, delta_tracks):
        if delta_tracks is None:
            delta_tracks = 0
        if not _is_int(delta_tracks) or abs(delta_tracks) >= ROWS:
            return self._nope('BAD_REQUEST', 'delta_tracks: intero atteso', {'field': 'delta_tracks'})
        delta = self._num_ok(delta_beats, 'delta_beats', -project_store.MAX_BEAT, project_store.MAX_BEAT)
        if delta is None:
            return None
        if delta == 0.0 and delta_tracks == 0:
            return {'moved': 0, 'new_items': []}
        # 1) controlli su tutto, prima di toccare qualcosa
        for t, clip in resolved:
            if not self._batch_dest_ok(t, t + delta_tracks):
                return self._nope('BAD_TARGET', 'Le clip MIDI vanno su tracce MIDI e quelle audio su tracce audio',
                                  {'field': 'delta_tracks', 'track': t})
            start, end = self._batch_beats(t, clip)
            if start + delta < -1e-9:
                return self._nope('BAD_REQUEST', 'Spostamento prima dell\'inizio del brano', {'field': 'delta_beats'})
            if t < AUDIO_BASE:
                cid = int(clip['id'])
                last = max((b for (b, _d), c in zip(self.tracks[t], self._ids(t)) if c == cid), default=end)
                if max(last, end) + delta > project_store.MAX_BEAT:
                    return self._nope('BAD_REQUEST', f'Spostamento oltre il beat {project_store.MAX_BEAT}',
                                      {'field': 'delta_beats'})
            elif self.tempo.b2s(end + delta) > MAX_SECONDS:
                return self._nope('BAD_REQUEST', 'Oltre la fine della timeline', {'field': 'delta_beats'})
        groups = self._group(resolved)
        # 2) MIDI: si tolgono gli eventi da ogni traccia di partenza (una passata), poi si inseriscono all'arrivo
        incoming = {}                                        # dest -> (payload assoluto, ids)
        moved = 0
        for t, clips in groups.items():
            if t >= AUDIO_BASE:
                continue
            self._push_undo()
            mine = {int(c['id']) for c in clips}
            dest = t + delta_tracks
            events, ids = self.tracks[t], self._ids(t)
            keep_ev, keep_ids = [], array('H')
            pay, pay_ids = incoming.setdefault(dest, ([], []))
            for e, c in zip(events, ids):
                if c in mine:
                    pay.append((max(0.0, e[0] + delta), e[1]))
                    pay_ids.append(c)
                else:
                    keep_ev.append(e)
                    keep_ids.append(c)
            moved += len(pay_ids)
            self._set_track(t, keep_ev, keep_ids)
            out = []
            for c in self.clips[t]:
                if int(c['id']) in mine:
                    m = dict(c, start_beat=float(c['start_beat']) + delta, end_beat=float(c['end_beat']) + delta)
                    if dest == t:
                        out.append(m)
                    else:
                        self.clips[dest].append(m)
                else:
                    out.append(c)
            self.clips[t] = out
        for dest, (pay, pay_ids) in incoming.items():
            if pay:
                self._insert_locked(dest, pay, 0.0, pay_ids)
        # 3) audio: tolte dalle tracce di partenza, poi messe (place) su quelle di arrivo
        audio_src = [t for t in groups if t >= AUDIO_BASE]
        if audio_src:
            dests = {t + delta_tracks for t in audio_src}
            rows = self._audio_clips_now(set(audio_src) | dests)
            arriving = {}
            for t in audio_src:
                gone = {c['id'] for c in groups[t]}
                rows[t] = [c for c in rows[t] if c['id'] not in gone]
                for c in groups[t]:
                    start = self.tempo.b2s(self.tempo.s2b(c['start_s']) + delta)
                    arriving.setdefault(t + delta_tracks, []).append(_round(dict(c, start_s=max(0.0, start))))
            for dest, clips in arriving.items():
                rows[dest] = place(rows[dest], clips, self._alloc_clip_id)
                moved += len(clips)
            if not self._audio_commit_rows(rows, LABELS['move']):
                return None
        self._density_dirty = True
        self._emit_state_change()
        return {'moved': moved,
                'new_items': [{'track': t + delta_tracks, 'id': c['id']} for t, c in resolved]}

    # ── duplica ──

    def _batch_duplicate(self, resolved):
        spans = [self._batch_beats(t, c) for t, c in resolved]
        origin = min(s for s, _e in spans)
        shift = max(e for _s, e in spans) - origin
        return self._batch_place(
            [(t, self._batch_item(t, c, s - origin)) for (t, c), (s, _e) in zip(resolved, spans)],
            {t: t for t, _c in resolved}, origin + shift, ' (copia)')

    # ── appunti di gruppo ──

    def _batch_item(self, t, clip, rel):
        """Un elemento degli appunti: la clip copiata, con il suo scarto in battiti dall'inizio del gruppo."""
        if t < AUDIO_BASE:
            _idx, payload, meta = self._copy_locked(t, clip=clip)
            return {'src_track': t, 'kind': 'midi', 'rel': rel, 'payload': payload, 'meta': meta}
        start, end = self._batch_beats(t, clip)
        return {'src_track': t, 'kind': 'audio', 'rel': rel, 'clip': dict(clip), 'length_beats': end - start}

    def _batch_to_clipboard(self, resolved):
        spans = [self._batch_beats(t, c) for t, c in resolved]
        origin = min(s for s, _e in spans)
        self._multi_clipboard = tuple(self._batch_item(t, c, s - origin) for (t, c), (s, _e) in zip(resolved, spans))
        tracks = sorted({t for t, _c in resolved})
        self._clipboard = []
        self._clipboard_channel = tracks[0]
        self._clipboard_meta = {'kind': 'clips', 'length_beats': max(e for _s, e in spans) - origin,
                                'source_track': tracks[0], 'source_clip_id': None, 'name': None,
                                'sustain_release': False, 'audio': False,
                                'count': len(resolved), 'tracks': tracks}

    def _batch_copy(self, items):
        """Copia di gruppo: non modifica il progetto (consentita anche in Play/Record, come Copia)."""
        with self._edit_lock:
            resolved = self._batch_resolve(items)
            if resolved is None:
                return None
            self._batch_to_clipboard(resolved)
        self._emit_state_change()                 # altri client: stato appunti
        return {'copied': len(resolved), 'clipboard': self.clipboard_info()}

    def paste_clips(self, track_map, beat, expected_revision=None):
        """Incolla gli appunti di gruppo: ogni clip va sulla riga track_map[riga di origine] a beat + scarto."""
        self.last_error = None
        meta = self._clipboard_meta
        if not meta or meta.get('kind') != 'clips' or not self._multi_clipboard:
            return self._nope('EMPTY_CLIPBOARD', 'Negli appunti non c\'e\' un gruppo di clip')
        target = self._num_ok(beat, 'beat', 0.0, project_store.MAX_BEAT)
        if target is None:
            return None
        if not isinstance(track_map, dict):
            return self._nope('BAD_REQUEST', 'track_map: {riga di origine: riga di arrivo} atteso', {'field': 'track_map'})
        mapping = {}
        for k, v in track_map.items():
            try:
                src = int(k)
            except (TypeError, ValueError):
                src = None
            if src is None or not _is_int(v):
                return self._nope('BAD_REQUEST', 'track_map: righe intere attese', {'field': 'track_map'})
            mapping[src] = v
        with self._edit(), self._undo_group(LABELS['paste']):
            if not self._batch_start(expected_revision):
                return None
            res = self._batch_place([(it['src_track'], it) for it in self._multi_clipboard], mapping, target, ' (copia)')
            if res is None:
                self._undo_group_rollback()
            return res

    def _batch_place(self, entries, mapping, target, suffix):
        """Mette gli elementi (src, item) a `target` + scarto sulle righe mapping[src]. Tutto o niente."""
        # 1) controlli
        plan = []
        for src, it in entries:
            dest = mapping.get(src)
            if dest is None or not self._batch_dest_ok(src, dest):
                return self._nope('BAD_TARGET', 'Le clip MIDI vanno su tracce MIDI e quelle audio su tracce audio',
                                  {'field': 'track_map', 'track': src})
            at = target + it['rel']
            if it['kind'] == 'midi':
                m = it['meta']
                frame, span = self._clip_span(it['payload'], m['length_beats'], m['sustain_release'])
                if at + span > project_store.MAX_BEAT:
                    return self._nope('BAD_REQUEST', f'Oltre il beat {project_store.MAX_BEAT}', {'field': 'beat'})
                plan.append((dest, it, at, frame))
            else:
                if self.tempo.b2s(at + it['length_beats']) > MAX_SECONDS:
                    return self._nope('BAD_REQUEST', 'Oltre la fine della timeline', {'field': 'beat'})
                plan.append((dest, it, at, None))
        n_events = sum(len(it['payload']) for _d, it, _a, _f in plan if it['kind'] == 'midi')
        if n_events and self._max_events_error(n_events, 422):
            return None
        # 2) ID nuovi PRIMA dell'annulla, poi un solo passaggio per traccia
        now = time.time()
        new_items, midi_in, audio_in = [], {}, {}
        for dest, it, at, frame in plan:
            new_id = self._alloc_clip_id()
            new_items.append({'track': dest, 'id': new_id})
            if it['kind'] == 'midi':
                m = it['meta']
                clip = {'id': new_id, 'start_beat': at, 'end_beat': at + frame,
                        'name': self._clip_name(m['name'], suffix), 'created_at': now}
                if m.get('drums'):
                    clip['drums'] = m['drums']
                pay, ids, clips = midi_in.setdefault(dest, ([], [], []))
                pay.extend((at + rel, d) for rel, d in it['payload'])
                ids.extend([new_id] * len(it['payload']))
                clips.append(clip)
            else:
                c = it['clip']
                audio_in.setdefault(dest, []).append(_round(dict(
                    c, id=new_id, start_s=self.tempo.b2s(at), name=self._clip_name(c['name'], suffix))))
        for dest, (pay, ids, clips) in midi_in.items():
            self._push_undo()
            self.clips[dest].extend(clips)
            if pay:
                self._insert_locked(dest, pay, 0.0, ids)
        if audio_in:
            rows = self._audio_clips_now(audio_in.keys())
            for dest, clips in audio_in.items():
                rows[dest] = place(rows[dest], clips, self._alloc_clip_id)
            if not self._audio_commit_rows(rows, LABELS['paste']):
                return None
        self._density_dirty = True
        self._emit_state_change()
        return {'pasted': len(new_items), 'new_items': new_items}

    # ── piu' tracce ──

    def clear_tracks(self, tracks, expected_revision=None):
        """Svuota piu' tracce (MIDI e audio) in un solo passo di annulla."""
        self.last_error = None
        if not isinstance(tracks, list) or not tracks or len(tracks) > ROWS:
            return self._nope('BAD_REQUEST', 'tracks: lista di righe attesa', {'field': 'tracks'})
        if any(not _is_int(t) or not 0 <= t < ROWS for t in tracks):
            return self._nope('BAD_REQUEST', 'tracks: righe 0..23 attese', {'field': 'tracks'})
        with self._edit(), self._undo_group(LABELS['clear']):
            if self._refuse_clear_in_record() or not self.check_revision(expected_revision):
                return None
            audio = sorted({t for t in tracks if t >= AUDIO_BASE})
            if audio and self._audio_busy():
                return None
            for t in audio:
                if self._audio_find(t - AUDIO_BASE) is None:
                    return self._audio_missing(t - AUDIO_BASE)
            cleared = 0
            for t in sorted({t for t in tracks if t < AUDIO_BASE}):
                if self.tracks[t] or self.clips[t]:
                    self._push_undo()
                    self._set_track(t, [], array('H'))
                    self.clips[t] = []
                    cleared += 1
            rows = {t: [] for t in audio if self._audio_find(t - AUDIO_BASE)['clips']}
            if not self._audio_commit_rows(rows, LABELS['clear']):
                self._undo_group_rollback()
                return None
            cleared += len(rows)
            if cleared:
                self._density_dirty = True
                self._emit_state_change()
        return {'cleared': cleared}
