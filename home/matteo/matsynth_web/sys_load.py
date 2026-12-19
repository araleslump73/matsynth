"""MatSynth - sys_load.py
Carico del Pi per l'indicatore nella barra alta (sys_load.js): CPU (totale e core piu' carico), memoria, temperatura.
Legge solo file virtuali del kernel (/proc/stat, /proc/meminfo, /sys/class/thermal): niente processi lanciati, niente
psutil, qualche decina di microsecondi a lettura. La CPU e' la differenza fra due letture: la prima non ha un valore.

Le impostazioni (acceso/spento, ogni quanti secondi) stanno in last_state.json alla chiave `sys_monitor`.
Spento, il server non legge e non manda niente.
"""
import os

EVERY_CHOICES = (1, 2, 5, 10)
DEFAULTS = {'on': True, 'every': 2}


def normalize(value):
    """Impostazioni valide da qualsiasi cosa (anche None o un JSON rovinato)."""
    v = dict(DEFAULTS)
    if isinstance(value, dict):
        if isinstance(value.get('on'), bool):
            v['on'] = value['on']
        if value.get('every') in EVERY_CHOICES and not isinstance(value.get('every'), bool):
            v['every'] = int(value['every'])
    return v


def parse_stat(text):
    """/proc/stat -> {'cpu': (busy, total), 'cpu0': ..., ...} in jiffies."""
    out = {}
    for line in text.splitlines():
        if not line.startswith('cpu'):
            break                               # le righe cpu stanno in testa
        f = line.split()
        nums = [int(x) for x in f[1:9]]          # user nice system idle iowait irq softirq steal
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums)
        out[f[0]] = (total - idle, total)
    return out


def parse_meminfo(text):
    """/proc/meminfo -> (totale MB, usata MB) o None. Usata = totale - MemAvailable (la cache non conta)."""
    kb = {}
    for line in text.splitlines():
        k, _, rest = line.partition(':')
        if k in ('MemTotal', 'MemAvailable'):
            try:
                kb[k] = int(rest.split()[0])
            except (ValueError, IndexError):
                return None
    if 'MemTotal' not in kb or 'MemAvailable' not in kb or kb['MemTotal'] <= 0:
        return None
    return kb['MemTotal'] / 1024, (kb['MemTotal'] - kb['MemAvailable']) / 1024


def _pct(now, prev):
    db, dt = now[0] - prev[0], now[1] - prev[1]
    return round(max(0.0, min(100.0, 100.0 * db / dt)), 1) if dt > 0 else 0.0


class SysLoad:
    def __init__(self, proc='/proc', thermal='/sys/class/thermal/thermal_zone0/temp'):
        self.proc = proc
        self.thermal = thermal
        self._prev = None

    def _read(self, path):
        with open(path, encoding='ascii', errors='replace') as f:
            return f.read()

    def read(self):
        """-> {'cpu', 'cores', 'mem', 'mem_mb', 'mem_total_mb', 'temp'}; cpu/cores None alla prima lettura."""
        out = {'cpu': None, 'cores': None, 'mem': None, 'mem_mb': None, 'mem_total_mb': None, 'temp': None}
        try:
            now = parse_stat(self._read(os.path.join(self.proc, 'stat')))
        except (OSError, ValueError):
            now = None
        if now and self._prev:
            out['cpu'] = _pct(now['cpu'], self._prev['cpu']) if 'cpu' in now and 'cpu' in self._prev else None
            cores = sorted((k for k in now if k != 'cpu' and k in self._prev), key=lambda k: int(k[3:]))
            out['cores'] = [_pct(now[k], self._prev[k]) for k in cores]
        self._prev = now
        try:
            m = parse_meminfo(self._read(os.path.join(self.proc, 'meminfo')))
        except OSError:
            m = None
        if m:
            total, used = m
            out['mem'] = round(100.0 * used / total, 1)
            out['mem_mb'] = int(round(used))
            out['mem_total_mb'] = int(round(total))
        try:
            out['temp'] = round(int(self._read(self.thermal).strip()) / 1000.0, 1)
        except (OSError, ValueError):
            pass
        return out
