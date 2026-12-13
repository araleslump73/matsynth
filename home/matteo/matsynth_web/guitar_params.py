"""Comandi della chitarra classica di MatSynth (guitard, `cguitar`). Solo funzioni pure.

guitard (home/matteo/guitar/guitard.cpp) e' il modello "Classica" dello strumento Chitarra; gli altri modelli sono le
chitarre del SoundFont (guitar_models.py). Espone la stessa interfaccia di solina_params.py (CONTROLS, ORDER, PRESETS,
defaults, valid, normalize, check_changes, message, all_messages, preset, current_preset), cosi' scene, brani, MIDI
learn e pannello lo trattano come gli altri strumenti.

Stato = {nome: intero 0..127}. Il volume (CC7) e il palm mute dal vivo (CC1, ruota di modulazione) non sono qui: il
primo e' della parte, il secondo arriva dalla tastiera e si somma al palm mute del pannello (`palm`, CC81).
Comandi e preset di fabbrica sono gli stessi di guitard.cpp (tabelle GUITAR-*): se cambi uno, cambia l'altro
(lo controlla tests/test_guitar_params.py).
"""

# fasce dei comandi a scatti (guitard.cpp): valori che il pannello manda per ogni scelta
STRUM_STEPS = {'off': 0, 'down': 40, 'alternate': 80, 'up': 112}
TOUCH_STEPS = {'finger': 20, 'nail': 64, 'pick': 110}   # polpastrello / unghia / plettro
# tocco "Nessuno" = comando a parte `flat` (CC83), non una fascia del CC82: preset e scene salvati restano validi
BEND_STEPS = {2: 0, 5: 64, 12: 110}
SWITCH_ON = 127


# Comandi tolti (guitard non li ha piu'): scene, brani e preset salvati prima li portano ancora, si ignorano.
RETIRED = ('legato', 'harmonics')


class ModelParams:
    def __init__(self, key, label, controls, presets):
        self.KEY = key
        self.LABEL = label
        self.CONTROLS = controls                 # nome -> (CC, iniziale)
        self.ORDER = tuple(controls)
        self.PRESETS = [{'id': pid, 'name': name, 'values': dict(zip(self.ORDER, row))}
                        for pid, name, row in presets]
        assert all(len(row) == len(self.ORDER) for _p, _n, row in presets)

    def defaults(self):
        return {k: v[1] for k, v in self.CONTROLS.items()}

    def valid(self, name, value):
        return name in self.CONTROLS and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 127

    def normalize(self, saved):
        """Stato completo: i valori validi di `saved`, gli iniziali per il resto."""
        out = self.defaults()
        if isinstance(saved, dict):
            out.update({k: v for k, v in saved.items() if self.valid(k, v)})
        return out

    def check_changes(self, changes):
        """-> None se validi, altrimenti il motivo."""
        if not isinstance(changes, dict) or not changes:
            return 'changes: oggetto {comando: valore} atteso'
        for name, value in changes.items():
            if not self.valid(name, value):
                return f'comando o valore non valido: {name}'
        return None

    def message(self, name, value):
        """(CC, valore) da mandare a guitard."""
        return self.CONTROLS[name][0], value

    def all_messages(self, values):
        return [self.message(k, values[k]) for k in self.ORDER]

    def preset(self, pid):
        return next((p for p in self.PRESETS if p['id'] == pid), None)

    def current_preset(self, values):
        """id del preset che coincide coi valori, o None se sono stati modificati."""
        snap = {k: values.get(k) for k in self.ORDER}
        return next((p['id'] for p in self.PRESETS if p['values'] == snap), None)


# Valori iniziali = preset "Nylon".
CLASSICAL = ModelParams('cguitar', 'Classica', {
    'bright':      (70, 64),    # brillantezza del pizzico (e della corda)
    'pluck':       (71, 64),    # posizione del pizzico: vicino al ponte .. sulla buca
    'body':        (72, 64),    # risonanza della cassa
    'decay':       (73, 64),    # durata delle note
    'strum':       (74, 0),     # strum da accordo: spento / giu' / alternato / su (STRUM_STEPS)
    'strum_speed': (75, 64),    # velocita' della pennata (strum.spacing_ms: 127 -> 4 ms, 64 ~ 25 ms, 0 -> 160 ms)
    'real':        (76, 127),   # corde reali: interruttore, da 64 acceso (il pannello manda 0/127); spento = senza vincoli di corda
    'noise':       (77, 40),    # rumori di unghia, plettro e dita
    'bend_range':  (79, 0),     # escursione del pitch bend: 2 / 5 / 12 semitoni (BEND_STEPS)
    'palm':        (81, 0),     # palm mute (si somma alla ruota di modulazione)
    'touch':       (82, 64),    # tocco: polpastrello / unghia / plettro (TOUCH_STEPS)
    'flat':        (83, 0),     # tocco "Nessuno": da 64 suona la classica di prima, senza tocchi (stesso guitard)
    'vel_touch':   (84, 0),     # tocco a velocity: interruttore da 64; vel 1-32 polpastrello, 33-64 unghia, 65-96 plettro, 97-127 Nessuno
    'beat':        (85, 64),    # battimenti fra le due polarizzazioni della corda (chorus sui bassi): 0 nessuno, 64 normale, 127 il doppio
}, (
    # bright, pluck, body, decay, strum, strum_speed, real, noise, bend_range, palm, touch, flat, vel_touch, beat
    ('nylon',    'Nylon',       (64, 64, 64, 64, 0, 64, 127, 40, 0, 0, 64, 0, 0, 64)),
    ('dark',     'Nylon scuro', (35, 90, 90, 60, 0, 64, 127, 25, 0, 0, 20, 0, 0, 64)),
    ('flamenco', 'Flamenco',    (100, 30, 60, 50, 80, 83, 127, 60, 0, 0, 64, 0, 0, 64)),
    ('arpeggio', 'Arpeggio',    (70, 70, 70, 85, 0, 64, 127, 30, 0, 0, 64, 0, 0, 64)),
    ('pick',     'Plettro',     (75, 40, 50, 64, 0, 67, 127, 40, 0, 0, 110, 0, 0, 64)),
))

MODELS = {CLASSICAL.KEY: CLASSICAL}

KEYS = tuple(MODELS)   # ('cguitar',): chiave in last_state.json, alias MIDI, sorgente JACK
