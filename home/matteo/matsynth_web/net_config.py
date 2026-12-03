"""Rete del dispositivo (Impostazioni > Connessione): stato e ricerca con nmcli, modifiche con l'aiutante root.

Niente Flask qui dentro. Le letture usano nmcli direttamente; cio' che scrive, e la scansione, passano da
/usr/local/sbin/matsynth-net (home/matteo/matsynth-net.sh), chiamato con `sudo -n` e con le password su stdin.
Le password non si salvano, non si stampano e non tornano mai al client.
"""

import os
import shutil
import subprocess

HELPER = '/usr/local/sbin/matsynth-net'
HOTSPOT_PROFILE = 'Profilo_Palco'
HOTSPOT_SSID = 'MatSynth'
HOTSPOT_ADDRESS = '10.42.0.1'        # indirizzo che NetworkManager da' a un hotspot (ipv4.method shared)


class NetError(Exception):
    """`code` per la busta JSON (api_common.ERROR_HTTP); il messaggio e' mostrabile all'utente."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _run(argv, stdin=None, timeout=30):
    env = dict(os.environ, LC_ALL='C.UTF-8')
    try:
        return subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=timeout, env=env)
    except FileNotFoundError:
        raise NetError('NET_UNAVAILABLE', 'Gestione della rete non disponibile su questo dispositivo')
    except subprocess.TimeoutExpired:
        raise NetError('NET_FAILED', 'Il comando di rete non ha risposto in tempo')


def available():
    return shutil.which('nmcli') is not None


def helper_installed():
    return os.path.isfile(HELPER)


def split_terse(line):
    """Campi di una riga `nmcli -t`: separati da ':', con ':' e '\\' preceduti da '\\' dentro i valori."""
    fields, cur, escaped = [], [], False
    for ch in line:
        if escaped:
            cur.append(ch)
            escaped = False
        elif ch == '\\':
            escaped = True
        elif ch == ':':
            fields.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    fields.append(''.join(cur))
    return fields


def _lines(argv, timeout=30):
    res = _run(argv, timeout=timeout)
    if res.returncode != 0:
        raise NetError('NET_FAILED', 'NetworkManager non risponde')
    return [line for line in res.stdout.splitlines() if line]


def _value(profile, prop):
    res = _run(['nmcli', '-g', prop, 'connection', 'show', 'id', profile])
    if res.returncode != 0:
        return None
    return split_terse(res.stdout.strip())[0]


def status():
    """Modalita' attuale, hotspot e reti salvate. `available`/`helper` dicono se si puo' agire."""
    out = {'available': available(), 'helper': helper_installed(),
           'active': {'mode': None, 'name': ''},
           'hotspot': {'exists': False, 'ssid': HOTSPOT_SSID, 'address': HOTSPOT_ADDRESS},
           'saved': []}
    if not out['available']:
        return out
    for line in _lines(['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show']):
        name, kind = (split_terse(line) + [''])[:2]
        if 'wireless' in kind and name != HOTSPOT_PROFILE:
            out['saved'].append(name)
    for line in _lines(['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show', '--active']):
        name, kind = (split_terse(line) + [''])[:2]
        if 'wireless' in kind:
            out['active'] = {'mode': 'hotspot' if name == HOTSPOT_PROFILE else 'wifi', 'name': name}
            break
    ssid = _value(HOTSPOT_PROFILE, '802-11-wireless.ssid')
    if ssid is not None:
        address = (_value(HOTSPOT_PROFILE, 'ipv4.addresses') or '').split('/')[0].strip()
        out['hotspot'] = {'exists': True, 'ssid': ssid or HOTSPOT_SSID, 'address': address or HOTSPOT_ADDRESS}
    return out


def scan(own_ssid=HOTSPOT_SSID):
    """Reti visibili, la piu' forte prima. In modalita' hotspot l'elenco puo' essere vuoto o vecchio."""
    found = {}
    try:
        if helper_installed():      # solo root puo' avviare una scansione: senza, si vede quasi solo la rete in uso
            lines = [line for line in _helper(['scan'], timeout=45).splitlines() if line]
        else:
            lines = _lines(['nmcli', '-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list',
                            '--rescan', 'auto'], timeout=45)
    except NetError as e:
        if e.code != 'NET_FAILED':
            raise
        raise NetError('NET_FAILED', 'Ricerca non riuscita (in modalità hotspot può non essere disponibile): '
                                     'scrivi il nome della rete a mano')
    for line in lines:
        in_use, ssid, signal, security = (split_terse(line) + ['', '', ''])[:4]
        if not ssid or ssid == own_ssid:
            continue
        net = {'ssid': ssid, 'signal': int(signal) if signal.isdigit() else 0,
               'secured': security not in ('', '--'), 'in_use': in_use.strip() == '*'}
        old = found.get(ssid)
        if old is None or net['signal'] > old['signal']:
            net['in_use'] = net['in_use'] or bool(old and old['in_use'])
            found[ssid] = net
        elif net['in_use']:
            old['in_use'] = True
    return sorted(found.values(), key=lambda n: (-n['signal'], n['ssid']))


def password_error(password):
    if not isinstance(password, str) or not 8 <= len(password) <= 63:
        return 'La password deve avere da 8 a 63 caratteri'
    if any(not ' ' <= ch <= '~' for ch in password):
        return 'La password può contenere solo lettere senza accenti, numeri e simboli comuni'
    return None


def ssid_error(ssid):
    if not isinstance(ssid, str) or not ssid or len(ssid.encode('utf-8')) > 32:
        return 'Il nome della rete deve avere da 1 a 32 caratteri'
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in ssid) or ssid == HOTSPOT_PROFILE:
        return 'Nome della rete non valido'
    return None


def _helper(args, stdin=None, timeout=30):
    """Chiama l'aiutante root; ritorna il suo stdout."""
    if not helper_installed():
        raise NetError('NET_UNAVAILABLE', 'Manca lo script di rete: esegui install_network.sh sul dispositivo')
    root = getattr(os, 'geteuid', lambda: 1)() == 0
    res = _run(([HELPER] if root else ['sudo', '-n', HELPER]) + list(args), stdin=stdin, timeout=timeout)
    if res.returncode == 0:
        return res.stdout
    # stderr non si rimanda al client: nmcli potrebbe ripetere i valori ricevuti, password compresa.
    if res.returncode == 3:
        raise NetError('NET_NO_HOTSPOT', 'Hotspot non configurato: imposta prima la sua password')
    if 'a password is required' in (res.stderr or ''):
        raise NetError('NET_UNAVAILABLE', 'Permesso mancante: esegui install_network.sh sul dispositivo')
    raise NetError('NET_FAILED', 'Operazione di rete non riuscita')


def save_wifi(ssid, password='', hidden=False):
    """Salva la rete senza collegarsi (la prova avviene al riavvio). Password vuota = rete aperta."""
    bad = ssid_error(ssid) or (password_error(password) if password else None)
    if bad:
        raise NetError('BAD_REQUEST', bad)
    _helper(['wifi-save'], stdin=f"{ssid}\n{password}\n{'yes' if hidden else 'no'}\n")


def set_hotspot_password(password):
    bad = password_error(password)
    if bad:
        raise NetError('BAD_REQUEST', bad)
    _helper(['hotspot-password'], stdin=password + '\n')


def set_boot(mode, profile=''):
    """Modalita' del solo prossimo avvio: 'hotspot' oppure 'wifi' (eventualmente con la rete da provare)."""
    if mode not in ('hotspot', 'wifi'):
        raise NetError('BAD_REQUEST', "mode: 'hotspot' o 'wifi'")
    args = ['set-boot', mode]
    if mode == 'wifi' and profile:
        bad = ssid_error(profile)
        if bad:
            raise NetError('BAD_REQUEST', bad)
        args.append(profile)
    _helper(args)


def reboot():
    _helper(['reboot'])
