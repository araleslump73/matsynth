"""Mellotron (mellotrond, riproduttore di nastri): strumento "mellotron" nel registro dei dispositivi MIDI.

mellotrond non ha canale di controllo: le note e i CC arrivano dal router sulla porta MIDI ALSA "Mellotron".
Qui c'e' solo la descrizione dello strumento, come per Mug-73 (mug73_link.py).
"""

import threading

import mellotron_params

MELLOTRON_ALIAS = 'mellotron'
# Alle parti si concede solo volume e pan (CC7, CC10): gli altri comandi (mellotron_params.py) sono dello strumento, uno solo,
# e li regola il pannello (POST /api/mellotron), cosi' non li spostano i CC delle singole parti.
MELLOTRON_DEVICE = {'label': 'Mellotron', 'input': None,
                    'output': {'descriptor': {'client': 'Mellotron', 'port': 'Mellotron'}},
                    'controls': ['7', '10']}


def ensure_device(router):
    """Registra lo strumento "mellotron" se manca. -> True se creato.

    Se c'e' gia' tiene nome e porte, ma riallinea i controlli concessi alle parti."""
    old = next((d for d in router.devices_list() if d.get('alias') == MELLOTRON_ALIAS), None)
    if old is None:
        router.set_device(MELLOTRON_ALIAS, MELLOTRON_DEVICE)
        return True
    if old.get('controls') != MELLOTRON_DEVICE['controls']:
        router.set_device(MELLOTRON_ALIAS, {'controls': list(MELLOTRON_DEVICE['controls'])})
    return False


class MellotronState:
    """Comandi in vigore (mellotrond non li conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None):
        self._params = mellotron_params
        self._lock = threading.Lock()
        self._values = mellotron_params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if self._params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new
