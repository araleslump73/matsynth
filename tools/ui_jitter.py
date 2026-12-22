#!/usr/bin/env python3
"""Misura quanto arrivano regolari alla pagina i dati in tempo reale del Pi (meter e cursore).

Si collega come farebbe il browser (Socket.IO su WebSocket), si iscrive ai meter e ascolta i `daw_tick`
(solo mentre il trasporto e' in Play/Rec). Per ogni flusso stampa media, p95 e massimo dell'intervallo
tra due messaggi: un flusso regolare ha p95 vicino alla media. Se il Pi e' raggiungibile via ssh legge
anche la CPU di app.py durante la misura.

  python3 tools/ui_jitter.py [--url http://matsynth:5000] [--secs 20] [--ssh matteo@matsynth]
Serve: pip install "python-socketio[client]" websocket-client
"""
import argparse, os, statistics, subprocess, sys, threading, time

import socketio


KEY = ['-i', os.path.expanduser('~/.ssh/id_matsynth')] if os.path.exists(os.path.expanduser('~/.ssh/id_matsynth')) else []


def stats(name, ts):
    if len(ts) < 3:
        print(f"{name:10s} messaggi: {len(ts)} (troppo pochi)")
        return
    d = sorted((b - a) * 1000 for a, b in zip(ts, ts[1:]))
    p95 = d[min(len(d) - 1, int(len(d) * 0.95))]
    print(f"{name:10s} n={len(ts):4d}  media {statistics.fmean(d):6.0f} ms   p95 {p95:6.0f} ms   max {d[-1]:6.0f} ms")


def cpu_of_app(ssh, secs, out):
    cmd = f"pid=$(pgrep -f 'matsynth_web/app.py' | head -1); a=$(awk '{{print $14+$15}}' /proc/$pid/stat); sleep {secs}; " \
          f"b=$(awk '{{print $14+$15}}' /proc/$pid/stat); echo $(( (b-a) * 100 / {secs} / $(getconf CLK_TCK) ))"
    try:
        out.append(subprocess.run(['ssh', '-o', 'ConnectTimeout=5', *KEY, ssh, cmd], capture_output=True, text=True,
                                  timeout=secs + 15).stdout.strip())
    except Exception as e:
        out.append(f'? ({e})')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://matsynth:5000')
    ap.add_argument('--secs', type=int, default=20)
    ap.add_argument('--ssh', default='')
    ap.add_argument('--ids', default='master', help='meter da chiedere, separati da virgola')
    a = ap.parse_args()

    seen = {'meters': [], 'daw_tick': []}
    sio = socketio.Client(reconnection=False)
    sio.on('meters', lambda d: seen['meters'].append(time.monotonic()))
    sio.on('daw_tick', lambda d: seen['daw_tick'].append(time.monotonic()))
    sio.connect(a.url, transports=['websocket'])
    ids = [i for i in a.ids.split(',') if i]
    cpu = []
    if a.ssh:
        threading.Thread(target=cpu_of_app, args=(a.ssh, a.secs, cpu), daemon=True).start()
    end = time.monotonic() + a.secs
    while time.monotonic() < end:
        sio.emit('meters_sub', {'ids': ids})          # l'iscrizione scade dopo 3 s: la pagina la rinnova ogni 2
        time.sleep(1.0)
    sio.disconnect()
    print(f"--- {a.secs} s su {a.url} (meter attesi ogni ~200 ms, daw_tick ogni 250 ms in Play)")
    stats('meters', seen['meters'])
    stats('daw_tick', seen['daw_tick'])
    if a.ssh:
        time.sleep(1.5)
        print(f"CPU app.py sul Pi: {cpu[0] if cpu else '?'} % di un core")


if __name__ == '__main__':
    sys.exit(main())
