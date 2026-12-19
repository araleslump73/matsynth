"""DX7 (dx7d, motore FM di Dexed): strumento "dx7" nel registro dei dispositivi MIDI.

dx7d non ha canale di controllo: note, CC e le voci (SysEx) arrivano dal router sulla porta MIDI ALSA "DX7".
Qui ci sono la descrizione dello strumento, come per la Solina (solina_link.py), e lo stato dei comandi.
"""

import threading

import dx7_params

DX7_ALIAS = 'dx7'
# Alle parti si concede volume e pan (CC7, CC10): voce e manopole (dx7_params.py) sono dello strumento, uno solo,
# e le regola il pannello (POST /api/dx7).
DX7_DEVICE = {'label': 'DX7', 'input': None,
              'output': {'descriptor': {'client': 'DX7', 'port': 'DX7'}},
              'controls': ['7', '10']}


def ensure_device(router):
    """Registra lo strumento "dx7" se manca. -> True se creato. Se c'e' gia' riallinea solo i controlli."""
    old = next((d for d in router.devices_list() if d.get('alias') == DX7_ALIAS), None)
    if old is None:
        router.set_device(DX7_ALIAS, DX7_DEVICE)
        return True
    if old.get('controls') != DX7_DEVICE['controls']:
        router.set_device(DX7_ALIAS, {'controls': list(DX7_DEVICE['controls'])})
    return False


class DX7State:
    """Voce e manopole in vigore (dx7d non le conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None):
        self._lock = threading.Lock()
        self._values = dx7_params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if dx7_params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new
