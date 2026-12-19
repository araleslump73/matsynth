"""Il database del batterista: groove, fill e stili, scritti a mano come dati.

Tutto qui e' testo: drum_db.py lo legge, ne ricava le varianti, le intro e i
finali, e lo mette in cache. Nessuna esecuzione registrata: ogni pattern e'
scritto per questo progetto, sui modelli classici di ogni genere.

GROOVE. Ogni groove e' un dict {corsia: stringa}. Una stringa ha un carattere
per passo della griglia dello stile (4 per movimento = sedicesimi, 3 = terzine);
spazi e '|' servono solo a leggere. Lunga una battuta o due (le due battute si
alternano). Caratteri: '.' pausa, '1'..'9' colpo con quella dinamica
(1-3 sul rullante = ghost, 9 = pieno).

SCALA. Ogni stile ha `ladder`: 6 gradini di complessita' (R(etichetta, corsie)),
uno per colonna del pad, dal piu' semplice al piu' pieno. La complessita' e' il
ritmo (suddivisione, ghost, sincopi); la forza (pp..ff) la decide drummer.py
cambiando pezzi e livello, mai il ritmo. `soft` e' la corsia del backbeat piano
('x' cross-stick, 's' rullante, 'cl' clap). L'etichetta del gradino e' la chiave
drummer.lab.<etichetta> in static/lang.

Corsie: k cassa, s rullante, x cross-stick, cl clap, h hi-hat chiuso, o hi-hat
aperto, p hi-hat col pedale, r ride, b campana del ride, c crash, ch china,
sp splash, t1 t2 t3 tom (alto, medio, timpano), tb tamburello, sh shaker,
cb campanaccio, cv claves, cgh cgm cgl conga (aperta, chiusa, bassa),
bgh bgl bongo, tlh tll timbales, agh agl agogo.

Su uno stesso passo l'hi-hat aperto sostituisce il chiuso e la campana il ride.

FILL. Una partitura: un carattere per suddivisione (`div` per movimento:
2 crome, 3 terzine, 4 sedicesimi, 6 sestine, 8 trentaduesimi). Minuscola =
colpo normale, maiuscola = accento. Vedi FILL_TOKENS.
"""

# ── Note GM (canale 10) ────────────────────────────────────────────────────
VOICES = {
    'k': 36, 's': 38, 'x': 37, 'cl': 39, 'h': 42, 'p': 44, 'o': 46,
    'r': 51, 'b': 53, 'c': 49, 'c2': 57, 'ch': 52, 'sp': 55,
    't1': 48, 't2': 45, 't3': 43, 'tf': 41,
    'tb': 54, 'sh': 70, 'cb': 56, 'cv': 75,
    'cgh': 63, 'cgm': 62, 'cgl': 64, 'bgh': 60, 'bgl': 61,
    'tlh': 65, 'tll': 66, 'agh': 67, 'agl': 68,
}

# Dinamica dei caratteri '1'..'9'.
DIGIT_VELOCITY = {str(d): int(round(12 + 12.8 * d)) for d in range(1, 10)}

# Partiture dei fill: carattere -> [(corsia, cifra)].
FILL_TOKENS = {
    's': [('s', 7)], 'S': [('s', 9)], 'g': [('s', 3)], 'G': [('s', 5)],
    'L': [('s', 9)],                  # flam: con l'abbellimento (drum_db)
    'D': [('s', 7)],                  # drag: due abbellimenti
    'h': [('t1', 7)], 'H': [('t1', 9)],
    'm': [('t2', 7)], 'M': [('t2', 9)],
    'f': [('t3', 7)], 'F': [('t3', 9)],
    'v': [('tf', 7)], 'V': [('tf', 9)],   # timpano (floor tom)
    'k': [('k', 6)], 'K': [('k', 9)],
    'X': [('s', 9), ('k', 8)],
    'Y': [('t3', 9), ('k', 8)],
    'Z': [('c', 9), ('k', 9)],
    'W': [('c', 9), ('s', 9), ('k', 9)],
    'c': [('c', 8)], 'C': [('c2', 9), ('k', 8)],
    'o': [('o', 7)], 'O': [('o', 8), ('k', 7)],
    'x': [('h', 6)], 'p': [('p', 5)],
    'b': [('b', 7)], 'B': [('b', 9)],
    'q': [('x', 6)], 'Q': [('x', 8)],
    'e': [('cb', 7)], 'E': [('cb', 9)],
    'j': [('tlh', 7)], 'J': [('tlh', 9)],
    'n': [('tll', 7)], 'N': [('tll', 9)],
    'a': [('cl', 7)], 'A': [('cl', 9)],
    'z': [('sp', 8)],
    'T': [('t1', 9), ('t3', 9)],
    'i': [('ch', 8)],
    '<': [('cgm', 6)], '>': [('cgl', 7), ('k', 5)], '^': [('cgh', 7)],
    '-': [], '.': [],
}


def G(**lanes):
    return lanes


