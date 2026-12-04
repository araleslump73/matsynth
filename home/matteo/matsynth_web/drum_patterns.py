"""Il database del batterista: groove, fill e stili, scritti a mano come dati.

Tutto qui e' testo: drum_db.py lo legge, ne ricava le varianti, le intro e i
finali, e lo mette in cache. Nessuna esecuzione registrata: ogni pattern e'
scritto per questo progetto, sui modelli classici di ogni genere.

GROOVE. Ogni groove e' un dict {corsia: stringa}. Una stringa ha un carattere
per passo della griglia dello stile (4 per movimento = sedicesimi, 3 = terzine);
spazi e '|' servono solo a leggere. Lunga una battuta o due (le due battute si
alternano). Caratteri: '.' pausa, '1'..'9' colpo con quella dinamica
(1 = ghost appena sfiorato, 9 = pieno). Una corsia con '_' in fondo (es. 's_')
e' un ornamento: suona solo se la complessita' (e, per il rullante, il gusto del
batterista per le ghost notes) lo chiede.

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
    't1': 48, 't2': 45, 't3': 41, 'tf': 43,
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
# levels: tre liste di groove (piano, medio, forte), ognuna dalla piu' semplice
# alla piu' ricca. meter3: la famiglia da usare in 3/4 (WALTZ_FAMILIES).
# swing: di base (0-1); swing_unit: 16 (sedicesimi) o 8 (crome).
# vocab: le etichette dei fill che il batterista di questo stile usa.

STYLES = {
    'rock': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='sara', meter3='waltz',
        vocab='core toms power linear drop soft push',
        levels=[
            [G(k='8... .... 7... ....', x='.... 6... .... 6...', h='6.4. 5.4. 6.4. 5.4.', k_='.... .... ..4. ....'),
             G(k='8... ..5. 7... ....', x='.... 6... .... 6...', h='6.4. 5.4. 6.4. 5.4.', s_='.... ...2 .... ..2.', k_='.... .... .... ..4.'),
             G(k='8... ..5. 7.5. ....', s='.... 6... .... 6...', h='5.3. 5.3. 5.3. 5.3.', s_='..2. ...2 ..2. ...2', o_='.... .... .... ..5.')],
            [G(k='8... .... 8... ....', s='.... 8... .... 8...', h='7.5. 6.5. 7.5. 6.5.'),
             G(k='8... ..6. 8.7. ....', s='.... 8... .... 8...', h='7.5. 6.5. 7.5. 6.5.', s_='.... ...2 .... ..2.', k_='.... .... .... ..6.'),
             G(k='8... ..6. 8.7. ...5', s='.... 8..2 .2.. 8..2', h='7.5. 6.5. 7.5. 6.5.', o_='.... .... .... ..6.', s_='..2. .... ...2 ....')],
            [G(k='9... .... 9... ....', s='.... 9... .... 9...', r='7.6. 7.6. 7.6. 7.6.', b_='8... .... 8... ....'),
             G(k='9... ..7. 9.8. ....', s='.... 9... .... 9...', o='6.5. 6.5. 6.5. 6.5.', s_='.... .... .... ..3.'),
             G(k='9... ..8. 9.8. ..7.', s='.... 9..3 .... 9.3.', r='8.6. 7.6. 8.6. 7.6.', b_='8... 8... 8... 8...', t3_='.... .... .... ...6', k_='.... .... ...6 ....')],
        ]),
    'hardrock': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='sara', meter3='waltz',
        vocab='core toms power linear push metal',
        levels=[
            [G(k='8... .... 8... ....', s='.... 7... .... 7...', h='6.5. 6.5. 6.5. 6.5.'),
             G(k='8... ..6. 8... ..6.', s='.... 7... .... 7...', h='6.5. 6.5. 6.5. 6.5.', o_='.... .... .... ..6.')],
            [G(k='9... ..7. 9.8. ....', s='.... 9... .... 9...', o='6.5. 6.5. 6.5. 6.5.'),
             G(k='9.8. ..8. 9.8. ..8.', s='.... 9... .... 9...', b='8... 7... 8... 7...', t3_='.... .... .... ..7.')],
            [G(k='9... ..9. 9... ..9.', s='.... 9... .... 9...', c='8... 7... 8... 7...'),
             G(k='9.8. 9.8. 9.8. 9.8.', s='.... 9... .... 9...', c='8... 7... 8... 7...', s_='.... .... .... ..4.')],
        ]),
    'metal': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='sara', meter3='sixeight',
        vocab='power toms metal linear push core',
        levels=[
            [G(k='9... ..9. 9... ..9.', s='.... 9... .... 9...', h='7.6. 7.6. 7.6. 7.6.'),
             G(k='9.9. ..9. 9.9. ..9.', s='.... 9... .... 9...', r='8.6. 8.6. 8.6. 8.6.')],
            [G(k='9.9. 9.9. 9.9. 9.9.', s='.... 9... .... 9...', b='8... 8... 8... 8...'),
             G(k='9... 9... 9... 9...', s='..9. ..9. ..9. ..9.', c='8... 8... 8... 8...')],
            [G(k='9898 9898 9898 9898', s='.... 9... .... 9...', c='8... 8... 8... 8...'),
             G(k='9898 9898 9898 9898', s='.... .... 9... ....', ch='9... 8... 9... 8...')],
        ]),
    'pop': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='waltz',
        vocab='core soft toms dance drop linear',
        levels=[
            [G(k='7... .... 7.5. ....', x='.... 6... .... 6...', h='5.3. 5.3. 5.3. 5.3.', sh_='4343 4343 4343 4343'),
             G(k='7... ..5. 7... ....', s='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.', sh='5353 5353 5353 5353'),
             G(k='7..5 .... 7.5. ....', s='.... 6..1 .... 6...', h='5353 5353 5353 5353', s_='.... .... ..2. ...2')],
            [G(k='8... .... 8... ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.', tb='.... 6... .... 6...'),
             G(k='8... ..6. 8... ....', s='.... 8... .... 8...', h='6464 6464 6464 6464', k_='.... .... ..6. ....'),
             G(k='8..6 ..6. 8.6. ....', s='.... 8..2 .2.. 8..2', h='6.5. 6.5. 6.5. 6.5.', o_='.... ..6. .... ..6.')],
            [G(k='9... .... 9... ....', s='.... 9... .... 9...', cl='.... 7... .... 7...', h='7.6. 7.6. 7.6. 7.6.', tb='..6. ..6. ..6. ..6.'),
             G(k='9... ..7. 9.7. ....', s='.... 9... .... 9...', r='7.6. 7.6. 7.6. 7.6.', b_='7... .... 7... ....'),
             G(k='9... 8... 9... 8...', s='.... 9... .... 9...', o='..7. ..7. ..7. ..7.', h='6... 6... 6... 6...', cl='.... 7... .... 7...')],
        ]),
    'ballad': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='anna', meter3='sixeight',
        vocab='core soft toms',
        levels=[
            [G(k='7... .... ..5. ....', x='.... 5... .... 5...', h='4... 4... 4... 4...'),
             G(k='7... ..4. ..6. ....', x='.... 6... .... 6...', h='4.3. 4.3. 4.3. 4.3.'),
             G(k='7... ..4. ..6. ..4.', x='.... 6... .... 6...', h='4.3. 4.3. 4.3. 4.3.', o_='.... .... .... ..4.')],
            [G(k='8... .... ..7. ....', s='.... 8... .... 8...', h='5.4. 5.4. 5.4. 5.4.'),
             G(k='8... ..5. ..7. ....', s='.... 8... .... 8..2', h='5444 5444 5444 5444'),
             G(k='8... ..5. ..7. ..5.', s='.... 8..1 .... 8..2', h='5.4. 5.4. 5.4. 5.4.', o_='.... .... .... ..5.', s_='..1. .... ..1. ....')],
            [G(k='9... .... ..8. ....', s='.... 9... .... 9...', r='6.5. 6.5. 6.5. 6.5.'),
             G(k='9... ..6. ..8. ....', s='.... 9... .... 9...', r='7.5. 7.5. 7.5. 7.5.', t3_='.... .... .... ..5.'),
             G(k='9... ..7. ..8. ..6.', s='.... 9... .... 9...', o='7.6. 7.6. 7.6. 7.6.', t3_='.... .... .... ...5')],
        ]),
    'funk': dict(
        grid=4, swing=0.1, swing_unit=16, drummer='luca', meter3='sixeight',
        vocab='core funk linear soft drop',
        levels=[
            [G(k='8... ..5. ..6. ....', s='.... 7..2 .2.. 7..2', h='5353 5353 5353 5353'),
             G(k='8..5 .... ..6. .5..', s='.... 7..2 .2.2 7..2', h='5353 5353 5353 5353', o_='.... .... .... ..5.')],
            [G(k='8... ..6. ..7. ....', s='.... 8..2 .2.. 8..2', h='6464 6464 6464 6464', o_='..6. .... .... ....'),
             G(k='8.6. ..6. ..7. .6..', s='.2.. 8..2 .2.2 8..2', h='6464 6.64 6464 6.64', o='.... ..6. .... ..6.'),
             G(k='8..6 ..6. .7.. ..6.', s='.2.2 8..2 .2.. 8.2.', h='6.6. 6.6. 6.6. 6.6.', s_='2... .... 2... ....')],
            [G(k='9... ..7. ..8. ....', s='.... 9..3 .3.. 9..3', h='7575 7575 7575 7575', o_='.... .... .... ..7.'),
             G(k='9.7. ..7. ..8. .7..', s='.3.. 9..3 .3.3 9..3', o='7.6. 7.6. 7.6. 7.6.'),
             G(k='9..7 ..7. .8.. ..7.', s='.3.3 9..3 .3.. 9.3.', b='8.6. 8.6. 8.6. 8.6.', cb_='8... .... 8... ....')],
        ]),
    'soul': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='sixeight',
        vocab='core soft toms funk',
        levels=[
            [G(k='7... ..5. 7... ....', s='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.', tb='.... 6... .... 6...'),
             G(k='7... ..5. 7.5. ....', x='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.', s_='.... ...2 .... ...2')],
            [G(k='8... ..6. 8... ....', s='7... 8... 7... 8...', tb='.... 7... .... 7...', h='6.5. 6.5. 6.5. 6.5.'),
             G(k='8... ..6. 8.6. ....', s='7... 8..2 7... 8..2', tb='.... 7... .... 7...', h='6.5. 6.5. 6.5. 6.5.')],
            [G(k='9... ..7. 9... ..6.', s='8... 9... 8... 9...', tb='..6. 8.6. ..6. 8.6.', h='7.6. 7.6. 7.6. 7.6.'),
             G(k='9... ..7. 9.7. ....', s='.... 9... .... 9...', r='7.6. 7.6. 7.6. 7.6.', tb='.... 8... .... 8...', cl='.... 7... .... 7...')],
        ]),
    'rnb': dict(
        grid=4, swing=0.5, swing_unit=16, drummer='luca', meter3='sixeight',
        vocab='soft linear funk hiphop drop core',
        levels=[
            [G(k='7... .... .5.. ....', x='.... 6... .... 6...', h='4343 4343 4343 4343'),
             G(k='7... ...5 ..6. ....', x='.... 6..1 .... 6.1.', h='4.43 4.43 4.43 4.43')],
            [G(k='8... ...6 ..7. ....', s='.... 8..2 .2.. 8.2.', h='5454 5454 5454 5454'),
             G(k='8..6 .... ..7. ..6.', s='..2. 8..2 .... 8.2.', h='5.54 5.54 5.54 5.54', o_='.... .... .... ..5.')],
            [G(k='9... ...7 ..8. ....', s='.... 9..3 .3.. 9.3.', h='6565 6565 6565 6565', cl='.... 6... .... 6...'),
             G(k='9..7 ...7 ..8. .7..', s='..3. 9..3 .... 9.3.', r='7.6. 7.6. 7.6. 7.6.', cl='.... 6... .... 6...')],
        ]),
    'hiphop': dict(
        grid=4, swing=0.55, swing_unit=16, drummer='luca', meter3='sixeight',
        vocab='hiphop drop soft linear',
        levels=[
            [G(k='8... .... ..7. ....', s='.... 7... .... 7...', h='5.4. 5.4. 5.4. 5.4.'),
             G(k='8... ...6 ..7. ....', s='.... 7... .... 7..2', h='5.4. 5.4. 5.4. 5.4.')],
            [G(k='8... ...7 ..8. ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.', k_='.... .... .... ..6.'),
             G(k='8.7. .... ..8. ...6', s='.... 8... .... 8..3', h='6565 6565 6565 6565')],
            [G(k='9... ...8 ..9. ....', s='.... .... 9... ....', h='6565 6565 6565 6565', cl='.... .... 8... ....'),
             G(k='9..8 .... .9.. ..8.', s='.... .... 9... ....', h='6565 6565 6565 6565', o_='.... ..6. .... ....', cl='.... .... 8... ....')],
        ]),
    'dance': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='waltz',
        vocab='dance drop core',
        levels=[
            [G(k='8... 8... 8... 8...', h='..5. ..5. ..5. ..5.', sh='4343 4343 4343 4343'),
             G(k='8... 8... 8... 8...', cl='.... 6... .... 6...', h='..5. ..5. ..5. ..5.')],
            [G(k='8... 8... 8... 8...', cl='.... 8... .... 8...', o='..7. ..7. ..7. ..7.', h='5.4. 5.4. 5.4. 5.4.'),
             G(k='8... 8... 8... 8...', s='.... 8... .... 8...', o='..7. ..7. ..7. ..7.', h='5454 5454 5454 5454', tb_='.... 6... .... 6...')],
            [G(k='9... 9... 9... 9...', cl='.... 8... .... 8...', s='.... 8... .... 8...', o='..8. ..8. ..8. ..8.', h='6565 6565 6565 6565'),
             G(k='9... 9... 9... 9...', cl='.... 9... .... 9...', o='..8. ..8. ..8. ..8.', r='7.6. 7.6. 7.6. 7.6.', sh='5454 5454 5454 5454')],
        ]),
    'punk': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='sara', meter3='waltz',
        vocab='core power toms push',
        levels=[
            [G(k='8... .... 8... ....', s='.... 8... .... 8...', h='7.6. 7.6. 7.6. 7.6.'),
             G(k='8... ..7. 8... ....', s='.... 8... .... 8...', h='7.6. 7.6. 7.6. 7.6.')],
            [G(k='8... ..8. 8.8. ....', s='.... 9... .... 9...', o='7.7. 7.7. 7.7. 7.7.'),
             G(k='8.8. ..8. 8.8. ....', s='.... 9... .... 9...', r='8.7. 8.7. 8.7. 8.7.')],
            [G(k='9... 9... 9... 9...', s='..9. ..9. ..9. ..9.', c='8... 7... 8... 7...'),
             G(k='9.9. ..9. 9.9. ..9.', s='.... 9... .... 9...', c='8.7. 8.7. 8.7. 8.7.')],
        ]),
    'blues': dict(
        grid=3, swing=0.0, swing_unit=None, drummer='luca', meter3='jazzwaltz',
        vocab='tcore tsoft ttoms tpower',
        levels=[
            [G(k='7.. ... 6.. ...', x='... 6.. ... 6..', h='533 533 533 533'),
             G(k='7.. ..4 6.. ...', s='... 6.. ... 6..', r='5.4 5.4 5.4 5.4', s_='..1 ... ..1 ..2')],
            [G(k='7.. ..5 7.. ..5', s='... 8.. ... 8..', h='7.5 6.5 7.5 6.5'),
             G(k='8.. ..5 ... ..6', s='.2. .2. 8.2 .2.', h='7.5 6.5 7.5 6.5'),
             G(k='7.. ..5 7.. ..5', s='.2. 8.2 .2. 8.2', h='7.5 6.5 7.5 6.5')],
            [G(k='8.. ..6 8.. ..6', s='... 9.. ... 9..', r='8.6 7.6 8.6 7.6'),
             G(k='8.. ..6 8.. ..6', s='... 9.3 ... 9.3', o='7.6 7.6 7.6 7.6'),
             G(k='9.. ..7 9.. ..7', s='..3 9.. ..3 9..', b='8.6 8.6 8.6 8.6')],
        ]),
    'jazz': dict(
        grid=3, swing=0.0, swing_unit=None, drummer='anna', meter3='jazzwaltz',
        vocab='jazz tsoft tcore',
        levels=[
            [G(r='6.. 5.4 6.. 5.4', p='... 5.. ... 5..', k='3.. 3.. 3.. 3..', x_='... ... ... 5..'),
             G(r='6.. 5.4 6.. 5.4', p='... 5.. ... 5..', k='3.. 3.. 3.. 3..', s_='..2 ... .2. ..2')],
            [G(r='7.. 6.5 7.. 6.5', p='... 6.. ... 6..', k='3.. 3.. 3.. 3..', s_='... ..3 ... 4..'),
             G(r='7.. 6.5 7.. 6.5', p='... 6.. ... 6..', k='4.. 3.. 3.. 3..', s='... ... ..4 ...', s_='.3. ..3 ... ..4', k_='... ... ... ..5')],
            [G(r='8.. 7.6 8.. 7.6', p='... 7.. ... 7..', k='4.. 4.. 4.. 4..', s='... ..5 ... ...', s_='..4 ... .5. ..6', k_='... ... ..7 ...'),
             G(b='8.. 7.6 8.. 7.6', p='... 7.. ... 7..', k='4.. 4.. 4.. 4..', s='..5 ... ... .6.', k_='... ..7 ... ...', c_='... ..7 ... ...')],
        ]),
    'gospel': dict(
        grid=3, swing=0.0, swing_unit=None, drummer='luca', meter3='sixeight',
        vocab='tcore tsoft ttoms tpower gospel',
        levels=[
            [G(k='7.. ..5 ... ...', s='... 6.. ... 6..', h='5.4 5.4 5.4 5.4', s_='..1 ..1 ..1 .1.'),
             G(k='7.. ..5 6.. ...', s='.1. 6.1 .1. 6.1', h='5.4 5.4 5.4 5.4')],
            [G(k='8.. ..6 7.. ..6', s='.2. 8.2 .2. 8.2', h='6.5 6.5 6.5 6.5'),
             G(k='8.. ..6 7.6 ...', s='..2 8.2 .2. 8.2', h='6.5 6.5 6.5 6.5', o_='... ... ... ..6')],
            [G(k='9.. ..7 8.. ..7', s='.3. 9.3 .3. 9.3', r='8.6 8.6 8.6 8.6', tb='... 8.. ... 8..'),
             G(k='9.. ..7 8.7 ..7', s='.3. 9.3 .33 9.3', o='7.6 7.6 7.6 7.6', cl='... 7.. ... 7..')],
        ]),
    'country': dict(
        grid=4, swing=0.0, swing_unit=8, drummer='marco', meter3='waltz',
        vocab='core soft toms',
        levels=[
            [G(k='7... .... 7... ....', s='3232 6232 3232 6232'),
             G(k='7... .... 7... ....', x='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.')],
            [G(k='8... .... 8... ....', s='3343 7343 3343 7343'),
             G(k='8... ..5. 8... ....', s='.... 8... .... 8...', h='6.5. 6.5. 6.5. 6.5.', tb_='..5. ..5. ..5. ..5.')],
            [G(k='9... .... 9... ....', s='.... 9... .... 9...', r='7.6. 7.6. 7.6. 7.6.'),
             G(k='9... ..7. 9.7. ....', s='.... 9... .... 9...', o='7.6. 7.6. 7.6. 7.6.')],
        ]),
    'reggae': dict(
        grid=4, swing=0.3, swing_unit=16, drummer='anna', meter3='sixeight',
        vocab='reggae soft drop',
        levels=[
            [G(k='.... .... 8... ....', x='.... .... 8... ....', h='5.4. 5.4. 5.4. 5.4.'),
             G(k='.... .... 8... ....', x='.... .... 8... ....', h='5.4. 5.44 5.4. 5.44', x_='.... .... .... ..4.')],
            [G(k='8... .... 8... ....', s='.... .... 8... ....', h='..6. ..6. ..6. ..6.'),
             G(k='8... .... 8... ....', x='.... .... 8... ....', h='..6. ..6. ..6. ..6.', o_='.... .... .... ..6.')],
            [G(k='8... 8... 8... 8...', s='.... .... 8... ....', h='6.5. 6.5. 6.5. 6.5.'),
             G(k='9... 9... 9... 9...', s='.... .... 9... ...4', o='..7. ..7. ..7. ..7.', h='6... 6... 6... 6...')],
        ]),
    'neworleans': dict(
        grid=4, swing=0.25, swing_unit=16, drummer='luca', meter3='waltz',
        vocab='second core soft funk',
        levels=[
            [G(k='7... .... 6... ..5.', x='.... 6... .... 6...', h='5.4. 5.4. 5.4. 5.4.'),
             G(k='7... ..5. 7... ....', s='5.2. 2.6. 2.25 .2.6')],
            [G(k='8... ..6. 8... ....', s='6.2. 2.7. 2.26 .2.8'),
             G(k='8... ..6. ..7. ....', s='7.27 .2.7 2.7. .78.', h_='..5. ..5. ..5. ..5.')],
            [G(k='9... ..7. 9... ..7.', s='8.38 .3.8 3.8. .89.', c_='8... .... .... ....'),
             G(k='9... ..7. ..8. ..7.', s='8.3. 3.8. 3.38 .3.9', r='7.6. 7.6. 7.6. 7.6.')],
        ]),
    'afrobeat': dict(
        grid=4, swing=0.1, swing_unit=16, drummer='luca', meter3='afro68',
        vocab='afro funk soft linear',
        levels=[
            [G(k='7... .... ..6. ....', h='5.55 .5.5 5.55 .5.5', s_='..1. .1.. ..1. .1..', x='.... .... .... 5...'),
             G(k='7... ...5 ..6. ....', h='5.55 .5.5 5.55 .5.5', s='.... .... .... 6...', s_='..1. .1.. ..1. ....')],
            [G(k='8... ...6 ..7. ....', s='.2.2 ..6. .2.. 7.2.', h='6.6. 6.6. 6.6. 6.6.', o='.... .... .... ..6.'),
             G(k='8... ...6 ..7. ..6.', s='.2.2 ..7. .2.2 7.2.', h='6.66 .6.6 6.66 .6.6', cb_='7... 7... 7... 7...')],
            [G(k='9... ...7 ..8. ....', s='.3.3 ..8. .3.. 9.3.', h='7.77 .7.7 7.77 .7.7', cb='8.7. 7.8. 7.8. 7.7.'),
             G(k='9... ...7 ..8. ..7.', s='.3.3 ..8. .3.3 9.3.', o='7... 7... 7... 7...', h='..6. ..6. ..6. ..6.', sh='5454 5454 5454 5454')],
        ]),
    'afrocuban': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='afro68',
        vocab='latin core soft',
        levels=[
            [G(cb='8... 6... 8... 6...', k='7... .... .... ..6.', x='.... .... .... 6.6.', h_='..4. ..4. ..4. ..4.'),
             G(b='8... 6... 8... 6...', k='7... .... .... ..6.', x='.... .... .... 6.6.', cgh_='.... ..5. .... ..5.')],
            [G(b='8.6. 86.6 8.6. 86.6', k='.... .... ..7. ...7', s='...6 ..2. .2.6 ..2.', t3='.... ..7. .... ..7.', p='6... 6... 6... 6...'),
             G(b='8.68 .6.6 8.68 .6.6', k='...7 .... ..7. ...7', s='.2.6 ..2. .2.6 .2..', t3='.... ..7. .... ..7.', p='6... 6... 6... 6...')],
            [G(cb='8.88 .8.8 .88. 8.8.', k='8... ..7. 8... ..7.', s='.... 8... .... 8...', t3='..6. .... ..6. ....', p='..6. ..6. ..6. ..6.'),
             G(b='8.88 .8.8 .88. 8.8.', k='8... ..7. 8... ..7.', s='...8 ..3. .3.8 ..3.', t3='..7. ..7. ..7. ..7.', tlh_='.... .... .... ..8.')],
        ]),
    'bossa': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='anna', meter3='waltz',
        vocab='latin soft core',
        levels=[
            [G(k='7... ..5. 7... ..5. | 7... ..5. 7... ..5.', x='6... ..6. .... 6... | .... 6... ..6. ....', h='4.3. 4.3. 4.3. 4.3. | 4.3. 4.3. 4.3. 4.3.', p='.... 5... .... 5... | .... 5... .... 5...'),
             G(k='7... ..5. 7... ..5. | 7... ..5. 7... ..5.', x='6... ..6. .... 6... | .... 6... ..6. ....', sh='4343 4343 4343 4343 | 4343 4343 4343 4343', p='.... 5... .... 5... | .... 5... .... 5...')],
            [G(k='8... ..6. 8... ..6. | 8... ..6. 8... ..6.', x='7... ..7. .... 7... | .... 7... ..7. ....', r='5.4. 5.4. 5.4. 5.4. | 5.4. 5.4. 5.4. 5.4.', p='.... 6... .... 6... | .... 6... .... 6...'),
             G(k='8... ..6. 8... ..6. | 8... ..6. 8... ..6.', x='7... ..7. .... 7... | .... 7... ..7. ....', h='5454 5454 5454 5454 | 5454 5454 5454 5454', p='.... 6... .... 6... | .... 6... .... 6...')],
            [G(k='8... ..7. 8... ..7. | 8... ..7. 8... ..7.', s='8... ..8. .... 8... | .... 8... ..8. ....', r='6.5. 6.5. 6.5. 6.5. | 6.5. 6.5. 6.5. 6.5.', p='.... 7... .... 7... | .... 7... .... 7...'),
             G(k='8..6 8..6 8..6 8..6', s='3.32 .3.3 2.33 .3.2', r='7.5. 7.5. 7.5. 7.5.', p='..6. ..6. ..6. ..6.')],
        ]),
    'samba': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='marco', meter3='afro68',
        vocab='samba latin soft core',
        levels=[
            [G(k='6..4 7..4 6..4 7..4', x='6..6 ..6. .6.. 6.6.', sh='5343 5343 5343 5343'),
             G(k='6..4 7..4 6..4 7..4', x='6..6 ..6. .6.. 6.6.', h='4343 4343 4343 4343')],
            [G(k='7..5 8..5 7..5 8..5', s='2.42 .24. 2.42 .2.4', p='..5. ..5. ..5. ..5.', r='6.5. 6.56 .56. 6.5.'),
             G(k='7..5 8..5 7..5 8..5', s='3242 3243 3242 3243', p='..5. ..5. ..5. ..5.', tb_='5454 5454 5454 5454')],
            [G(k='7..5 9..5 7..5 9..5', s='4353 4354 4353 4354', b='7.6. 7.67 .67. 7.6.', p='..6. ..6. ..6. ..6.'),
             G(k='7..5 9..5 7..5 9..5', s='3.53 .35. 3.53 .3.6', b='7.6. 7.67 .67. 7.6.', cb='8... .... ..8. ....', agh_='..7. ..7. .... ..7.')],
        ]),
    'middleeastern': dict(
        grid=4, swing=0.0, swing_unit=16, drummer='anna', meter3='afro68',
        vocab='me soft latin',
        levels=[
            [G(k='8... .... 8... ....', x='..6. ..6. .... 6...', cgl='7... .... 7... ....', cgm='..6. ..6. .... 6...', cgm_='...3 .... ..3. ...3'),
             G(k='8... .... 8... ....', x='..6. ..6. .... 6...', cgl='7... .... 7... ....', cgm='..6. ..6. .... 6...', tb='.... 5... .... 5...')],
            [G(k='8.7. .... 8... ....', x='.... ..7. .... 7...', cgl='7.6. .... 7... ....', cgm='.... ..7. .... 7...', cgm_='...4 4... ..4. ..44', h='5.4. 5.4. 5.4. 5.4.'),
             G(k='8.7. .... 8... ....', s='.... ..7. .... 7...', cgl='7.6. .... 7... ....', cgm='..4. ..7. ..4. 7.4.', tb='..5. ..5. ..5. ..5.')],
            [G(k='9... ..8. 9... ....', s='..8. .... .... 8...', cgl='8... ..7. 8... ....', cgm='..8. .... .... 8...', tb='..7. ..7. ..7. ..7.', r='7.6. 7.6. 7.6. 7.6.'),
             G(k='9... ..8. 9... ....', s='..8. .... .... 8..4', cgl='8... ..7. 8... ....', cgm='..8. .44. .4.. 8.44', tb='..7. ..7. ..7. ..7.', o='7... .... 7... ....')],
        ]),
}

# Vecchi stili (motore "registrato", tolto): diventano il piu' vicino.
LEGACY_STYLES = {'latin': 'samba', 'highlife': 'afrobeat'}

# ── 3/4 ────────────────────────────────────────────────────────────────────
# Ogni stile in 3/4 suona una di queste famiglie (STYLES[...]['meter3']).
WALTZ_FAMILIES = {
    'waltz': dict(grid=4, levels=[
        [G(k='7... .... ....', x='.... 5... 5...', h='5.3. 5.3. 5.3.'),
         G(k='7... .... ..4.', x='.... 6... 6...', h='5.3. 5.3. 5.3.', s_='..1. ...1 ....')],
        [G(k='8... .... ....', s='.... 7... 7...', h='6.4. 6.4. 6.4.'),
         G(k='8... .... ..6.', s='.... 7..2 7...', h='6.4. 6.4. 6.4.', o_='.... .... ..5.')],
        [G(k='9... .... ....', s='.... 8... 8...', r='7.6. 7.6. 7.6.'),
         G(k='9... ..6. ..7.', s='.... 9... 9..3', o='7.6. 7.6. 7.6.')],
    ]),
    'jazzwaltz': dict(grid=3, levels=[
        [G(r='6.. 5.4 5..', p='... 5.. 5..', k='3.. ... ...'),
         G(r='6.. 5.4 5..', p='... 5.. 5..', k='3.. ... ...', s_='..2 ... .2.')],
        [G(r='7.. 6.5 6..', p='... 6.. 6..', k='4.. ... ..3', s_='..3 ... .3.'),
         G(r='7.. 6.5 6.5', p='... 6.. 6..', k='4.. ... ..3', s='... ..4 ...', s_='.3. ... ..3')],
        [G(r='8.. 7.6 7..', p='... 7.. 7..', k='5.. ... ..4', s_='... .4. ..5', k_='... ..6 ...'),
         G(b='8.. 7.6 7.6', p='... 7.. 7..', k='5.. ... ..5', s='..5 ... .5.', c_='8.. ... ...')],
    ]),
    'sixeight': dict(grid=4, levels=[
        [G(k='7... .... ....', x='.... ..6. ....', h='5.3. 3.4. 3.3.'),
         G(k='7... .... ..5.', x='.... ..6. ....', h='5.3. 3.4. 3.3.', s_='.... .... ...1')],
        [G(k='8... .... ..5.', s='.... ..8. ....', h='6.4. 4.5. 4.4.'),
         G(k='8... .... 6.5.', s='.... ..8. ...2', h='6.4. 4.5. 4.4.', o_='.... .... ..5.')],
        [G(k='9... .... 7.7.', s='.... ..9. ....', r='7.5. 5.6. 5.5.'),
         G(k='9... .... 8.7.', s='.... ..9. ..3.', o='7.5. 5.6. 5.5.', t3_='.... .... ...6')],
    ]),
    'afro68': dict(grid=4, levels=[
        [G(b='8... 6... 6.6. | ..6. ..6. ..6.', k='7... ..5. .... | 7... ..5. ....', cgh_='.... .... ..5. | .... .... ..5.'),
         G(b='8... 6... 6.6. | ..6. ..6. ..6.', k='7... ..5. .... | 7... ..5. ....', x='.... .... 6... | .... .... 6...')],
        [G(b='8... 7... 7.7. | ..7. ..7. ..7.', k='8... ..6. .... | 8... ..6. ....', s='.... .... 7... | .... .... 7..2', p='..5. ..5. ..5. | ..5. ..5. ..5.'),
         G(b='8... 7... 7.7. | ..7. ..7. ..7.', k='8... ..6. .... | 8... ..6. ....', t3='.... ..6. ...6 | .... ..6. .6..', s='.... .... 7... | .... .... 7...')],
        [G(b='9... 8... 8.8. | ..8. ..8. ..8.', k='9... ..7. .... | 9... ..7. ....', s='..3. .... 8..3 | ..3. .... 8...', t3='.... ..7. .... | .... ..7. ..7.'),
         G(cb='9... 8... 8.8. | ..8. ..8. ..8.', k='9... ..7. ..6. | 9... ..7. ..6.', s='.... .... 9... | .... .... 9..3', o='7... ..7. .... | 7... ..7. ....')],
    ]),
}
