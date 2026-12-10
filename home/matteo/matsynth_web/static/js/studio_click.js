/* Opzioni del Click (popover della freccia accanto al tamburo del trasporto): acceso/spento, suono, volume,
 * uscita, solo e prova, con i pallini del battito che seguono il trasporto. Tutto passa da /api/click;
 * l'interruttore e' lo stesso del tamburo (/api/daw/metronome/toggle). */
(function () {
    'use strict';
    var MS = window.MatSynth = window.MatSynth || {};
    var tx = MS.i18n.t;
    var ICONS = { beep: 'fa-wave-square', wood: 'fa-cube', cowbell: 'fa-bell', tick: 'fa-circle', sticks: 'fa-grip-lines-vertical' };
    function soundLabels() {
        return { beep: tx('click.suono_beep'), wood: tx('click.suono_wood'), cowbell: tx('click.suono_cowbell'),
            tick: tx('click.suono_tick'), sticks: tx('click.suono_sticks') };
    }

    // Scelte dell'uscita: la coppia 1-2 (come sempre), poi ogni singola uscita della scheda.
    function outputChoices(channels, current) {
        var n = channels >= 2 ? Math.min(channels, 64) : 2;
        var list = [{ value: '1,2', label: '1–2' }];
        for (var i = 1; i <= n; i++) list.push({ value: String(i), label: String(i) + (i === 1 ? ' (L)' : i === 2 ? ' (R)' : '') });
        var now = (current || []).join(',');
        if (!list.some(function (o) { return o.value === now; })) list.push({ value: now, label: now ? now.replace(/,/g, ' + ') : '—' });
        return list;
    }

    // env: api, daw(), playing(), meter() -> {num, pulseBeats}, bpm(), toast, refresh
    function mount(pop, env) {
        var doc = pop.ownerDocument, root = doc.defaultView || window;
        pop.innerHTML =
            '<div class="ck-head">' +
            '<span class="ck-icon" aria-hidden="true"><i class="fas fa-drum"></i></span>' +
            '<div class="ck-title"><h3>' + tx('click.titolo') + '</h3><span class="ck-sub"></span></div>' +
            '<button type="button" class="ck-switch" role="switch" aria-checked="false" data-click="power" data-pop-focus aria-label="' + tx('click.acceso') + '"><span class="ck-knob"></span></button>' +
            '</div>' +
            '<div class="ck-beats" aria-hidden="true"></div>' +
            '<div class="ck-label">' + tx('click.suono') + '</div>' +
            '<div class="ck-sounds" role="radiogroup" aria-label="' + tx('click.suono') + '"></div>' +
            '<div class="ck-label">' + tx('click.volume') + '</div>' +
            '<div class="ck-vol"><i class="fas fa-volume-down" aria-hidden="true"></i>' +
            '<input type="range" class="ck-range" min="0" max="100" value="100" aria-label="' + tx('click.volume') + '">' +
            '<output class="ck-vol-val">100%</output></div>' +
            '<div class="ck-row">' +
            '<label class="ck-field"><span>' + tx('click.uscita') + '</span><select data-click="outputs"></select></label>' +
            '<button type="button" class="ck-solo" data-click="solo" aria-pressed="false" aria-label="' + tx('click.solo') + '" title="' + tx('click.solo') + '">S</button>' +
            '<button type="button" class="ck-test" data-click="preview"><i class="fas fa-play" aria-hidden="true"></i>' + tx('click.prova') + '</button>' +
            '</div>' +
            '<p class="ck-note" hidden></p>';

        function q(sel) { return pop.querySelector(sel); }
        var power = q('[data-click="power"]'), solo = q('[data-click="solo"]'), vol = q('.ck-range'), volVal = q('.ck-vol-val');
        var outputs = q('[data-click="outputs"]'), sounds = q('.ck-sounds'), beats = q('.ck-beats'), sub = q('.ck-sub');
        var note = q('.ck-note'), icon = q('.ck-icon');
        var info = { channels: 0, sounds: [], separate: true }, current = {}, timer = null, signature = '', loaded = false;
        var demo = [];                                   // timer dell'animazione di "Prova"

        function fillSelect(select, list, value) {
            var sig = JSON.stringify(list);
            if (select.getAttribute('data-sig') !== sig) {
                select.setAttribute('data-sig', sig);
                select.textContent = '';
                list.forEach(function (o) {
                    var opt = doc.createElement('option');
                    opt.value = o.value;
                    opt.textContent = o.label;
                    select.appendChild(opt);
                });
            }
            if (doc.activeElement !== select) select.value = value;
        }

        function fillSounds(list, value) {
            var sig = JSON.stringify(list);
            if (sounds.getAttribute('data-sig') !== sig) {
                sounds.setAttribute('data-sig', sig);
                var names = soundLabels();
                sounds.innerHTML = list.map(function (s) {
                    return '<button type="button" class="ck-chip" role="radio" aria-checked="false" data-sound="' + s + '">' +
                        '<i class="fas ' + (ICONS[s] || 'fa-music') + '" aria-hidden="true"></i><span>' + (names[s] || s) + '</span></button>';
                }).join('');
            }
            var chips = sounds.querySelectorAll('.ck-chip');
            for (var i = 0; i < chips.length; i++) chips[i].setAttribute('aria-checked', String(chips[i].getAttribute('data-sound') === value));
        }

        function fillBeats() {
            var n = Math.max(1, Math.min(16, env.meter().num || 4));
            if (beats.children.length === n) return;
            var html = '';
            for (var i = 0; i < n; i++) html += '<span class="ck-dot' + (i === 0 ? ' is-first' : '') + '"></span>';
            beats.innerHTML = html;
            beats.classList.toggle('is-many', n > 8);
        }

        function setVolText(v) { volVal.textContent = Math.round(v) + '%'; vol.style.setProperty('--v', Math.round(v) + '%'); }

        function draw() {
            var d = env.daw();
            var c = d.click || current;
            current = c;
            var on = !!d.metronome_enabled;
            power.setAttribute('aria-checked', String(on));
            pop.classList.toggle('is-on', on);
            solo.setAttribute('aria-pressed', String(!!c.solo));
            if (doc.activeElement !== vol && !timer && c.volume !== undefined) { vol.value = String(Math.round(c.volume * 100)); setVolText(vol.value); }
            fillSelect(outputs, outputChoices(info.channels, c.outputs), (c.outputs || []).join(','));
            fillSounds(info.sounds, c.sound);
            fillBeats();
            sub.textContent = Math.round(env.bpm()) + ' BPM · ' + env.meter().text;
            q('.ck-test').disabled = env.playing();
            note.hidden = info.separate;
            note.textContent = info.separate ? '' : tx('click.non_separato');
        }

        function load() {
            return env.api.request('GET', '/api/click').then(function (r) {
                if (!r.ok || !r.body) return;
                loaded = true;
                info = { channels: r.body.channels || 0, sounds: r.body.sounds || [], separate: r.body.separate !== false };
                current = r.body.click || current;
                draw();
            });
        }

        function send(url, body) {
            return env.api.request('POST', url, body).then(function (r) {
                if (!r.ok) env.toast(r.error && r.error.message || tx('click.errore'), 'error');
                env.refresh();
                return r;
            });
        }

        // Un pallino che si accende: `index` da 0; il primo della battuta e' piu' forte (e fa pulsare l'icona).
        function flash(index) {
            var dots = beats.children;
            for (var i = 0; i < dots.length; i++) dots[i].classList.remove('is-hit');
            var dot = dots[index];
            if (!dot) return;
            void dot.offsetWidth;                                     // riparte l'animazione
            dot.classList.add('is-hit');
            if (index === 0) { icon.classList.remove('is-hit'); void icon.offsetWidth; icon.classList.add('is-hit'); }
        }

        // "Prova" suona una battuta a trasporto fermo: i pallini la seguono allo stesso tempo.
        function demoBar() {
            demo.forEach(root.clearTimeout);
            var n = beats.children.length, step = 60000 / Math.max(20, env.bpm()) * (env.meter().pulseBeats || 1);
            demo = [];
            for (var i = 0; i < n; i++) demo.push(root.setTimeout(flash.bind(null, i), 100 + i * step));
        }

        power.addEventListener('click', function () { send('/api/daw/metronome/toggle', {}); });
        solo.addEventListener('click', function () { send('/api/click', { solo: solo.getAttribute('aria-pressed') !== 'true' }); });
        outputs.addEventListener('change', function () {
            send('/api/click', { outputs: outputs.value ? outputs.value.split(',').map(Number) : [] });
        });
        sounds.addEventListener('click', function (e) {
            var chip = e.target.closest('.ck-chip');
            if (!chip) return;
            var s = chip.getAttribute('data-sound');
            fillSounds(info.sounds, s);                               // subito, senza aspettare la risposta
            send('/api/click', { sound: s }).then(function (r) {
                if (r.ok && !env.playing()) { send('/api/click/preview', {}); demoBar(); }   // si sente scegliendolo
            });
        });
        q('[data-click="preview"]').addEventListener('click', function () {
            send('/api/click/preview', {}).then(function (r) { if (r.ok) demoBar(); });
        });
        vol.addEventListener('input', function () {
            setVolText(vol.value);
            clearTimeout(timer);
            timer = setTimeout(function () { timer = null; send('/api/click', { volume: Number(vol.value) / 100 }); }, 150);
        });

        return {
            // Popover aperto: rilegge uscite e suoni (la scheda puo' essere cambiata) e ridisegna.
            open: function () { if (!loaded) draw(); load(); },
            render: function () {
                var d = env.daw(), mt = env.meter();
                var sig = JSON.stringify([d.click, d.metronome_enabled, mt.text, Math.round(env.bpm()), env.playing()]);
                if (sig !== signature) { signature = sig; draw(); }
            },
            // Battito del trasporto: `pulse` e' la pulsazione nella battuta ('1', '2'...), '' a trasporto fermo.
            beat: function (pulse) { if (pulse && !pop.hidden) flash(Number(pulse) - 1); }
        };
    }

    MS.studioClick = { mount: mount, outputChoices: outputChoices };
    if (typeof module === 'object' && module.exports) module.exports = MS.studioClick;
})();