# ── Fill ───────────────────────────────────────────────────────────────────
# (nome, partitura, div, energia 1-3, etichette, contorno)
# Etichette = il vocabolario: ogni stile sceglie le sue. Contorno della
# dinamica: 'cres' sale, 'flat' resta, 'dim' scende, 'swell' parte piano.
FILLS = [
    # 1 movimento
    ('snare16', 'ssss', 4, 2, 'core', 'cres'),
    ('snare8', 's-s-', 4, 1, 'core soft', 'flat'),
    ('last3', '-sss', 4, 2, 'core', 'cres'),
    ('ghostdrag', 'ggsS', 4, 1, 'core soft funk', 'cres'),
    ('flam8', 'L-L-', 4, 2, 'core reggae', 'flat'),
    ('tompair', 'hhff', 4, 2, 'core toms', 'cres'),
    ('down4', 'shmf', 4, 2, 'core toms', 'cres'),
    ('up4', 'fmhS', 4, 2, 'toms', 'cres'),
    ('unison8', 'X-X-', 4, 3, 'power', 'flat'),
    ('snkick', 'sskk', 4, 2, 'linear funk', 'flat'),
    ('floorkick', 'FkFk', 4, 3, 'power toms metal', 'flat'),
    ('openlift', '--o-', 4, 1, 'soft drop core', 'flat'),
    ('kickpush', 'k-SS', 4, 2, 'core funk', 'cres'),
    ('dotted', 'S--s', 4, 2, 'core', 'dim'),
    ('crashpush', '--Z-', 4, 3, 'power push', 'flat'),
    ('drop1', '----', 4, 1, 'drop', 'flat'),
    ('dropkick', '---k', 4, 1, 'drop hiphop', 'flat'),
    ('sixlet', 'ssssss', 6, 3, 'core gospel', 'cres'),
    ('trip_sn', 'sss', 3, 2, 'core', 'cres'),
    ('trip_toms', 'hmf', 3, 2, 'toms', 'cres'),
    ('buzz', 'ssssssss', 8, 2, 'core dance second', 'swell'),
    ('hatroll', 'xxxxxxxx', 8, 1, 'hiphop', 'swell'),
    ('hattrip', 'xxx', 3, 1, 'hiphop', 'cres'),
    ('hatsix', 'xxxxxx', 6, 2, 'hiphop', 'cres'),
    ('clapflam', 'a-A-', 4, 2, 'dance', 'flat'),
    ('kickdbl', '--kk', 4, 1, 'hiphop drop', 'flat'),
    ('rushsn', '--sS', 4, 2, 'hiphop core', 'cres'),
    ('flamhit', 'L---', 4, 2, 'hiphop reggae soft', 'flat'),
    ('rimclick', 'q-qq', 4, 1, 'soft reggae', 'flat'),
    ('lin_gk', 'gkgS', 4, 2, 'funk linear', 'cres'),
    ('funk_open', 'gsgo', 4, 2, 'funk', 'flat'),
    ('tomflam', 'L-F-', 4, 2, 'toms reggae', 'flat'),
    ('cowacc', 'E-e-', 4, 2, 'latin', 'flat'),
    ('tim1', 'jjnn', 4, 2, 'latin', 'cres'),
    ('timtrip', 'jjn', 3, 2, 'latin', 'cres'),
    ('timflam', 'jn-N', 4, 2, 'latin', 'cres'),
    ('tek4', '<<<<', 4, 1, 'me', 'cres'),
    ('dumtek', '>-<<', 4, 1, 'me', 'flat'),
    ('splashup', '---z', 4, 1, 'soft core', 'flat'),
    # 2 movimenti
    ('snare16x2', 'ssss ssss', 4, 2, 'core dance', 'cres'),
    ('sn_toms2', 'ssss hhff', 4, 2, 'core toms', 'cres'),
    ('alt_shsh', 'shsh mfmf', 4, 3, 'toms', 'cres'),
    ('trip_toms2', 'shm fff', 3, 3, 'toms', 'cres'),
    ('dotted3', 'L--L --L-', 4, 2, 'core', 'flat'),
    ('dotted3_uni', 'X--X --X-', 4, 3, 'power', 'flat'),
    ('dotted3_floor', 'Y--Y --Y-', 4, 3, 'power toms', 'flat'),
    ('ghostbuild', 'gsgg sgsS', 4, 1, 'soft funk', 'cres'),
    ('linear_a', 'skfs kfsk', 4, 2, 'linear funk', 'flat'),
    ('linear_b', 'skks fkkf', 4, 3, 'linear', 'cres'),
    ('sixstroke', 'Sggs gsgS', 4, 2, 'funk linear', 'flat'),
    ('tomgap', 'hh-m m-ff', 4, 2, 'toms', 'cres'),
    ('call2', 'S-S- hmfk', 4, 3, 'core toms', 'cres'),
    ('late2', '--ss hhff', 4, 2, 'toms core', 'cres'),
    ('sssK', 'sssK sssK', 4, 2, 'linear core', 'flat'),
    ('push2', 'ssss Z---', 4, 3, 'power push', 'cres'),
    ('eighths_up', 'f-m- h-S-', 4, 2, 'toms soft', 'cres'),
    ('sextoms', 'sshhmm ffffkk', 6, 3, 'toms gospel', 'cres'),
    ('sext_lin', 'skkskk fkkfkk', 6, 3, 'linear gospel metal', 'cres'),
    ('roll32', 's-s-ssss ssssssss', 8, 3, 'dance core', 'swell'),
    ('bonham2', 'kss kff', 3, 3, 'power toms', 'flat'),
    ('drop2', '---- ---k', 4, 1, 'drop', 'flat'),
    ('stop2', 'X--- ----', 4, 2, 'drop power', 'flat'),
    ('flamtoms', 'L-h- m-F-', 4, 2, 'toms reggae', 'cres'),
    ('softtoms', 'f-f- m-h-', 4, 1, 'soft toms', 'dim'),
    ('rim2', 'q-q- q-qq', 4, 1, 'soft reggae', 'cres'),
    ('hhroll2', 'xxxxxxxx xxxxxxxx', 8, 2, 'hiphop', 'swell'),
    ('hhtrip2', 'xxx xxx', 3, 1, 'hiphop', 'cres'),
    ('snflamhh', 'L--- x-xx', 4, 2, 'hiphop', 'flat'),
    ('kicks2', 'k--k --k-', 4, 1, 'hiphop drop', 'flat'),
    ('clap2', 'a-a- aaaa', 4, 2, 'dance', 'cres'),
    ('funk_lin1', 'skgk sgks', 4, 2, 'funk linear', 'flat'),
    ('funk_ghost2', 'gSgg gsgS', 4, 2, 'funk', 'flat'),
    ('reg_toms', '--hm f---', 4, 2, 'reggae', 'flat'),
    ('reg_snare', '-S-S L---', 4, 2, 'reggae', 'flat'),
    ('reg_roll', 'ssss S---', 4, 2, 'reggae second', 'cres'),
    ('reg_trip', 'hmf -F-', 3, 2, 'reggae', 'flat'),
    ('tim2', 'jjjj nnnn', 4, 2, 'latin', 'cres'),
    ('timcall', 'J-j- n-N-', 4, 2, 'latin', 'flat'),
    ('timsync', 'J--J --J-', 4, 3, 'latin', 'flat'),
    ('abanico', 'ssss J---', 4, 3, 'latin', 'cres'),
    ('cowtim', 'E-jj nnN-', 4, 3, 'latin', 'cres'),
    ('sl_call', 'S-sS -sS-', 4, 2, 'second', 'flat'),
    ('sl_bass', 'K-S- K-SS', 4, 2, 'second', 'cres'),
    ('sam_call', 'S-sS -sSS', 4, 3, 'samba', 'cres'),
    ('sam_surdo', 'f--F f--F', 4, 2, 'samba', 'flat'),
    ('afro_toms', 'h-hm -f-f', 4, 2, 'afro', 'flat'),
    ('afro_sn', '-s-s s-s-', 4, 1, 'afro', 'flat'),
    ('afro_lin', 'sksk hkfk', 4, 2, 'afro linear', 'flat'),
    ('me_tek2', '<<<< <<<>', 4, 2, 'me', 'cres'),
    ('me_roll', '<-<< >-<<', 4, 2, 'me', 'flat'),
    ('me_dum', '>--< >-<-', 4, 1, 'me', 'flat'),
    ('metal_6', 'shmfkk shmfkk', 6, 3, 'metal', 'cres'),
    ('metal_dk2', 'XkXk SkSk', 4, 3, 'metal', 'flat'),
    # 4 movimenti
    ('descent16', 'ssss hhhh mmmm ffff', 4, 3, 'core toms', 'cres'),
    ('build_sn', 's-s- s-s- ssss SSSS', 4, 3, 'core dance', 'cres'),
    ('shmf4', 'shmf shmf shmf shmF', 4, 3, 'toms', 'cres'),
    ('mixed4', 'ssss sshh mmff FFkk', 4, 3, 'toms core', 'cres'),
    ('stabs332', 'X--X --X- X--X --X-', 4, 3, 'power', 'flat'),
    ('call4', 'S-sh -mf- S-sh -mfk', 4, 3, 'toms', 'cres'),
    ('ghostcres', 'gsgg sggs gsgs SSSS', 4, 2, 'funk core', 'cres'),
    ('climb', 'FkFk mkmk hkhk SkSk', 4, 3, 'power toms metal', 'cres'),
    ('roll4', 'ssss ssss ssss ssss', 4, 3, 'core dance second', 'swell'),
    ('lin4', 'skks fkkf mkkm SkkS', 4, 3, 'linear', 'cres'),
    ('half_fill', '---- ---- --ss SSSS', 4, 2, 'core soft', 'cres'),
    ('flams4', 'L-s- L-s- Lsss LLLL', 4, 3, 'core', 'cres'),
    ('uni_build', 'X-X- X-X- XXXX XXXX', 4, 3, 'power dance', 'cres'),
    ('round', 'hhmm ffss hhmm ffss', 4, 3, 'toms', 'cres'),
    ('syncop4', 'S--S --S- -S-S SSSS', 4, 3, 'core', 'cres'),
    ('trip4', 'Shm Shm Fmh SSS', 3, 3, 'toms', 'cres'),
    ('bonham4', 'kss kss kff kff', 3, 3, 'power toms', 'flat'),
    ('sext4', 'ssssss hhhhhh mmmmmm ffffff', 6, 3, 'toms gospel', 'cres'),
    ('tom_eighths', 'h-h- m-m- f-f- F-F-', 4, 2, 'toms soft', 'cres'),
    ('soft4', 'g-g- g-gs g-ss s-sS', 4, 1, 'soft core', 'cres'),
    ('clap_build4', 'a-a- a-a- aaaa AAAA', 4, 3, 'dance', 'cres'),
    ('drop4', '---- ---- ---- ---k', 4, 1, 'drop', 'flat'),
    ('hhroll4', 'x---x--- x---x--- x-x-x-x- xxxxxxxx', 8, 2, 'hiphop', 'cres'),
    ('funk4', 'gSgk gsgk SkgS kSgS', 4, 3, 'funk linear', 'flat'),
    ('reg_4', 'L--- --hm f--- -F--', 4, 2, 'reggae', 'flat'),
    ('tim4', 'jjjj nnnn jjjj NNNN', 4, 3, 'latin', 'cres'),
    ('timbal_mix', 'J-jn -nj- E-jj nnNN', 4, 3, 'latin', 'cres'),
    ('sam_4', 'S-sS -sS- S-sS SSSS', 4, 3, 'samba second', 'cres'),
    ('sl_4', 's-ss -ss- ssss S-S-', 4, 2, 'second', 'cres'),
    ('afro_4', 'h-hm -f-f sksk hkfk', 4, 3, 'afro', 'cres'),
    ('me_4', '<-<< >-<< <<<< >>>>', 4, 2, 'me', 'cres'),
    ('metal_4', 'XkXk XkXk SkSk FkFk', 4, 3, 'metal', 'flat'),
    ('metal_toms4', 'hkhk mkmk fkfk FkFk', 4, 3, 'metal', 'cres'),
    # Vocabolari dei batteristi (drummer.DRUMMERS[...]['vocab']): si aggiungono a quello dello stile.
    # space: giri larghi e lenti, tom profondi e timpano, tanto spazio.
    ('sp_one', 'V---', 4, 1, 'space', 'flat'),
    ('sp_floor1', 'f-V-', 4, 2, 'space', 'cres'),
    ('sp_two', 'f--- v-V-', 4, 2, 'space toms', 'cres'),
    ('sp_trip2', 'hmf fvV', 3, 2, 'space', 'cres'),
    ('sp_drop2', '---- f-V-', 4, 1, 'space drop', 'flat'),
    ('sp_toms4', 'h-h- m-m- f-f- v-V-', 4, 2, 'space toms', 'cres'),
    ('sp_trip4', 'h-h m-m f-f vvV', 3, 2, 'space', 'cres'),
    ('sp_wide4', 'S--- h--- m-f- v-V-', 4, 2, 'space', 'cres'),
    # prog: gruppi da 3 sui sedicesimi, giri di tom melodici, campana e splash.
    ('pr_splash1', 'sSz-', 4, 2, 'prog', 'flat'),
    ('pr_3s1', 'shmS', 4, 2, 'prog', 'cres'),
    ('pr_bell2', 'B-s- h-mF', 4, 2, 'prog', 'flat'),
    ('pr_3s2', 'shms hmsh', 4, 3, 'prog toms', 'cres'),
    ('pr_six2', 'shmfvk shmfvK', 6, 3, 'prog virt', 'cres'),
    ('pr_3over4', 'shms hmsh mshm shmV', 4, 3, 'prog', 'cres'),
    ('pr_melod4', 'h-hm m-mf f-fv hmfV', 4, 3, 'prog toms', 'cres'),
    ('pr_odd4', 'S-sS -sh- m-fS -vV-', 4, 2, 'prog', 'flat'),
    # virt: lineari a sestine con la doppia cassa, biscrome, china.
    ('vi_lin1', 'skks', 4, 2, 'virt linear', 'flat'),
    ('vi_six1', 'skkskk', 6, 3, 'virt', 'cres'),
    ('vi_china2', 'shmf vvKi', 4, 3, 'virt', 'cres'),
    ('vi_32', 'ssssssss hhhhmmmm', 8, 3, 'virt', 'cres'),
    ('vi_lin2', 'skkskk hkkmkk', 6, 3, 'virt linear', 'cres'),
    ('vi_lin4', 'skkskk hkkmkk fkkvkk SkkVkk', 6, 3, 'virt', 'cres'),
    ('vi_dbl4', 'skkk skkk hkkk mkkk', 4, 3, 'virt metal', 'cres'),
    ('vi_32_4', 'ssssssss hhhhhhhh mmmmffff vvvvVVVV', 8, 3, 'virt', 'cres'),
    # jazzf: il batterista jazz negli stili dritti (commenti, bombe di cassa, terzine).
    ('jz_bomb1', '-s-K', 4, 1, 'jazzf', 'flat'),
    ('jz_brush1', 'gsgs', 4, 1, 'jazzf soft', 'cres'),
    ('jz_trip1', 'sSs', 3, 2, 'jazzf', 'cres'),
    ('jz_comp2', 's--s -sK-', 4, 2, 'jazzf', 'flat'),
    ('jz_trip2', 's-s sKs', 3, 2, 'jazzf', 'cres'),
    ('jz_toms2', 'shm f-K', 3, 2, 'jazzf', 'cres'),
    ('jz_4', '-s-s -sk- s-sK -sS-', 4, 2, 'jazzf', 'flat'),
    ('jz_trip4', 's-s -sK s-s shF', 3, 2, 'jazzf', 'cres'),
]

