#!/usr/bin/env python3
"""Pagina di servizio durante l'avvio di MatSynth (porta 5000, finche' app.py non e' pronto).

Il percorso:
  1. startfluid.sh azzera BOOT_LOG, lancia questo file come server e scrive una riga per fase
     ("<epoch>\t<fase>\t<dettaglio>") mentre fa partire JACK, FluidSynth, effetti e collegamenti.
  2. Ogni indirizzo risponde con la pagina di servizio (503): chi apre MatSynth vede le fasi, una barra
     stimata sui tempi dell'avvio precedente (TIMES_FILE) e la pagina si ricarica da sola.
  3. app.py aggiunge le sue fasi (step) e, un attimo prima di aprire la porta, chiama handover(): salva i tempi,
     ferma questo server e prende la porta. /__boot di app.py risponde {"booting": false} -> le pagine ricaricano.

Solo libreria standard (parte in ~0,5 s e occupa ~10 MB sul Pi Zero 2 W), priorita' normale e non realtime:
il servizio gira in SCHED_FIFO e questo server non deve rubare tempo a JACK.
Le funzioni step/handover sono no-op se BOOT_LOG non c'e' (app.py lanciato a mano, test sul PC).
"""
import json
import os
import signal
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BOOT_LOG = '/tmp/matsynth_boot.log'
PID_FILE = '/tmp/matsynth_boot_page.pid'
STATE_FILE = os.path.join(HERE, 'last_state.json')
TIMES_FILE = os.path.join(HERE, 'boot_times.json')    # offset di ogni fase nell'ultimo avvio riuscito
PORT = 5000


# ── lato app.py ──────────────────────────────────────────────────────────────

def step(key, detail=''):
    """Scrive una fase nel registro dell'avvio (solo se l'avvio l'ha creato)."""
    if not os.path.exists(BOOT_LOG):
        return
    try:
        with open(BOOT_LOG, 'a', encoding='utf-8') as f:
            f.write(f'{time.time():.3f}\t{key}\t{str(detail).replace(chr(9), " ").replace(chr(10), " ")}\n')
    except OSError:
        pass


def read_steps():
    steps = []
    try:
        with open(BOOT_LOG, encoding='utf-8') as f:
            for line in f:
                parts = line.rstrip('\n').split('\t')
                if len(parts) >= 2:
                    try:
                        steps.append({'t': float(parts[0]), 'key': parts[1], 'detail': parts[2] if len(parts) > 2 else ''})
                    except ValueError:
                        pass
    except OSError:
        pass
    return steps


def _save_times(steps):
    if not steps or steps[0]['key'] != 'start':
        return
    t0 = steps[0]['t']
    offsets = {}
    for s in steps:
        offsets.setdefault(s['key'], round(s['t'] - t0, 2))     # la prima volta che compare la fase
    try:
        tmp = TIMES_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'total': offsets.get('ready', round(time.time() - t0, 2)), 'steps': offsets}, f)
        os.replace(tmp, TIMES_FILE)
    except OSError:
        pass


