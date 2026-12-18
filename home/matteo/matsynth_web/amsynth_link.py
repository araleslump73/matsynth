"""Amsynth (amsynth senza interfaccia, synth sottrattivo): strumento "amsynth" nel registro dei dispositivi MIDI.

amsynth non ha canale di controllo: le note e i CC arrivano dal router sulla porta MIDI ALSA "Amsynth:MIDI IN"
(il client ALSA prende il nome del client JACK, `-n Amsynth`).
Qui c'e' solo la descrizione dello strumento, come per Mug-73 (mug73_link.py).
"""

import threading

import amsynth_params

AMSYNTH_ALIAS = 'amsynth'
# Alle parti si concede solo il volume (CC7): gli altri comandi (amsynth_params.py) sono dello strumento, uno solo,
# e li regola il pannello (POST /api/amsynth), cosi' non li spostano i CC delle singole parti.
AMSYNTH_DEVICE = {'label': 'Amsynth', 'input': None,
                  'output': {'descriptor': {'client': 'Amsynth', 'port': 'MIDI IN'}},
                  'controls': ['7']}


def ensure_device(router):
    """Registra lo strumento "amsynth" se manca. -> True se creato.

    Se c'e' gia' tiene nome e porte, ma riallinea i controlli: una versione precedente concedeva alle parti anche
    CC71-75, che spostavano i comandi del pannello alle sue spalle."""
    old = next((d for d in router.devices_list() if d.get('alias') == AMSYNTH_ALIAS), None)
    if old is None:
        router.set_device(AMSYNTH_ALIAS, AMSYNTH_DEVICE)
        return True
    if old.get('controls') != AMSYNTH_DEVICE['controls']:
        router.set_device(AMSYNTH_ALIAS, {'controls': list(AMSYNTH_DEVICE['controls'])})
    return False


class AmsynthState:
    """Comandi in vigore (amsynthd non li conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None):
        self._params = amsynth_params
        self._lock = threading.Lock()
        self._values = amsynth_params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if self._params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new