# Fill a terzine (stili swing, shuffle, 12/8): stesse regole, griglia ternaria.
TRIPLET_FILLS = [
    ('t_sss', 'sss', 3, 2, 'tcore', 'cres'),
    ('t_s_s', 's-s', 3, 1, 'tcore tsoft', 'flat'),
    ('t_gsS', 'gsS', 3, 2, 'tcore', 'cres'),
    ('t_ggS', 'ggS', 3, 1, 'tsoft', 'cres'),
    ('t_hmf', 'hmf', 3, 2, 'ttoms', 'cres'),
    ('t_fmh', 'fmH', 3, 2, 'ttoms', 'cres'),
    ('t_XX', 'X-X', 3, 3, 'tpower', 'flat'),
    ('t_Fkk', 'Fkk', 3, 3, 'tpower ttoms', 'flat'),
    ('t_lateS', '--S', 3, 1, 'tsoft jazz', 'flat'),
    ('t_kss', 'kss', 3, 2, 'tcore', 'cres'),
    ('t_six', 'ssssss', 6, 3, 'tcore gospel', 'cres'),
    ('t_bomb', '--K', 3, 2, 'jazz', 'flat'),
    ('t_drop', '---', 3, 1, 'tsoft', 'flat'),
    ('t_open', '--o', 3, 1, 'tsoft', 'flat'),
    ('t_sss_mmf', 'sss mmf', 3, 2, 'tcore ttoms', 'cres'),
    ('t_shm_fkk', 'shm fkk', 3, 3, 'ttoms tpower', 'cres'),
    ('t_Ssg2', 'Ssg Ssg', 3, 2, 'tcore', 'flat'),
    ('t_s_s2', 's-s s-s', 3, 1, 'tsoft tcore', 'cres'),
    ('t_kss2', 'kss kff', 3, 3, 'tpower ttoms', 'flat'),
    ('t_shf2', 'shf shf', 3, 3, 'ttoms', 'cres'),
    ('t_XX2', 'X-X X-X', 3, 3, 'tpower', 'flat'),
    ('t_late2', '--s sSS', 3, 2, 'tcore', 'cres'),
    ('t_gsg2', 'gsg sgS', 3, 1, 'tsoft', 'cres'),
    ('t_hhm2', 'hhm mff', 3, 2, 'ttoms', 'cres'),
    ('t_flam2', 'L-s L-s', 3, 2, 'tcore', 'flat'),
    ('t_comp2', '-s- -sK', 3, 2, 'jazz', 'flat'),
    ('t_six2', 'sshhmm ffffkk', 6, 3, 'ttoms gospel', 'cres'),
    ('t_sixlin2', 'skkskk fkkfkk', 6, 3, 'gospel', 'cres'),
    ('t_sss4', 'sss hhh mmm fff', 3, 3, 'ttoms', 'cres'),
    ('t_shm4', 'shm shm fmh fff', 3, 3, 'ttoms', 'cres'),
    ('t_kss4', 'kss kss kff kff', 3, 3, 'tpower ttoms', 'flat'),
    ('t_Ss4', 'S-s S-s S-s SSS', 3, 3, 'tcore', 'cres'),
    ('t_build4', 's-s s-s sss SSS', 3, 2, 'tcore', 'cres'),
    ('t_XX4', 'X-X -X- X-X SSS', 3, 3, 'tpower', 'flat'),
    ('t_gsg4', 'gsg sgs gsg SSS', 3, 2, 'tsoft tcore', 'cres'),
    ('t_shf4', 'shf shf shf shF', 3, 3, 'ttoms', 'cres'),
    ('t_climb4', 'Fkk Mkk Hkk Skk', 3, 3, 'tpower ttoms', 'cres'),
    ('t_roll4', 'sss sss sss sss', 3, 3, 'tcore', 'swell'),
    ('t_flam4', 'L-- L-- L-s SSS', 3, 2, 'tcore', 'cres'),
    ('t_toms8', 'h-h m-m f-f F-F', 3, 2, 'ttoms tsoft', 'cres'),
    ('t_lateroll4', '--- --- -ss SSS', 3, 2, 'tsoft tcore', 'cres'),
    ('t_jazz4', '-s- -sK -s- S-K', 3, 2, 'jazz', 'flat'),
    ('t_bebop4', 's-s -sk s-s SKS', 3, 3, 'jazz', 'flat'),
    ('t_jtoms4', 'shm f-k hmf S-K', 3, 3, 'jazz', 'cres'),
    ('t_gos4', 'SkkSkk shmfkk SkkSkk shmfkk', 6, 3, 'gospel', 'cres'),
    ('t_gos2', 'skfskf SkkSkk', 6, 3, 'gospel', 'cres'),
]