def _port_busy(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex(('127.0.0.1', port)) == 0


def handover(port=PORT, timeout=3.0):
    """Chiamata da app.py subito prima di aprire la porta: ferma la pagina di servizio e attende la porta libera."""
    if not os.path.exists(BOOT_LOG):
        return
    step('ready')
    _save_times(read_steps())
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    end = time.time() + timeout
    while time.time() < end and _port_busy(port):
        time.sleep(0.05)
    if _port_busy(port):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        time.sleep(0.2)


# ── server ───────────────────────────────────────────────────────────────────

def _lang():
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            return 'en' if json.load(f).get('ui_lang') == 'en' else 'it'
    except (OSError, ValueError, AttributeError):
        return 'it'


def _times():
    try:
        with open(TIMES_FILE, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def status():
    return {'booting': True, 'now': time.time(), 'steps': read_steps(), 'prev': _times(), 'lang': _lang()}


def _handler_class():
    """http.server si importa solo qui: app.py usa step/handover e non deve caricarlo (RAM del Pi)."""
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        server_version = 'MatSynthBoot'

        def _send(self, code, body, ctype):
            data = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Retry-After', '2')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)

        def do_GET(self):
            path = self.path.split('?', 1)[0]
            if path == '/__boot':
                self._send(200, json.dumps(status()), 'application/json')
            elif path.startswith(('/socket.io', '/api/')) or path in ('/favicon.ico', '/lang.js'):
                self._send(503, '{"booting": true}', 'application/json')
            else:
                self._send(503, PAGE.replace('__LANG__', _lang()), 'text/html; charset=utf-8')

        do_HEAD = do_GET

        def do_POST(self):
            self._send(503, '{"booting": true}', 'application/json')

        def log_message(self, *args):
            pass

    return Handler


def _bind(port, tries=40):
    from http.server import ThreadingHTTPServer
    handler = _handler_class()
    for _ in range(tries):                          # un app.py precedente puo' metterci un attimo a liberarla
        try:
            server = ThreadingHTTPServer(('0.0.0.0', port), handler)
            server.daemon_threads = True
            return server
        except OSError:
            time.sleep(0.25)
    return None


def main():
    try:
        os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))   # il servizio e' SCHED_FIFO: qui no
    except (AttributeError, OSError):
        pass
    try:
        os.nice(10)
    except OSError:
        pass
    server = _bind(PORT)
    if server is None:
        sys.exit(0)
    with open(PID_FILE, 'w') as f:
        f.write(str(os.getpid()))

    def stop(*_):
        try:
            os.unlink(PID_FILE)
        except OSError:
            pass
        os._exit(0)                                  # chiude subito il socket: app.py prende la porta
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    server.serve_forever(poll_interval=0.5)


