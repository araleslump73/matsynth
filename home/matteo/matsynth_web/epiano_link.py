"""Piano elettrico (epianod, mda ePiano): strumento "epiano" nel registro dei dispositivi MIDI.

epianod non ha canale di controllo: le note e i CC arrivano dal router sulla porta MIDI ALSA "EPiano".
Qui c'e' solo la descrizione dello strumento, come per Mug-73 (mug73_link.py).
"""

import threading

import epiano_params

EPIANO_ALIAS = 'epiano'
# Alle parti si concede volume e pan (CC7, CC10): gli altri comandi (epiano_params.py) sono dello strumento, uno solo,
# e li regola il pannello (POST /api/epiano), cosi' non li spostano i CC delle singole parti.
EPIANO_DEVICE = {'label': 'Piano elettrico', 'input': None,
                 'output': {'descriptor': {'client': 'EPiano', 'port': 'EPiano'}},
                 'controls': ['7', '10']}


def ensure_device(router):
    """Registra lo strumento "epiano" se manca. -> True se creato.

    Se c'e' gia' tiene nome e porte, ma riallinea i controlli: una versione precedente concedeva alle parti anche
    CC71-75, che spostavano i comandi del pannello alle sue spalle."""
    old = next((d for d in router.devices_list() if d.get('alias') == EPIANO_ALIAS), None)
    if old is None:
        router.set_device(EPIANO_ALIAS, EPIANO_DEVICE)
        return True
    if old.get('controls') != EPIANO_DEVICE['controls']:
        router.set_device(EPIANO_ALIAS, {'controls': list(EPIANO_DEVICE['controls'])})
    return False


class EpianoState:
    """Comandi in vigore (epianod non li conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None):
        self._params = epiano_params
        self._lock = threading.Lock()
        self._values = epiano_params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if self._params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new
