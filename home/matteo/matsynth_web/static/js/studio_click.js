/* Traccia Click di Studio: muto, solo, volume, suono, uscita e prova. Niente Record e niente clip.
 * Il muto e' il pulsante Click del trasporto; il resto passa da /api/click. */
(function () {
    'use strict';
    var MS = window.MatSynth = window.MatSynth || {};
    var tx = MS.i18n.t;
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

    function mount(parent, env) {
        var doc = parent.ownerDocument;
        var row = doc.createElement('div');
        row.className = 'st-clickrow';
        row.innerHTML =
            '<div class="st-head">' +
            '<span class="st-head-color"></span>' +
            '<div class="st-head-main">' +
            '<span class="st-head-name"><i class="fas fa-stopwatch" aria-hidden="true"></i><span class="st-head-label">Click</span></span>' +
            '<input type="range" class="st-click-vol pp-range" min="0" max="100" value="100" aria-label="' + tx('click.volume') + '">' +
            '</div>' +
            '<div class="st-head-btns">' +
            '<button type="button" class="st-mini st-mute" data-click="mute" aria-pressed="false" aria-label="' + tx('click.muto') + '">M</button>' +
            '<button type="button" class="st-mini st-solo" data-click="solo" aria-pressed="false" aria-label="' + tx('click.solo') + '">S</button>' +
            '</div></div>' +
            '<div class="st-click-tools">' +
            '<label>' + tx('click.uscita') + ' <select data-click="outputs"></select></label>' +
            '<label>' + tx('click.suono') + ' <select data-click="sound"></select></label>' +
            '<button type="button" class="st-click-test" data-click="preview">' + tx('click.prova') + '</button>' +
            '<span class="st-click-note" hidden></span>' +
            '</div>';
        parent.parentNode.insertBefore(row, parent.nextSibling);

        function q(sel) { return row.querySelector(sel); }
        var mute = q('[data-click="mute"]'), solo = q('[data-click="solo"]'), vol = q('.st-click-vol');
        var outputs = q('[data-click="outputs"]'), sound = q('[data-click="sound"]'), note = q('.st-click-note');
        var info = { channels: 0, sounds: [], separate: true }, current = {}, timer = null, signature = '';

        function fill(select, list, value) {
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

        function draw() {
            var d = env.daw();
            var c = d.click || current;
            current = c;
            mute.setAttribute('aria-pressed', String(!d.metronome_enabled));
            solo.setAttribute('aria-pressed', String(!!c.solo));
            if (doc.activeElement !== vol && !timer && c.volume !== undefined) vol.value = String(Math.round(c.volume * 100));
            fill(outputs, outputChoices(info.channels, c.outputs), (c.outputs || []).join(','));
            fill(sound, info.sounds.map(function (s) { return { value: s, label: soundLabels()[s] || s }; }), c.sound);
            note.hidden = info.separate;
            note.textContent = info.separate ? '' : tx('click.non_separato');
        }

        function load() {
            return env.api.request('GET', '/api/click').then(function (r) {
                if (!r.ok || !r.body) return;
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

        mute.addEventListener('click', function () { send('/api/daw/metronome/toggle', {}); });
        solo.addEventListener('click', function () { send('/api/click', { solo: solo.getAttribute('aria-pressed') !== 'true' }); });
        outputs.addEventListener('change', function () {
            send('/api/click', { outputs: outputs.value ? outputs.value.split(',').map(Number) : [] });
        });
        sound.addEventListener('change', function () { send('/api/click', { sound: sound.value }); });
        q('[data-click="preview"]').addEventListener('click', function () { send('/api/click/preview', {}); });
        vol.addEventListener('input', function () {
            clearTimeout(timer);
            timer = setTimeout(function () { timer = null; send('/api/click', { volume: Number(vol.value) / 100 }); }, 150);
        });
        outputs.addEventListener('focus', load);          // la scheda puo' essere cambiata

        load();
        return {
            render: function () {
                var d = env.daw();
                var sig = JSON.stringify([d.click, d.metronome_enabled]);
                if (sig !== signature) { signature = sig; draw(); }
            }
        };
    }

    MS.studioClick = { mount: mount, outputChoices: outputChoices };
    if (typeof module === 'object' && module.exports) module.exports = MS.studioClick;
})();