# ── Stili ──────────────────────────────────────────────────────────────────
# ladder: la scala della complessita', 6 gradini dal piu' semplice al piu' ricco. Ogni gradino aggiunge
# qualcosa che si sente (e ha la sua etichetta per il pad): 0 l'essenziale (cassa, rullante, ottavi o quarti,
# niente sincopi, ghost solo poche e solo con lo slider); poi una cassa in piu', una variazione su due battute o un colore, le ghost,
# i sedicesimi o la cassa sincopata, il groove pieno. I groove sono scritti a forza media e col
# charleston chiuso ('h') per il tempo: piano/forte (drummer.py, _Player.orchestrate) sceglie poi i pezzi
# (cross-stick, charleston, ride, crash) e quanto forte, senza mai aggiungere note al ritmo.
# Sul rullante le cifre 1-3 sono ghost (suonate fra v20 e v33, sotto il backbeat di 20-27 dB).
# meter3: la famiglia da usare in 3/4 (WALTZ_FAMILIES). swing: di base (0-1); swing_unit: 16 o 8.
# vocab: le etichette dei fill dello stile (il batterista aggiunge le sue).
# soft: il backbeat nelle parti piano ('x' cross-stick, 's' rullante leggero, 'cl' battito di mani).


def R(label, **lanes):
    """Un gradino della scala: etichetta breve (per il pad) e corsie."""
    return {'label': label, 'lanes': lanes}