PAGE = r'''<!DOCTYPE html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0d0d14">
<title>MatSynth</title>
<style>
:root { --bg:#0d0d14; --surf:#14141e; --line:#2a2a3c; --tx:#e6e6ee; --dim:#9a9cb0; --ac:#00d4ff; --ac2:#8b6cff;
        --ok:#00e676; --warn:#ffc107; --bad:#ff5252; }
* { box-sizing:border-box; }
html,body { margin:0; height:100%; background:var(--bg); color:var(--tx);
  font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; -webkit-tap-highlight-color:transparent; }
body { display:flex; align-items:center; justify-content:center; overflow:hidden; padding:24px 16px; }
.bgglow { position:fixed; inset:-30%; pointer-events:none;
  background:radial-gradient(40% 35% at 30% 30%, rgba(0,212,255,.13), transparent 70%),
             radial-gradient(35% 30% at 72% 70%, rgba(139,108,255,.14), transparent 70%);
  animation:drift 14s ease-in-out infinite alternate; }
@keyframes drift { to { transform:translate(4%,-3%) rotate(6deg); } }
.waves { position:fixed; left:0; right:0; bottom:0; height:38vh; pointer-events:none; opacity:.55; }
.waves path { fill:none; stroke-width:2; }
.w1 { stroke:var(--ac); filter:drop-shadow(0 0 6px var(--ac)); animation:slide 6s linear infinite; }
.w2 { stroke:var(--ac2); filter:drop-shadow(0 0 6px var(--ac2)); animation:slide 9s linear infinite; opacity:.7; }
.w3 { stroke:#fff; opacity:.12; animation:slide 13s linear infinite; }
@keyframes slide { from { transform:translateX(0); } to { transform:translateX(-50%); } }
.card { position:relative; width:min(440px,100%); display:flex; flex-direction:column; align-items:center; gap:18px; }
.brand { font-weight:800; letter-spacing:.32em; font-size:13px; color:var(--dim); text-transform:uppercase; }
.brand b { color:var(--ac); text-shadow:0 0 12px rgba(0,212,255,.7); font-weight:800; }
.ring { position:relative; width:190px; height:190px; }
.ring svg { width:100%; height:100%; transform:rotate(-90deg); overflow:visible; }
.ring .trk { stroke:var(--line); }
.ring .bar { stroke:url(#g); stroke-linecap:round; transition:stroke-dashoffset .9s cubic-bezier(.3,.7,.2,1);
  filter:drop-shadow(0 0 8px rgba(0,212,255,.75)); }
.ring .spin { stroke:rgba(255,255,255,.35); stroke-dasharray:6 60; animation:spin 2.4s linear infinite;
  transform-origin:50% 50%; }
@keyframes spin { to { transform:rotate(360deg); } }
.ring .mid { position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; }
.pct { font-size:44px; font-weight:800; font-variant-numeric:tabular-nums; letter-spacing:-.02em;
  text-shadow:0 0 18px rgba(0,212,255,.45); }
.pct small { font-size:20px; color:var(--dim); font-weight:600; }
.el { font-size:13px; color:var(--dim); font-variant-numeric:tabular-nums; }
.now { min-height:44px; text-align:center; }
.now .t { font-size:19px; font-weight:700; }
.now .d { font-size:13px; color:var(--dim); margin-top:2px; word-break:break-word; }
ol { list-style:none; margin:0; padding:12px 14px; width:100%; background:rgba(20,20,30,.72);
  border:1px solid var(--line); border-radius:14px; backdrop-filter:blur(6px); }
li { display:flex; align-items:center; gap:10px; padding:6px 0; color:var(--dim); font-size:14px;
  transition:color .4s; }
li .ic { width:18px; height:18px; flex:none; border-radius:50%; border:2px solid var(--line); position:relative;
  transition:all .4s; }
li .s { margin-left:auto; font-size:12px; font-variant-numeric:tabular-nums; opacity:.75; }
li.on { color:var(--tx); font-weight:600; }
li.on .ic { border-color:var(--ac); box-shadow:0 0 10px var(--ac); }
li.on .ic::after { content:""; position:absolute; inset:3px; border-radius:50%; background:var(--ac);
  animation:pulse 1s ease-in-out infinite alternate; }
@keyframes pulse { from { opacity:.25; transform:scale(.6); } to { opacity:1; transform:scale(1); } }
li.done { color:#c6c8d6; }
li.done .ic { border-color:var(--ok); background:var(--ok); box-shadow:0 0 8px rgba(0,230,118,.55); }
li.done .ic::after { content:""; position:absolute; left:4px; top:1px; width:5px; height:9px;
  border:solid var(--bg); border-width:0 2px 2px 0; transform:rotate(45deg); }
li.warn .ic { border-color:var(--warn); background:var(--warn); box-shadow:0 0 8px rgba(255,193,7,.6); }
.note { font-size:13px; color:var(--dim); text-align:center; }
.alert { display:none; width:100%; padding:10px 12px; border-radius:10px; font-size:13px;
  border:1px solid rgba(255,193,7,.4); background:rgba(255,193,7,.08); color:#ffe08a; }
.alert.show { display:block; }
body.ready .bar { stroke:var(--ok); filter:drop-shadow(0 0 12px var(--ok)); }
body.ready .pct { color:var(--ok); text-shadow:0 0 22px rgba(0,230,118,.7); }
body.ready .card { animation:pop .5s ease-out; }
@keyframes pop { 50% { transform:scale(1.04); } }
@media (max-height:620px) { .ring { width:140px; height:140px; } .pct { font-size:34px; } ol { padding:8px 12px; }
  li { padding:3px 0; } }
@media (prefers-reduced-motion:reduce) { *, *::before, *::after { animation:none !important; } }
</style>
</head>
<body>
<div class="bgglow"></div>
<svg class="waves" viewBox="0 0 1200 200" preserveAspectRatio="none" aria-hidden="true">
  <path class="w3" d="M0 120 Q75 60 150 120 T300 120 T450 120 T600 120 T750 120 T900 120 T1050 120 T1200 120 T1350 120 T1500 120 T1650 120 T1800 120 T1950 120 T2100 120 T2250 120 T2400 120"/>
  <path class="w2" d="M0 130 Q100 80 200 130 T400 130 T600 130 T800 130 T1000 130 T1200 130 T1400 130 T1600 130 T1800 130 T2000 130 T2200 130 T2400 130"/>
  <path class="w1" d="M0 140 Q50 95 100 140 T200 140 T300 140 T400 140 T500 140 T600 140 T700 140 T800 140 T900 140 T1000 140 T1100 140 T1200 140 T1300 140 T1400 140 T1500 140 T1600 140 T1700 140 T1800 140 T1900 140 T2000 140 T2100 140 T2200 140 T2300 140 T2400 140"/>
</svg>
<main class="card">
  <div class="brand"><b>Mat</b>Synth</div>
  <div class="ring">
    <svg viewBox="0 0 120 120" aria-hidden="true">
      <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#00d4ff"/><stop offset="1" stop-color="#8b6cff"/></linearGradient></defs>
      <circle class="trk" cx="60" cy="60" r="52" fill="none" stroke-width="7"/>
      <circle class="bar" id="bar" cx="60" cy="60" r="52" fill="none" stroke-width="7"
              stroke-dasharray="326.7" stroke-dashoffset="326.7"/>
      <circle class="spin" cx="60" cy="60" r="60" fill="none" stroke-width="1.5"/>
    </svg>
    <div class="mid"><div class="pct" id="pct">0<small>%</small></div><div class="el" id="el">0 s</div></div>
  </div>
  <div class="now" role="status" aria-live="polite"><div class="t" id="nt"></div><div class="d" id="nd"></div></div>
  <div class="alert" id="alert"></div>
  <ol id="list"></ol>
  <div class="note" id="note"></div>
</main>
<script>
(function () {
  var LANG = document.documentElement.lang === 'en' ? 'en' : 'it';
  var TX = {
    it: { title: 'Avvio in corso', start: 'Preparazione', jack: 'Scheda audio', fluid: 'Suoni (FluidSynth)',
          fx: 'Effetti', routes: 'Collegamenti audio', app: 'Interfaccia', midi: 'Tastiere e MIDI',
          restore: 'Ripristino della sessione', ready: 'Pronto',
          nojack: 'Scheda audio non partita: suona solo FluidSynth, gli altri strumenti non ci sono.',
          lost: 'Collegamento al Pi perso, riprovo…', note: 'La pagina si aggiorna da sola quando tutto è pronto.',
          slow: 'Ci sta mettendo più del solito…', readyNow: 'Pronto! Apro MatSynth…', first: 'primo avvio: stima approssimata' },
    en: { title: 'Starting up', start: 'Preparing', jack: 'Audio interface', fluid: 'Sounds (FluidSynth)',
          fx: 'Effects', routes: 'Audio connections', app: 'Interface', midi: 'Keyboards and MIDI',
          restore: 'Restoring the session', ready: 'Ready',
          nojack: 'Audio interface did not start: only FluidSynth plays, the other instruments are missing.',
          lost: 'Lost connection to the Pi, retrying…', note: 'This page reloads by itself when everything is ready.',
          slow: 'Taking longer than usual…', readyNow: 'Ready! Opening MatSynth…', first: 'first start: rough estimate' }
  }[LANG];
  var ORDER = ['start', 'jack', 'fluid', 'fx', 'routes', 'app', 'midi', 'restore', 'ready'];
  var $ = function (id) { return document.getElementById(id); };
  var list = $('list'), rows = {};
  ORDER.forEach(function (k) {
    if (k === 'ready') return;
    var li = document.createElement('li');
    li.innerHTML = '<span class="ic"></span><span class="n"></span><span class="s"></span>';
    li.querySelector('.n').textContent = TX[k];
    list.appendChild(li); rows[k] = li;
  });
  $('note').textContent = TX.note;
  document.title = 'MatSynth · ' + TX.title;

  var last = null, skew = 0, shown = 0, done = false, fails = 0;

  function progress(st, now) {
    var steps = st.steps; if (!steps.length) return 0;
    var t0 = steps[0].t, el = now - t0, cur = steps[steps.length - 1].key;
    var prev = st.prev && st.prev.steps, total = st.prev && st.prev.total;
    if (prev && total > 0 && prev[cur] != null) {
      var i = ORDER.indexOf(cur), next = null;
      for (var j = i + 1; j < ORDER.length && next == null; j++) if (prev[ORDER[j]] != null) next = prev[ORDER[j]];
      if (next == null) next = total;
      var a = prev[cur], span = Math.max(next - a, 0.5), inStep = now - lastStart(steps, cur);
      var f = (a + span * (1 - Math.exp(-inStep / span * 1.6))) / total;   // cresce sempre, rallenta verso la fine fase
      return Math.min(f, 0.985);
    }
    var idx = Math.max(ORDER.indexOf(cur), 0);                            // primo avvio: per fasi
    return Math.min((idx + 1 - Math.exp(-el / 20)) / (ORDER.length - 1), 0.985);
  }
  function lastStart(steps, key) { for (var i = steps.length - 1; i >= 0; i--) if (steps[i].key === key) return steps[i].t; return steps[0].t; }

  function render() {
    if (!last || done) return;
    var now = Date.now() / 1000 + skew, steps = last.steps;
    var f = progress(last, now);
    shown = Math.max(shown, f);
    var pct = Math.round(shown * 100);
    $('pct').innerHTML = pct + '<small>%</small>';
    $('bar').style.strokeDashoffset = (326.7 * (1 - shown)).toFixed(1);
    if (steps.length) $('el').textContent = Math.round(now - steps[0].t) + ' s';
    var seen = {}, detail = {}, warn = null, cur = null;
    steps.forEach(function (s) {
      if (s.key === 'warn') { warn = s.detail; return; }
      seen[s.key] = s.t; detail[s.key] = s.detail; cur = s.key;
    });
    var ci = ORDER.indexOf(cur);
    ORDER.forEach(function (k, i) {
      var li = rows[k]; if (!li) return;
      var cls = i < ci ? 'done' : i === ci ? 'on' : '';
      if (k === 'jack' && warn === 'nojack' && i < ci) cls = 'warn';
      li.className = cls;
      var s = '';
      if (seen[k] != null && i < ci) {
        var nxt = null; for (var j = i + 1; j < ORDER.length && nxt == null; j++) if (seen[ORDER[j]] != null) nxt = seen[ORDER[j]];
        if (nxt != null) s = (nxt - seen[k]).toFixed(1) + ' s';
      }
      li.querySelector('.s').textContent = s;
    });
    $('nt').textContent = cur ? (TX[cur] || cur) + '…' : TX.title;
    $('nd').textContent = (cur && detail[cur]) || (!last.prev ? TX.first : '');
    var alert = $('alert'), msg = '';
    if (fails >= 3) msg = TX.lost;
    else if (warn === 'nojack') msg = TX.nojack;
    else if (last.prev && last.prev.total && steps.length && now - steps[0].t > last.prev.total * 1.6 + 10) msg = TX.slow;
    alert.textContent = msg; alert.className = 'alert' + (msg ? ' show' : '');
  }

  function finish() {
    if (done) return; done = true;
    document.body.classList.add('ready');
    $('pct').innerHTML = '100<small>%</small>';
    $('bar').style.strokeDashoffset = '0';
    $('nt').textContent = TX.readyNow; $('nd').textContent = '';
    list.querySelectorAll('li').forEach(function (li) { li.className = 'done'; });
    setTimeout(function () { location.reload(); }, 700);
  }

  function poll() {
    if (done) return;
    fetch('/__boot', { cache: 'no-store' }).then(function (r) {
      if (!r.ok) throw new Error(r.status);                 // 404: app.py vecchio senza /__boot ma gia' su
      return r.json();
    }).then(function (st) {
      fails = 0;
      if (!st.booting) return finish();
      skew = st.now - Date.now() / 1000; last = st; render();
    }).catch(function () {
      fails++;
      fetch(location.href, { method: 'HEAD', cache: 'no-store' }).then(function (r) { if (r.ok) finish(); }).catch(function () {});
      render();
    }).then(function () { setTimeout(poll, 1000); });
  }
  poll();
  setInterval(render, 250);
})();
</script>
</body>
</html>
'''


if __name__ == '__main__':
    main()
