/* MatSynth - score_worker.js: il Leggio calcola lo spartito qui, fuori dalla pagina (sul Pi su un altro core).
 * Riceve {id, bars, mode, key, tracks:[{id, sig, notes, drums}]} e risponde {id, ok, result} con la partitura di
 * score_model.compile. La cache per traccia resta qui tra una richiesta e l'altra: cambia una traccia, si
 * ricalcola solo quella. */
/* global importScripts */
importScripts('score_model.js');

var cache = {};
self.onmessage = function (e) {
    var req = e.data || {};
    try {
        if (req.reset) cache = {};
        var sm = self.MatSynth.scoreModel;
        var key = sm.chooseKey(req);
        if (req.preview) {
            var first = sm.preview(req, key);
            self.postMessage({ id: req.id, preview: first });
        }
        var result = sm.compile(req, cache, key);
        self.postMessage({ id: req.id, ok: true, result: result });
    } catch (err) {
        self.postMessage({ id: req.id, ok: false, error: String(err && err.message || err) });
    }
};