STYLES = {
    'rock': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='marco', meter3='waltz', soft='x',
        vocab='core toms power linear drop soft push',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='7.5. 7.5. 7.5. 7.5.'),
            R('+ cassa', k='8... .... 8.7. ....', s='.... 8... .... 8...', h='7.5. 7.5. 7.5. 7.5.'),
            R('variazione', k='8... .... 8.7. .... | 8... ..6. 8.7. ....', s='.... 8... .... 8... | .... 8... .... 8...',
              h='7.5. 7.5. 7.5. 7.5. | 7.5. 7.5. 7.5. 7...', o='.... .... .... .... | .... .... .... ..6.'),
            R('+ ghost', k='8... ..6. 8.7. ....', s='.... 8..2 .... 8.2.', h='7.5. 7.5. 7.5. 7...', o='.... .... .... ..6.'),
            R('sedicesimi', k='8... ..6. 8.7. ...5', s='.... 8..2 .2.. 8..2', h='7464 7464 7464 7464'),
            R('pieno', k='8... ..6. 8.7. ...5 | 8..6 ..6. 8.7. .6..', s='.... 8..2 .2.. 8..2 | .2.. 8..2 .2.2 8...',
              h='7464 7464 7464 7464 | 7464 7464 7464 74..', o='.... .... .... .... | .... .... .... ..6.'),
        ]),
    'hardrock': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='sara', meter3='waltz', soft='s',
        vocab='core toms power linear push metal',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 9... .... 9...', h='7.6. 7.6. 7.6. 7.6.'),
            R('+ cassa', k='8... ..7. 8... ....', s='.... 9... .... 9...', h='7.6. 7.6. 7.6. 7.6.'),
            R('cassa in ottavi', k='8... ..7. 8.7. .... | 8.7. ..7. 8.7. ....', s='.... 9... .... 9... | .... 9... .... 9...',
              h='7.6. 7.6. 7.6. 7.6. | 7.6. 7.6. 7.6. 7...', o='.... .... .... .... | .... .... .... ..7.'),
            R('+ ghost', k='8... ..7. 8.7. ....', s='.... 9... ..2. 9..2', h='7.6. 7.6. 7.6. 7...', o='.... .... .... ..7.'),
            R('cassa sincopata', k='8... ..77 8... ..7.', s='.... 9... ..2. 9..2', h='7.6. 7.6. 7.6. 7.6.'),
            R('pieno', k='8.77 ..7. 8.77 ..7. | 8.77 ..7. 8.7. .77.', s='.... 9..2 .... 9.2. | .... 9..2 .2.. 9...',
              h='7.6. 7.6. 7.6. 7.6. | 7.6. 7.6. 7.6. ....', t3='.... .... .... .... | .... .... .... ..8.'),
        ]),
    'metal': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='sara', meter3='sixeight', soft='s',
        vocab='power toms metal linear push core virt',
        ladder=[
            R('essenziale', k='9... .... 9... ....', s='.... 9... .... 9...', h='8.7. 8.7. 8.7. 8.7.'),
            R('+ cassa', k='9... ..9. 9... ..9.', s='.... 9... .... 9...', h='8.7. 8.7. 8.7. 8.7.'),
            R('cassa in ottavi', k='9.9. ..9. 9.9. ..9.', s='.... 9... .... 9...', h='8.7. 8.7. 8.7. 8.7.'),
            R('doppia cassa', k='9.9. 9.9. 9.9. 9.9.', s='.... 9... .... 9...', h='8... 8... 8... 8...'),
            R('sedicesimi di cassa', k='9898 9898 9898 9898', s='.... 9... .... 9...', h='8... 8... 8... 8...'),
            R('galoppo', k='98.9 98.9 98.9 98.9 | 9898 9898 9898 9898', s='.... 9... .... 9... | .... 9... .... 9..9',
              h='8... 8... 8... 8... | 8... 8... 8... 8...'),
        ]),
    'punk': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='marco', meter3='waltz', soft='s',
        vocab='core power toms push',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='7.7. 7.7. 7.7. 7.7.'),
            R('+ cassa', k='8... ..8. 8... ....', s='.... 8... .... 8...', h='7.7. 7.7. 7.7. 7.7.'),
            R('cassa in ottavi', k='8... ..8. 8.8. ....', s='.... 8... .... 8...', h='7.7. 7.7. 7.7. 7.7.'),
            R('in levare', k='8... 8... 8... 8...', s='..8. ..8. ..8. ..8.', h='7... 7... 7... 7...'),
            R('cassa sincopata', k='8..8 ..8. 8..8 ..8.', s='.... 8... .... 8...', h='7.7. 7.7. 7.7. 7.7.'),
            R('pieno', k='8... 8... 8... 8... | 8.8. ..8. 8.8. ..88', s='..8. ..8. ..8. ..8. | .... 8... .... 8..8',
              h='7... 7... 7... 7... | 7.7. 7.7. 7.7. 7.7.'),
        ]),
    'pop': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='waltz', soft='x',
        vocab='core soft toms dance drop linear',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ cassa', k='8... .... 8.7. ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ tamburello', k='8... ..6. 8... ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.',
              tb='.... 6... .... 6...'),
            R('+ ghost', k='8... ..6. 8.7. ....', s='.... 8... ..2. 8...', h='6.4. 6.4. 6.4. 6.4.', tb='.... 6... .... 6...'),
            R('sedicesimi', k='8..6 ..6. 8... ....', s='.... 8..2 .... 8...', h='6464 6464 6464 6464'),
            R('pieno', k='8..6 ..6. 8.6. .... | 8..6 ..6. 8... ..6.', s='.... 8..2 .2.. 8... | .... 8..2 .2.. 8..2',
              h='6464 6464 6464 6464 | 6464 6464 6464 64..', o='.... .... .... .... | .... .... .... ..6.',
              sh='5353 5353 5353 5353 | 5353 5353 5353 5353'),
        ]),
    'ballad': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='nico', meter3='sixeight', soft='x',
        vocab='core soft toms space',
        ladder=[
            R('essenziale', k='8... .... 7... ....', s='.... 8... .... 8...', h='6... 6... 6... 6...'),
            R('ottavi', k='8... .... 7... ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ cassa', k='8... .... ..7. ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ ghost', k='8... ..5. ..7. ....', s='.... 8... .... 8..2', h='6.4. 6.4. 6.4. 6...', o='.... .... .... ..5.'),
            R('sedicesimi', k='8... ..5. ..7. ..5.', s='.... 8..1 .... 8..2', h='6444 6444 6444 6444'),
            R('pieno', k='8... ..5. ..7. ..5. | 8... ..5. ..7. ....', s='.... 8..1 .... 8..2 | ..1. 8... .... 8...',
              h='6444 6444 6444 6444 | 6444 6444 6444 6...', t3='.... .... .... .... | .... .... .... ..6.',
              tf='.... .... .... .... | .... .... .... ...7'),
        ]),
    'funk': dict(
        grid=4, swing=0.1, swing_unit=16, drummer='anna', meter3='sixeight', soft='x',
        vocab='core funk linear soft drop',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ cassa', k='8... ..7. ..7. ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('variazione', k='8... ..7. ..7. .... | 8.7. .... ..7. ....', s='.... 8... .... 8... | .... 8... .... 8...',
              h='6.4. 6.4. 6.4. 6.4. | 6.4. 6.4. 6.4. 6...', o='.... .... .... .... | .... .... .... ..6.'),
            R('+ ghost', k='8... ..7. ..7. ....', s='.... 8..2 .2.. 8..2', h='6.4. 6.4. 6.4. 6.4.'),
            R('sedicesimi', k='8... ..7. ..7. .6..', s='.... 8..2 .2.. 8..2', h='6464 6464 6464 6464'),
            R('pieno', k='8..6 ..7. .7.. ..6. | 8... ..7. ..7. .6..', s='.2.2 8..2 .2.. 8.2. | .2.. 8..2 .2.2 8..2',
              h='6464 6.64 6464 6.64 | 6464 6.64 6464 6464', o='.... ..6. .... ..6. | .... ..6. .... ....'),
        ]),
    'soul': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='sixeight', soft='x',
        vocab='core soft toms funk',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.'),
            R('+ cassa', k='8... ..6. 8... ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.'),
            R('rullante in quarti', k='8... ..6. 8... ....', s='7... 8... 7... 8...', h='6.5. 6.5. 6.5. 6.5.',
              tb='.... 7... .... 7...'),
            R('+ ghost', k='8... ..6. 8.6. ....', s='7... 8..2 7... 8..2', h='6.5. 6.5. 6.5. 6.5.', tb='.... 7... .... 7...'),
            R('sedicesimi', k='8... ..6. 8.6. ...5', s='7... 8..2 7... 8..2', h='6454 6454 6454 6454', tb='.... 7... .... 7...'),
            R('pieno', k='8... ..6. 8.6. ...5 | 8..5 ..6. 8.6. ....', s='7... 8..2 7..2 8..2 | 7... 8..2 7... 8.2.',
              h='6454 6454 6454 6454 | 6454 6454 6454 64..', o='.... .... .... .... | .... .... .... ..6.',
              tb='.... 7... .... 7... | .... 7... .... 7...'),
        ]),
    'rnb': dict(
        grid=4, swing=0.5, swing_unit=16, drummer='anna', meter3='sixeight', soft='x',
        vocab='soft linear funk hiphop drop core',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='5.4. 5.4. 5.4. 5.4.'),
            R('+ cassa', k='8... .... ..7. ..6.', s='.... 8... .... 8...', h='5.4. 5.4. 5.4. 5.4.'),
            R('variazione', k='8... .... ..7. ..6. | 8.6. .... ..7. ....', s='.... 8... .... 8... | .... 8... .... 8...',
              h='5.4. 5.4. 5.4. 5.4. | 5.4. 5.4. 5.4. 5...', o='.... .... .... .... | .... .... .... ..5.'),
            R('+ ghost', k='8... .... ..7. ..6.', s='.... 8..2 .2.. 8.2.', h='5.4. 5.4. 5.4. 5.4.'),
            R('sedicesimi', k='8... ...6 ..7. ....', s='.... 8..2 .2.. 8.2.', h='5454 5454 5454 5454'),
            R('pieno', k='8... ...6 ..7. .... | 8..6 .... ..7. ..6.', s='.... 8..2 .2.. 8.2. | ..2. 8..2 .... 8.2.',
              h='5454 5454 5454 5454 | 5.54 5.54 5.54 5.54', o='.... .... .... .... | .... .... .... ..5.',
              cl='.... 6... .... 6... | .... 6... .... 6...'),
        ]),
    'hiphop': dict(
        grid=4, swing=0.55, swing_unit=16, drummer='marco', meter3='sixeight', soft='s',
        vocab='hiphop drop soft linear',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='5.4. 5.4. 5.4. 5.4.'),
            R('boom bap', k='8... .... ..8. ....', s='.... 8... .... 8...', h='5.4. 5.4. 5.4. 5.4.'),
            R('variazione', k='8... ..7. ..8. .... | 8.7. .... ..8. ....', s='.... 8... .... 8... | .... 8... .... 8...',
              h='5.4. 5.4. 5.4. 5.4. | 5.4. 5.4. 5.4. 5.4.'),
            R('+ ghost', k='8... ..7. ..8. ....', s='.... 8... ..2. 8..2', h='5.4. 5.4. 5.4. 5.4.'),
            R('sedicesimi', k='8... ...7 ..8. ....', s='.... 8... ..2. 8..2', h='6565 6565 6565 6565'),
            R('pieno', k='8... ...7 ..8. .... | 8..7 .... .8.. ..7.', s='.... 8... .... 8..2 | .... 8..2 .... 8...',
              h='6565 6565 6565 6565 | 6565 6565 6565 65..', o='.... .... .... .... | .... .... .... ..6.'),
        ]),
    'dance': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='waltz', soft='cl',
        vocab='dance drop core',
        ladder=[
            R('cassa dritta', k='8... 8... 8... 8...', cl='.... 7... .... 7...', h='..6. ..6. ..6. ..6.'),
            R('+ rullante', k='8... 8... 8... 8...', cl='.... 7... .... 7...', s='.... 8... .... 8...', h='..6. ..6. ..6. ..6.'),
            R('aperto in levare', k='8... 8... 8... 8...', cl='.... 7... .... 7...', s='.... 8... .... 8...', o='..7. ..7. ..7. ..7.'),
            R('+ charleston', k='8... 8... 8... 8...', cl='.... 7... .... 7...', s='.... 8... .... 8...', o='..7. ..7. ..7. ..7.',
              h='5... 5... 5... 5...'),
            R('sedicesimi', k='8... 8... 8... 8...', cl='.... 7... .... 7...', s='.... 8... .... 8...', o='..7. ..7. ..7. ..7.',
              h='54.4 54.4 54.4 54.4'),
            R('pieno', k='8... 8... 8... 8... | 8... 8... 8... 8...', cl='.... 7... .... 7... | .... 7... .... 7.77',
              s='.... 8... .... 8... | .... 8... .... 8...', o='..7. ..7. ..7. ..7. | ..7. ..7. ..7. ..7.',
              h='54.4 54.4 54.4 54.4 | 54.4 54.4 54.4 54.4', sh='4343 4343 4343 4343 | 4343 4343 4343 4343'),
        ]),
    'country': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='marco', meter3='waltz', soft='x',
        vocab='core soft toms',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.'),
            R('+ cassa', k='8... .... 8.6. ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.'),
            R('+ tamburello', k='8... .... 8.6. ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.',
              tb='..5. ..5. ..5. ..5.'),
            R('treno', k='8... .... 8... ....', s='3.3. 7.3. 3.3. 7.3.'),
            R('treno in sedicesimi', k='8... .... 8... ....', s='3232 7232 3232 7232'),
            R('pieno', k='8... .... 8.6. .... | 8... ..6. 8... ....', s='3343 7343 3343 7343 | 3343 7343 3343 7377'),
        ]),
    'reggae': dict(
        grid=4, swing=0.3, swing_unit=16, drummer='nico', meter3='sixeight', soft='x',
        vocab='reggae soft drop space',
        ladder=[
            R('one drop', k='.... .... 8... ....', x='.... .... 8... ....', h='6.4. 6.4. 6.4. 6.4.'),
            R('rockers', k='8... .... 8... ....', x='.... .... 8... ....', h='6.4. 6.4. 6.4. 6.4.'),
            R('steppers', k='8... 8... 8... 8...', x='.... .... 8... ....', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ ghost', k='.... .... 8... ....', x='.... .... 8... ....', s='.... ..2. .... ..2.', h='6.4. 6.4. 6.4. 6.4.'),
            R('sedicesimi', k='.... .... 8... ....', x='.... .... 8... ...5', s='.... ..2. .... ....', h='6.44 6.44 6.44 6.44'),
            R('pieno', k='.... .... 8... .... | 8... .... 8... ....', x='.... .... 8... ...5 | .... .... 8... ....',
              s='.... ..2. .... .... | .2.. ..2. .... ..2.', h='6.44 6.44 6.44 6.44 | 6.44 6.44 6.44 6...',
              o='.... .... .... .... | .... .... .... ..6.'),
        ]),
    'neworleans': dict(
        grid=4, swing=0.25, swing_unit=16, drummer='anna', meter3='waltz', soft='x',
        vocab='second core soft funk',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('+ cassa', k='8... ..6. 8... ....', s='.... 8... .... 8...', h='6.4. 6.4. 6.4. 6.4.'),
            R('rullante in ottavi', k='8... ..6. 8... ....', s='6.3. 3.7. 3.3. 3.7.'),
            R('+ ghost', k='8... ..6. 8... ....', s='6.2. 2.7. 2.2. 2.7.', h='..5. ..5. ..5. ..5.'),
            R('seconda linea', k='8... ..6. ..7. ....', s='6.2. 2.7. 2.26 .2.7'),
            R('pieno', k='8... ..6. ..7. .... | 8... ..6. 8... ..6.', s='7.27 .2.7 2.7. .78. | 6.2. 2.7. 2.26 .2.8'),
        ]),
    'afrobeat': dict(
        grid=4, swing=0.1, swing_unit=16, drummer='luca', meter3='afro68', soft='x',
        vocab='afro funk soft linear prog',
        ladder=[
            R('essenziale', k='8... .... 8... ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.'),
            R('+ campanaccio', k='8... .... ..7. ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.',
              cb='7... 7... 7... 7...'),
            R('+ cassa', k='8... ..6. ..7. ....', s='.... .... .... 7...', h='6.5. 6.5. 6.5. 6.5.', cb='7... 7... 7... 7...'),
            R('+ ghost', k='8... ..6. ..7. ....', s='.2.2 ..7. .2.. 7.2.', h='6.5. 6.5. 6.5. 6.5.', cb='7... 7... 7... 7...'),
            R('sedicesimi', k='8... ...6 ..7. ....', s='.2.2 ..7. .2.. 7.2.', h='6.66 .6.6 6.66 .6.6', cb='7... 7... 7... 7...'),
            R('pieno', k='8... ...6 ..7. .... | 8... ...6 ..7. ..6.', s='.2.2 ..7. .2.. 7.2. | .2.2 ..7. .2.2 7.2.',
              h='6.66 .6.6 6.66 .6.6 | 6.66 .6.6 6.66 .6..', o='.... .... .... .... | .... .... .... ..6.',
              cb='8.7. 7.8. 7.8. 7.7. | 8.7. 7.8. 7.8. 7.7.', sh='5454 5454 5454 5454 | 5454 5454 5454 5454'),
        ]),
    'afrocuban': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='anna', meter3='afro68', soft='x',
        vocab='latin core soft',
        ladder=[
            R('essenziale', k='7... .... 7... ....', x='.... 6... .... 6...', cb='8... 6... 8... 6...'),
            R('campana in ottavi', k='7... .... 7... ....', x='.... 6... .... 6...', b='8.6. 8.6. 8.6. 8.6.'),
            R('+ tumbao', k='7... .... .... ..6.', x='.... 6... .... 6...', b='8.6. 8.6. 8.6. 8.6.', t3='.... ..7. .... ..7.'),
            R('clave', k='7... .... .... ..6.', x='6..6 ..6. ..6. 6...', b='8.6. 8.6. 8.6. 8.6.', t3='.... ..7. .... ..7.',
              p='6... 6... 6... 6...'),
            R('mambo', k='...7 .... ..7. ...7', s='...6 ..2. .2.6 ..2.', b='8.68 .6.6 8.68 .6.6', t3='.... ..7. .... ..7.',
              p='6... 6... 6... 6...'),
            R('songo', k='...7 .... ..7. ...7 | ...7 .... ..7. ..7.', s='.2.6 ..2. .2.6 .2.. | ...6 ..2. .2.6 ..3.',
              b='8.68 .6.6 8.68 .6.6 | 8.68 .6.6 8.68 .6.6', t3='.... ..7. .... ..7. | ..7. ..7. ..7. ..7.',
              p='6... 6... 6... 6... | 6... 6... 6... 6...', tlh='.... .... .... .... | .... .... .... ..8.'),
        ]),
    'bossa': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='anna', meter3='waltz', soft='x',
        vocab='latin soft core',
        ladder=[
            R('essenziale', k='7... .... 7... ....', x='.... 6... .... 6...', h='4.3. 4.3. 4.3. 4.3.'),
            R('+ cassa', k='7... ..5. 7... ..5.', x='.... 6... .... 6...', h='4.3. 4.3. 4.3. 4.3.'),
            R('clave', k='7... ..5. 7... ..5. | 7... ..5. 7... ..5.', x='6... ..6. .... 6... | .... 6... ..6. ....',
              h='4.3. 4.3. 4.3. 4.3. | 4.3. 4.3. 4.3. 4.3.'),
            R('+ pedale', k='7... ..5. 7... ..5. | 7... ..5. 7... ..5.', x='6... ..6. .... 6... | .... 6... ..6. ....',
              h='4.3. 4.3. 4.3. 4.3. | 4.3. 4.3. 4.3. 4.3.', p='.... 5... .... 5... | .... 5... .... 5...'),
            R('bossa vera', k='7..5 7..5 7..5 7..5 | 7..5 7..5 7..5 7..5', x='6..6 ..6. ..6. 6... | ..6. .6.. 6... 6...',
              h='4343 4343 4343 4343 | 4343 4343 4343 4343', p='.... 5... .... 5... | .... 5... .... 5...'),
            R('pieno', k='7..5 7..5 7..5 7..5 | 7..5 7..5 7..5 7..5', x='6..6 ..6. ..6. 6... | ..6. .6.. 6... 6...',
              r='5.4. 5.4. 5.4. 5.4. | 5.4. 5.4. 5.4. 5.4.', s='..1. .1.. .... .1.. | .1.. .... ..1. ....',
              p='.... 5... .... 5... | .... 5... .... 5...'),
        ]),
    'samba': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='luca', meter3='afro68', soft='x',
        vocab='samba latin soft core',
        ladder=[
            R('essenziale', k='7... 8... 7... 8...', x='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.'),
            R('+ pedale', k='7... 8... 7... 8...', x='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.', p='..5. ..5. ..5. ..5.'),
            R('partido', k='7... 8... 7... 8...', x='6... ..6. ..6. 6...', h='5.4. 5.4. 5.4. 5.4.', p='..5. ..5. ..5. ..5.'),
            R('+ ghost', k='7... 8... 7... 8...', x='6... ..6. ..6. 6...', s='.2.. .2.. .2.. .2..', h='5.4. 5.4. 5.4. 5.4.'),
            R('surdo', k='7..5 8..5 7..5 8..5', x='6... ..6. ..6. 6...', s='.2.. .2.. .2.. .2..', h='4343 4343 4343 4343'),
            R('batucada', k='7..5 8..5 7..5 8..5 | 7..5 8..5 7..5 8..5', s='3242 3243 3242 3243 | 3.53 .35. 3.53 .3.6',
              b='7.6. 7.67 .67. 7.6. | 7.6. 7.67 .67. 7.6.', p='..6. ..6. ..6. ..6. | ..6. ..6. ..6. ..6.',
              agh='.... .... .... .... | ..7. ..7. .... ..7.'),
        ]),
    'middleeastern': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='luca', meter3='afro68', soft='x',
        vocab='me soft latin',
        ladder=[
            R('essenziale', k='8... .... 8... ....', x='.... 6... .... 6...', cgl='7... .... 7... ....'),
            R('maqsum', k='8... .... 8... ....', x='..6. ..6. .... 6...', cgl='7... .... 7... ....', cgm='..6. ..6. .... 6...'),
            R('+ tamburello', k='8... .... 8... ....', x='..6. ..6. .... 6...', cgl='7... .... 7... ....', cgm='..6. ..6. .... 6...',
              tb='.... 5... .... 5...'),
            R('+ abbellimenti', k='8... .... 8... ....', x='..6. ..6. .... 6...', cgl='7... .... 7... ....',
              cgm='..6. ..6. ..3. 6..3', tb='.... 5... .... 5...'),
            R('saidi', k='8.7. .... 8... ....', x='..6. .... .... 6...', cgl='7.6. .... 7... ....', cgm='..64 ..6. ..4. 6.44',
              tb='..5. ..5. ..5. ..5.'),
            R('pieno', k='8.7. .... 8... .... | 8... ..8. 8... ....', s='..7. .... .... 7... | ..8. .... .... 8..4',
              cgl='7.6. .... 7... .... | 8... ..7. 8... ....', cgm='..64 ..6. ..4. 6.44 | ..8. .44. .4.. 8.44',
              tb='..5. ..5. ..5. ..5. | ..7. ..7. ..7. ..7.'),
        ]),
    'blues': dict(
        grid=3, swing=0.0, swing_unit=None, drummer='anna', meter3='jazzwaltz', soft='x',
        vocab='tcore tsoft ttoms tpower',
        ladder=[
            R('essenziale', k='7.. ... 7.. ...', s='... 8.. ... 8..', h='6.4 6.4 6.4 6.4'),
            R('+ cassa', k='7.. ..5 7.. ...', s='... 8.. ... 8..', h='6.4 6.4 6.4 6.4'),
            R('variazione', k='7.. ..5 7.. ... | 7.. ..5 7.. ..5', s='... 8.. ... 8.. | ... 8.. ... 8..',
              h='6.4 6.4 6.4 6.4 | 6.4 6.4 6.4 6..', o='... ... ... ... | ... ... ... ..6'),
            R('+ ghost', k='7.. ..5 7.. ...', s='..1 8.. ..1 8.1', h='6.4 6.4 6.4 6.4'),
            R('terzine', k='7.. ..5 7.. ..5', s='..1 8.. ..1 8.1', h='644 644 644 644'),
            R('pieno', k='8.. ..6 8.. ..6 | 8.. ..6 ... ..6', s='.2. 8.2 .2. 8.2 | .2. 8.2 .22 8..',
              h='644 644 644 644 | 644 644 644 6..', o='... ... ... ... | ... ... ... ..6'),
        ]),
    'jazz': dict(
        grid=3, swing=0.0, swing_unit=None, drummer='anna', meter3='jazzwaltz', soft='x',
        vocab='jazz tsoft tcore',
        ladder=[
            R('ride in quarti', r='6.. 6.. 6.. 6..', p='... 5.. ... 5..'),
            R('spang-a-lang', r='6.. 5.4 6.. 5.4', p='... 5.. ... 5..'),
            R('+ cassa piuma', r='6.. 5.4 6.. 5.4', p='... 5.. ... 5..', k='3.. 3.. 3.. 3..'),
            R('+ commento', r='6.. 5.4 6.. 5.4', p='... 5.. ... 5..', k='3.. 3.. 3.. 3..', s='..2 ..4 .2. ..2'),
            R('+ bombe', r='7.. 6.5 7.. 6.5', p='... 6.. ... 6..', k='3.. 3.. 3.6 3..', s='..2 ..4 .2. .5.'),
            R('pieno', r='7.. 6.5 7.. 6.5 | 7.. 6.5 7.. 6.5', p='... 6.. ... 6.. | ... 6.. ... 6..',
              k='3.. 3.. 3.6 3.. | 3.. 3.6 3.. 3..', s='..2 ..4 .2. .5. | .2. ..5 ..2 ..5', b='... ... ... ... | ... ... 7.. ...'),
        ]),
    'gospel': dict(
        grid=3, swing=0.0, swing_unit=None, drummer='luca', meter3='sixeight', soft='x',
        vocab='tcore tsoft ttoms tpower gospel',
        ladder=[
            R('essenziale', k='7.. ... 7.. ...', s='... 8.. ... 8..', h='6.4 6.4 6.4 6.4'),
            R('+ cassa', k='7.. ..5 7.. ...', s='... 8.. ... 8..', h='6.4 6.4 6.4 6.4'),
            R('+ mani', k='7.. ..5 7.. ...', s='... 8.. ... 8..', h='6.4 6.4 6.4 6.4', cl='... 7.. ... 7..'),
            R('+ ghost', k='7.. ..5 7.. ...', s='.1. 8.1 .1. 8.1', h='6.4 6.4 6.4 6.4', cl='... 7.. ... 7..'),
            R('terzine', k='8.. ..6 7.6 ...', s='.1. 8.1 .1. 8.1', h='644 644 644 644', cl='... 7.. ... 7..'),
            R('pieno', k='9.. ..7 8.. ..7 | 9.. ..7 8.7 ..7', s='.3. 9.3 .3. 9.3 | .3. 9.3 .33 9.3',
              h='644 644 644 644 | 644 644 644 6..', o='... ... ... ... | ... ... ... ..7', tb='... 8.. ... 8.. | ... 8.. ... 8..'),
        ]),
}

