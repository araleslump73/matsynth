"""Solina (solinad, string machine): strumento "solina" nel registro dei dispositivi MIDI.

solinad non ha canale di controllo: le note e i CC arrivano dal router sulla porta MIDI ALSA "Solina".
Qui c'e' solo la descrizione dello strumento, come per Mug-73 (mug73_link.py).
"""

import threading

import solina_params

SOLINA_ALIAS = 'solina'
# Alle parti si concede volume e pan (CC7, CC10): gli altri comandi (solina_params.py) sono dello strumento, uno solo,
# e li regola il pannello (POST /api/solina), cosi' non li spostano i CC delle singole parti.
SOLINA_DEVICE = {'label': 'Solina', 'input': None,
                 'output': {'descriptor': {'client': 'Solina', 'port': 'Solina'}},
                 'controls': ['7', '10']}


def ensure_device(router):
    """Registra lo strumento "solina" se manca. -> True se creato.

    Se c'e' gia' tiene nome e porte, ma riallinea i controlli: una versione precedente concedeva alle parti anche
    CC71-75, che spostavano i comandi del pannello alle sue spalle."""
    old = next((d for d in router.devices_list() if d.get('alias') == SOLINA_ALIAS), None)
    if old is None:
        router.set_device(SOLINA_ALIAS, SOLINA_DEVICE)
        return True
    if old.get('controls') != SOLINA_DEVICE['controls']:
        router.set_device(SOLINA_ALIAS, {'controls': list(SOLINA_DEVICE['controls'])})
    return False


class SolinaState:
    """Comandi in vigore (solinad non li conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None):
        self._params = solina_params
        self._lock = threading.Lock()
        self._values = solina_params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if self._params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new
