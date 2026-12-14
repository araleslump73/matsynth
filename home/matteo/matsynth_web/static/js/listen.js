/* MatSynth - listen.js
 * "Ascolta sul PC": riproduce in questo browser l'audio che esce dalle casse del Pi (GET /api/listen/stream, vedi
 * listen_stream.py e mateq/matlisten.c). Sul Pi il client JACK gira solo finche' questa connessione e' aperta:
 * Stop, chiudere la pagina o perdere la rete lo spengono.
 *
 * Due formati:
 * - pcm  : fetch in streaming, "MLPC" + frequenza poi PCM 16 bit stereo; blocchi da 20 ms messi in coda con
 *          AudioBufferSourceNode a istanti precisi. Il "margine" e' il ritardo voluto contro i vuoti del WiFi.
 *          Funziona anche su http:// (niente AudioWorklet ne' WebCodecs, che vogliono https).
 * - opus : Ogg Opus in un <audio>: lo decodifica il browser. Ritardo piu' alto; se resta troppo indietro si salta
 *          in avanti nel buffer.
 * In entrambi i casi l'audio passa da un GainNode (volume locale) e da due analizzatori (indicatore L/R). */
(function () {
    'use strict';
    var I = window.MatSynth && window.MatSynth.i18n;
    function t(k, p) { return I ? I.t(k, p) : k; }

    var CHUNK_S = 0.02;          // durata di un blocco PCM (piu' corto = meno ritardo minimo)
    var MAX_AHEAD_S = 0.8;       // oltre margine + questo si scarta (orologi del Pi e del PC diversi, raffiche)
    var STORE = 'ms.listen';
    var NODATA_MS = 4000;        // il Pi manda audio anche quando e' silenzio: cosi' a lungo senza dati = flusso fermo

    var $ = function (id) { return document.getElementById(id); };
    var btn, pop, go, sub, note;
    var prefs = { format: 'pcm', kbps: 96, buf: 150, vol: 80 };
    var s = null;                // sessione d'ascolto in corso
    var ctx = null, gain = null, anL = null, anR = null, meterRaf = 0;
    var peaks = [0, 0], peakHold = [0, 0];
    var lastRestart = 0;         // ultimo riavvio automatico (al massimo uno ogni 20 s)

    function load() {
        try { Object.assign(prefs, JSON.parse(localStorage.getItem(STORE) || '{}')); } catch (e) { /* default */ }
        if (prefs.format !== 'opus') prefs.format = 'pcm';
    }
    function save() { try { localStorage.setItem(STORE, JSON.stringify(prefs)); } catch (e) { /* niente */ } }

    // ── Grafo audio: sorgente -> gain -> casse, gain -> L/R -> analizzatori ──
    function ensureCtx() {
        if (ctx) return ctx;
        var AC = window.AudioContext || window.webkitAudioContext;
        ctx = new AC({ latencyHint: 'interactive' });
        gain = ctx.createGain();
        gain.gain.value = volGain();
        var split = ctx.createChannelSplitter(2);
        anL = ctx.createAnalyser(); anR = ctx.createAnalyser();
        anL.fftSize = anR.fftSize = 1024;
        gain.connect(ctx.destination);
        gain.connect(split);
        split.connect(anL, 0); split.connect(anR, 1);
        return ctx;
    }
    function volGain() { var v = prefs.vol / 100; return v * v; }

    // ── PCM ──
    function startPcm(sess) {
        var url = '/api/listen/stream?format=pcm';
        sess.abort = new AbortController();
        fetch(url, { signal: sess.abort.signal, cache: 'no-store' }).then(function (res) {
            if (!res.ok) return res.json().then(function (b) { throw new Error((b && b.error && b.error.message) || res.status); });
            var reader = res.body.getReader();
            var pend = new Uint8Array(0), rate = 0, chunkBytes = 0;
            sess.next = 0;
            function pump() {
                return reader.read().then(function (r) {
                    if (r.done) { if (s === sess) fail(t('listen.interrotto')); return; }
                    if (s !== sess) return;
                    if (Date.now() - (sess.watched || 0) >= 1000) {
                        sess.watched = Date.now();
                        // scadenza una tantum, spostata avanti finche' i dati arrivano
                        clearTimeout(sess.dead);
                        sess.dead = setTimeout(function () { if (s === sess) recover(sess, 'nodata', false); }, NODATA_MS);
                        watch(sess);
                        if (s !== sess) return;
                    }
                    pend = concat(pend, r.value);
                    if (!rate) {
                        if (pend.length < 8) return pump();
                        if (String.fromCharCode(pend[0], pend[1], pend[2], pend[3]) !== 'MLPC') throw new Error('stream?');
                        rate = pend[4] | (pend[5] << 8) | (pend[6] << 16) | (pend[7] << 24);
                        chunkBytes = Math.round(rate * CHUNK_S) * 4;
                        pend = pend.slice(8);
                        sess.rate = rate;
                        live(sess);
                    }
                    while (pend.length >= chunkBytes) {
                        schedule(sess, pend.subarray(0, chunkBytes), rate);
                        pend = pend.slice(chunkBytes);
                    }
                    return pump();
                });
            }
            return pump();
        }).catch(function (e) {
            if (s === sess && e.name !== 'AbortError') fail(t('listen.errore', { msg: e.message || e }));
        });
    }

    function concat(a, b) {
        if (!a.length) return b;
        var c = new Uint8Array(a.length + b.length);
        c.set(a, 0); c.set(b, a.length);
        return c;
    }

    function schedule(sess, bytes, rate) {
        var frames = bytes.length >> 2;
        var pcm = new Int16Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + frames * 4));
        var buf = ctx.createBuffer(2, frames, rate);
        var l = buf.getChannelData(0), r = buf.getChannelData(1);
        for (var i = 0, j = 0; i < frames; i++, j += 2) { l[i] = pcm[j] / 32768; r[i] = pcm[j + 1] / 32768; }
        var now = ctx.currentTime, margin = prefs.buf / 1000;
        if (sess.next < now + 0.01) {                         // vuoto (o primo blocco): si riparte col margine
            if (sess.next) sess.holes++;
            sess.next = now + margin;
        } else if (sess.next > now + margin + MAX_AHEAD_S) {
            return;                                          // troppo avanti: si scarta per tornare al margine
        }
        var src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(gain);
        src.start(sess.next);
        sess.next += frames / rate;
    }

    // ── Opus (Ogg in un <audio>) ──
    function startOpus(sess) {
        var a = new Audio();
        if (!a.canPlayType('audio/ogg; codecs=opus')) { fail(t('listen.no_opus')); return; }
        sess.audio = a;
        a.preload = 'auto';
        sess.node = ctx.createMediaElementSource(a);
        sess.node.connect(gain);
        a.addEventListener('playing', function () { if (s === sess) live(sess); });
        a.addEventListener('error', function () { if (s === sess) fail(t('listen.errore', { msg: t('listen.no_opus') })); });
        a.addEventListener('ended', function () { if (s === sess) fail(t('listen.interrotto')); });
        a.src = '/api/listen/stream?format=opus&kbps=' + prefs.kbps + '&t=' + Date.now();
        a.play().catch(function (e) { if (s === sess) fail(t('listen.errore', { msg: e.message || e })); });
    }

    // Il browser tende ad accumulare: se si resta troppo indietro si salta verso la fine del buffer.
    function catchUp(a) {
        var b = a.buffered;
        if (!b.length) return;
        var end = b.end(b.length - 1), keep = Math.max(0.3, prefs.buf / 1000 * 2);
        if (end - a.currentTime > keep + 1.2) { try { a.currentTime = end - keep; } catch (e) { /* non ricercabile */ } }
    }

    // Una volta al secondo, dal ciclo dell'indicatore (niente timer in piu'): orologio e recupero del ritardo.
    function housekeeping(sess, now) {
        if (now - (sess.hk || 0) < 1000) return;
        sess.hk = now;
        if (sess.audio) { catchUp(sess.audio); watch(sess); }
        if (sess.started) tick(sess);
    }

    // ── Guardiano ──
    // L'uscita audio del browser puo' fermarsi da sola (sessione remota, cambio di dispositivo): l'orologio del
    // contesto si blocca, i blocchi vengono scartati e si resta muti. Qui si riattiva, poi si rifa' il contesto.
    // Lo scandiscono i dati in arrivo (una volta al secondo), anche a finestra nascosta; per Opus l'indicatore.
    function watch(sess) {
        if (s !== sess || !sess.started) return;
        var clock = ctx.currentTime;
        var frozen = ctx.state !== 'running' || clock === sess.clock;
        sess.clock = clock;
        if (!frozen) {
            if (sess.stuck) { sess.stuck = 0; pop.classList.remove('is-error'); tick(sess); }
            return;
        }
        sess.stuck = (sess.stuck || 0) + 1;
        sess.next = 0;
        if (sess.stuck === 1) report('stuck');
        var p = ctx.resume();
        if (p && p.catch) p.catch(function () { /* serve un tocco */ });
        if (sess.stuck >= 3) recover(sess, 'rebuild', true);
    }

    function recover(sess, why, newContext) {
        if (Date.now() - lastRestart < 20000) {          // gia' provato da poco: lo si dice, non si gira a vuoto
            sub.textContent = t('listen.uscita_ferma');
            pop.classList.add('is-error');
            return;
        }
        lastRestart = Date.now();
        report(why);
        stop(true);
        if (newContext && ctx) {
            ctx.close();
            ctx = null;
        }
        start();
    }

    // Lascia traccia nel log del Pi (la riga della richiesta), per capire dopo cosa e' successo.
    function report(why) {
        fetch('/api/listen?why=' + why + '&ctx=' + ctx.state, { cache: 'no-store' }).catch(function () { /* niente */ });
    }

    // ── Sessione ──
    function start() {
        stop(true);
        ensureCtx();
        if (ctx.state === 'suspended') ctx.resume();
        s = { format: prefs.format, holes: 0, started: 0, next: 0 };
        setState('connecting');
        if (s.format === 'opus') startOpus(s); else startPcm(s);
        meterLoop();
    }

    function stop(quiet) {
        var sess = s;
        s = null;
        if (!sess) return;
        clearTimeout(sess.dead);
        if (sess.abort) sess.abort.abort();
        if (sess.audio) { sess.audio.pause(); sess.audio.removeAttribute('src'); sess.audio.load(); }
        if (sess.node) sess.node.disconnect();
        if (quiet) return;
        setState('off');
        // Mostra che sul Pi il client si e' davvero spento (lo chiude la connessione che cade).
        setTimeout(function () {
            if (s) return;
            fetch('/api/listen', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (b) {
                if (!s && b && b.listen && !b.listen.active) sub.textContent = t('listen.spento_ok');
            }).catch(function () { /* niente */ });
        }, 1500);
    }

    function fail(msg) {
        stop(true);
        setState('off');
        sub.textContent = msg;
        pop.classList.add('is-error');
    }

    function live(sess) {
        if (sess.started) return;
        sess.started = Date.now();
        setState('on');
        tick(sess);
    }

    function tick(sess) {
        var sec = Math.floor((Date.now() - sess.started) / 1000);
        var time = Math.floor(sec / 60) + ':' + ('0' + (sec % 60)).slice(-2);
        var fmt = sess.format === 'opus' ? 'Opus ' + prefs.kbps + ' kbit/s' : 'PCM ' + Math.round((sess.rate || 48000) / 100) / 10 + ' kHz';
        sub.textContent = t('listen.attivo', { fmt: fmt, time: time }) + (sess.holes ? ' · ' + t('listen.buchi', { n: sess.holes }) : '');
    }

    function setState(st) {
        var on = st !== 'off';
        pop.classList.toggle('is-on', st === 'on');
        pop.classList.toggle('is-connecting', st === 'connecting');
        pop.classList.remove('is-error');
        btn.classList.toggle('is-on', st === 'on');
        btn.classList.toggle('is-connecting', st === 'connecting');
        btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        go.setAttribute('aria-pressed', on ? 'true' : 'false');
        go.querySelector('i').className = 'fas ' + (on ? 'fa-stop' : 'fa-play');
        go.querySelector('span').textContent = on ? t('listen.ferma') : t('listen.avvia');
        if (st === 'connecting') sub.textContent = t('listen.collego');
        if (st === 'off') sub.textContent = t('listen.spento');
    }

    // ── Indicatore L/R (solo mentre si ascolta, e solo a popover aperto per l'animazione delle barre) ──
    var tmp = null;
    function level(an) {
        if (!tmp || tmp.length !== an.fftSize) tmp = new Float32Array(an.fftSize);
        an.getFloatTimeDomainData(tmp);
        var m = 0;
        for (var i = 0; i < tmp.length; i++) { var v = Math.abs(tmp[i]); if (v > m) m = v; }
        return m;
    }
    function meterLoop() {
        if (meterRaf) return;
        var fills = [$('ls-fill-l'), $('ls-fill-r')], pk = [$('ls-peak-l'), $('ls-peak-r')];
        function frame() {
            meterRaf = 0;
            if (!s) { fills.forEach(function (f) { f.style.clipPath = 'inset(0 100% 0 0)'; }); pk.forEach(function (p) { p.style.opacity = 0; }); btn.style.removeProperty('--ls-lvl'); return; }
            housekeeping(s, Date.now());
            var lv = [level(anL), level(anR)], loud = 0;
            for (var c = 0; c < 2; c++) {
                var db = lv[c] > 0 ? 20 * Math.log10(lv[c]) : -60;
                var x = Math.max(0, Math.min(1, (db + 54) / 54));
                peaks[c] = Math.max(x, peaks[c] * 0.9);
                if (x >= peakHold[c]) peakHold[c] = x; else peakHold[c] = Math.max(0, peakHold[c] - 0.006);
                loud = Math.max(loud, peaks[c]);
                if (!pop.hidden) {
                    fills[c].style.clipPath = 'inset(0 ' + ((1 - peaks[c]) * 100).toFixed(1) + '% 0 0)';
                    pk[c].style.left = (peakHold[c] * 100).toFixed(1) + '%';
                    pk[c].style.opacity = peakHold[c] > 0.02 ? 1 : 0;
                    pk[c].classList.toggle('is-hot', peakHold[c] > 0.97);
                }
            }
            btn.style.setProperty('--ls-lvl', loud.toFixed(3));
            meterRaf = requestAnimationFrame(frame);
        }
        meterRaf = requestAnimationFrame(frame);
    }

    // ── Popover ──
    function place() {
        var r = btn.getBoundingClientRect(), w = pop.offsetWidth;
        pop.style.top = Math.round(r.bottom + 8) + 'px';
        pop.style.left = Math.round(Math.max(10, Math.min(window.innerWidth - w - 10, r.right - w))) + 'px';
    }
    function openPop(open) {
        pop.hidden = !open;
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) { place(); go.focus({ preventScroll: true }); }
    }

    function renderPrefs() {
        Array.prototype.forEach.call(pop.querySelectorAll('.ls-fmt'), function (b) {
            b.setAttribute('aria-checked', b.getAttribute('data-format') === prefs.format ? 'true' : 'false');
        });
        $('ls-kbps-field').hidden = prefs.format !== 'opus';
        $('ls-kbps').value = String(prefs.kbps);
        $('ls-buf').value = String(prefs.buf);
        $('ls-vol').value = String(prefs.vol);
        $('ls-vol-val').textContent = prefs.vol + '%';
    }

    function restartIfLive() {
        if (!s) return;
        start();
    }

    function init() {
        btn = $('ms-listen-btn'); pop = $('ms-listenpop');
        if (!btn || !pop) return;
        go = $('ls-go'); sub = $('ls-sub'); note = $('ls-note');
        load();
        renderPrefs();
        btn.addEventListener('click', function () { openPop(pop.hidden); });
        go.addEventListener('click', function () { if (s) stop(); else start(); });
        // un tocco qualsiasi riattiva un'uscita che il browser ha sospeso
        document.addEventListener('pointerdown', function () { if (s && ctx && ctx.state !== 'running') ctx.resume(); }, true);
        pop.addEventListener('click', function (e) {
            var f = e.target.closest('.ls-fmt');
            if (!f) return;
            var fmt = f.getAttribute('data-format');
            if (fmt === prefs.format) return;
            prefs.format = fmt; save(); renderPrefs(); restartIfLive();
        });
        $('ls-kbps').addEventListener('change', function (e) { prefs.kbps = +e.target.value; save(); restartIfLive(); });
        $('ls-buf').addEventListener('change', function (e) { prefs.buf = +e.target.value; save(); if (s && s.format === 'opus') return; if (s) s.next = 0; });
        $('ls-vol').addEventListener('input', function (e) {
            prefs.vol = +e.target.value; save();
            $('ls-vol-val').textContent = prefs.vol + '%';
            if (gain) gain.gain.setTargetAtTime(volGain(), ctx.currentTime, 0.02);
        });
        document.addEventListener('pointerdown', function (e) {
            if (!pop.hidden && !pop.contains(e.target) && !btn.contains(e.target)) openPop(false);
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && !pop.hidden) { openPop(false); btn.focus(); }
        });
        window.addEventListener('resize', function () { if (!pop.hidden) place(); });
        window.addEventListener('pagehide', function () { stop(true); });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