# Vecchi stili (motore "registrato", tolto): diventano il piu' vicino.
LEGACY_STYLES = {'latin': 'samba', 'highlife': 'afrobeat'}

# ── 3/4 ────────────────────────────────────────────────────────────────────
# Ogni stile in 3/4 suona una di queste famiglie (STYLES[...]['meter3']), con la stessa scala da 6.
WALTZ_FAMILIES = {
    'waltz': dict(grid=4, ladder=[
        R('essenziale', k='8... .... ....', s='.... 7... 7...', h='6.4. 6.4. 6.4.'),
        R('+ cassa', k='8... .... ..6.', s='.... 7... 7...', h='6.4. 6.4. 6.4.'),
        R('variazione', k='8... .... ..6. | 8... ..6. ....', s='.... 7... 7... | .... 7... 7...',
          h='6.4. 6.4. 6.4. | 6.4. 6.4. 6...', o='.... .... .... | .... .... ..5.'),
        R('+ ghost', k='8... .... ..6.', s='.... 7..2 7...', h='6.4. 6.4. 6.4.'),
        R('sedicesimi', k='8... .... ..6.', s='.... 7..2 7...', h='6444 6444 6444'),
        R('pieno', k='8... .... ..6. | 8... ..6. ..6.', s='.... 7..2 7... | ..2. 7..2 7..2',
          h='6444 6444 6444 | 6444 6444 6...', o='.... .... .... | .... .... ..6.'),
    ]),
    'jazzwaltz': dict(grid=3, ladder=[
        R('ride in quarti', r='6.. 6.. 6..', p='... 5.. 5..'),
        R('spang-a-lang', r='6.. 5.4 6..', p='... 5.. 5..'),
        R('+ cassa piuma', r='6.. 5.4 6..', p='... 5.. 5..', k='3.. 3.. 3..'),
        R('+ commento', r='6.. 5.4 6..', p='... 5.. 5..', k='3.. 3.. 3..', s='..2 ... .2.'),
        R('+ bombe', r='7.. 6.5 6.5', p='... 6.. 6..', k='3.. 3.. 3.6', s='... ..5 ...'),
        R('pieno', r='7.. 6.5 6.5 | 7.. 6.5 6.5', p='... 6.. 6.. | ... 6.. 6..', k='3.. 3.. 3.6 | 3.. 3.6 3..',
          s='... ..5 .2. | .2. ... ..5', b='... ... ... | 7.. ... ...'),
    ]),
    'sixeight': dict(grid=4, ladder=[
        R('essenziale', k='8... .... ....', s='.... ..8. ....', h='6.4. 4.4. 4.4.'),
        R('+ cassa', k='8... .... 6...', s='.... ..8. ....', h='6.4. 4.4. 4.4.'),
        R('variazione', k='8... .... 6.5. | 8... .... 6...', s='.... ..8. .... | .... ..8. ....',
          h='6.4. 4.4. 4.4. | 6.4. 4.4. 4...', o='.... .... .... | .... .... ..5.'),
        R('+ ghost', k='8... .... 6...', s='.... ..8. ...2', h='6.4. 4.4. 4.4.'),
        R('sedicesimi', k='8... .... 6.5.', s='.... ..8. ...2', h='6444 4444 4444'),
        R('pieno', k='8... .... 6.5. | 8... ..5. 6...', s='.... ..8. ...2 | ..2. ..8. ..2.',
          h='6444 4444 4444 | 6444 4444 4...', t3='.... .... .... | .... .... ..6.', tf='.... .... .... | .... .... ...7'),
    ]),
    'afro68': dict(grid=4, ladder=[
        R('essenziale', b='8... 6... 6.6. | ..6. ..6. ..6.', k='7... .... .... | 7... .... ....'),
        R('+ cassa', b='8... 6... 6.6. | ..6. ..6. ..6.', k='7... ..5. .... | 7... ..5. ....'),
        R('+ rullante', b='8... 6... 6.6. | ..6. ..6. ..6.', k='7... ..5. .... | 7... ..5. ....', x='.... .... 6... | .... .... 6...'),
        R('+ ghost', b='8... 7... 7.7. | ..7. ..7. ..7.', k='8... ..6. .... | 8... ..6. ....', s='.... .... 7... | ..2. .... 7..2',
          p='..5. ..5. ..5. | ..5. ..5. ..5.'),
        R('+ tom', b='8... 7... 7.7. | ..7. ..7. ..7.', k='8... ..6. .... | 8... ..6. ....', t3='.... ..6. ...6 | .... ..6. .6..',
          s='.... .... 7... | ..2. .... 7...'),
        R('pieno', b='9... 8... 8.8. | ..8. ..8. ..8.', k='9... ..7. ..6. | 9... ..7. ..6.', s='..3. .... 8..3 | ..3. .... 8...',
          t3='.... ..7. .... | .... ..7. ..7.', o='7... .... .... | 7... .... ....'),
    ]),
}
