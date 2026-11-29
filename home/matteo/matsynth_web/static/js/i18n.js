/* MatSynth - i18n.js
 * Testi dell'interfaccia: t('sezione.chiave', {nome: valore}) cerca la chiave nella lingua scelta e sostituisce i
 * segnaposto {nome}. I testi stanno in static/lang/it.json (lingua di partenza) e static/lang/en.json; il server
 * manda quelli della lingua attiva in window.MS_STRINGS (script /lang.js, caricato per primo) e l'italiano resta il
 * ripiego per le chiavi che mancano in inglese. Sotto Node (tests/js) legge direttamente i file JSON.
 * Una frase = una sola chiave con i suoi segnaposto: non spezzare le frasi in pezzi (l'ordine delle parole cambia).
 * Per i plurali: due chiavi 'x.one' e 'x.other', scelte da tn('x', n, params).
 * Modulo puro: nessun DOM, nessuna rete. Va caricato prima di ogni altro script dell'applicazione. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.i18n = mod; }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var DEFAULT_LANG = 'it';
    var LANGS = ['it', 'en'];
    var strings = {};
    var lang = DEFAULT_LANG;

    function isNode() { return typeof module === 'object' && typeof require === 'function'; }

    // Sotto Node: unisce it.json e (se non e' l'italiano) la lingua scelta, come fa il server.
    function loadNode(l) {
        var merged = Object.assign({}, require('../lang/it.json'));
        if (l !== DEFAULT_LANG) Object.assign(merged, require('../lang/' + l + '.json'));
        return merged;
    }

    function use(l, dict) {
        lang = LANGS.indexOf(l) >= 0 ? l : DEFAULT_LANG;
        strings = dict || (isNode() ? loadNode(lang) : {});
        mug = null;
        return lang;
    }

    if (root && root.MS_STRINGS) use(root.MS_LANG, root.MS_STRINGS);
    else use(DEFAULT_LANG);

    function fill(text, params) {
        if (!params) return text;
        return text.replace(/\{(\w+)\}/g, function (m, name) {
            return Object.prototype.hasOwnProperty.call(params, name) && params[name] != null ? String(params[name]) : m;
        });
    }

    function t(key, params) {
        var text = strings[key];
        if (typeof text !== 'string') text = key;       // chiave sconosciuta: si vede subito a schermo e nei test
        return fill(text, params);
    }

    // Plurale: 'chiave.one' per 1, 'chiave.other' per gli altri; {n} e' sempre disponibile nei segnaposto.
    function tn(key, n, params) {
        var p = Object.assign({ n: n }, params || {});
        return t(key + (Number(n) === 1 ? '.one' : '.other'), p);
    }

    function has(key) { return typeof strings[key] === 'string'; }

    // Nomi dei preset di Mug-73: i nomi salvati (parti, scene, progetti) sono sempre quelli italiani di fabbrica; qui si
    // traducono solo per la visualizzazione, con la tabella di static/lang/mug73_names.<lingua>.json (window.MS_MUG73).
    // Un nome o una categoria senza traduzione (per esempio i tuoi preset) restano come sono.
    var mug = null;
    function mugTable() {
        if (mug) return mug;
        if (root && root.MS_MUG73) mug = root.MS_MUG73;
        else if (isNode() && lang !== DEFAULT_LANG) {
            try { mug = require('../lang/mug73_names.' + lang + '.json'); } catch (e) { mug = {}; }
        } else mug = {};
        return mug;
    }
    function mugName(name) {
        var t = mugTable().names;
        return t && typeof name === 'string' && Object.prototype.hasOwnProperty.call(t, name) ? t[name] : name;
    }
    // "Bassi/Acidi" -> "Bass/Acid": gruppo e sottogruppo si traducono ciascuno per conto suo.
    function mugCategory(cat) {
        if (typeof cat !== 'string' || !cat) return cat;
        var tab = mugTable();
        return cat.split('/').map(function (part, i) {
            var t = i === 0 ? tab.groups : tab.subs;
            return t && Object.prototype.hasOwnProperty.call(t, part) ? t[part] : part;
        }).join('/');
    }

    // Impostazioni locali per numeri e date (toLocaleString): seguono la lingua scelta.
    function locale() { return lang === 'en' ? 'en-US' : 'it-IT'; }

    return { t: t, tn: tn, has: has, use: use, locale: locale, mugName: mugName, mugCategory: mugCategory, lang: function () { return lang; }, LANGS: LANGS, DEFAULT_LANG: DEFAULT_LANG };
});
