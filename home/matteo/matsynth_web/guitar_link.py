"""Chitarra classica di MatSynth (guitard): strumento "cguitar" nel registro dei dispositivi MIDI.

guitard non ha canale di controllo: le note e i CC arrivano dal router sulla porta MIDI ALSA "Classica". Qui c'e' solo
la descrizione dello strumento e il suo stato, come per la Solina
(solina_link.py). La ruota di modulazione (CC1, palm mute dal vivo) e il pitch bend arrivano dalla tastiera come gli
altri messaggi della parte.
"""

import threading

import guitar_params

GUITAR_BIN = '/home/matteo/guitar/guitard'
# chiave -> nome del client JACK/ALSA (e della porta) di guitard
CLIENTS = {'cguitar': 'Classica'}
MODEL_ARG = {'cguitar': 'classical'}


def device(key):
    """Descrizione dello strumento per il router. Alle parti si concede volume e pan (CC7, CC10): gli altri comandi
    (guitar_params.py) sono dello strumento e li regola il pannello (POST /api/<chiave>)."""
    name = CLIENTS[key]
    return {'label': guitar_params.MODELS[key].LABEL, 'input': None,
            'output': {'descriptor': {'client': name, 'port': name}}, 'controls': ['7', '10']}


def ensure_device(router, key):
    """Registra lo strumento se manca. -> True se creato. Se c'e' gia' tiene nome e porte, ma riallinea i controlli."""
    dev = device(key)
    old = next((d for d in router.devices_list() if d.get('alias') == key), None)
    if old is None:
        router.set_device(key, dev)
        return True
    if old.get('controls') != dev['controls']:
        router.set_device(key, {'controls': list(dev['controls'])})
    return False


class GuitarState:
    """Comandi in vigore di una chitarra (guitard non li conserva)."""

    def __init__(self, key, saved=None):
        self._params = guitar_params.MODELS[key]
        self._lock = threading.Lock()
        self._values = self._params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if self._params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new
