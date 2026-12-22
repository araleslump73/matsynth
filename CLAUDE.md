# MatSynth — regole per Claude

## Implementazione e token
Quando implementi un task (pianificato o chiesto con un prompt) risparmia token senza mai abbassare la qualità:
- dividi il lavoro in compiti chiari e lancia subagenti adatti: `opus` (Opus 5.5) per compiti complicati (logica
  musicale/tempo reale delicata, concorrenza fra thread, algoritmi nuovi, bug difficili), `sonnet` per codice ben
  specificato (moduli, UI, test), `haiku` per lavoro meccanico (stringhe di lingua, eseguire test/bench, cercare nel codice);
- tieni per te il progetto, la logica delicata e la revisione finale del diff;
- compiti indipendenti in parallelo, mai due subagenti sullo stesso file;
- a ciascun subagente dai file, funzioni da riusare e criterio di fine, così non riparte da zero.
