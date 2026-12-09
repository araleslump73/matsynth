/* bench - quanto costa il suono di setBfree, senza JACK: suona un organo pieno (9 note su tre tastiere, drawbar
 * tutti fuori, overdrive, percussione, Leslie veloce, volume che si muove) e misura il tempo di CPU.
 * Serve a scegliere le opzioni di compilazione (build.sh) e a confrontare l'uscita tra le versioni.
 *
 *   bench [secondi=60] [file.cfg] [uscita.raw]       uscita: float stereo interlacciati, 48 kHz
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "global_inst.h"
#include "main.h"
#include "master_volume.h"
#include "midi.h"
#include "overdrive.h"
#include "program.h"
#include "reverb.h"
#include "state.h"
#include "tonegen.h"
#include "vibrato.h"
#include "whirl.h"

double SampleRateD = 48000.0;
int mainConfig (ConfigContext* cfg) { (void)cfg; return 0; }
static const ConfigDoc doc[] = { { NULL } };
const ConfigDoc* mainDoc () { return doc; }

static master_volume_t vol = MASTER_VOLUME_INIT;
static void set_vol (void* d, unsigned char u) { (void)d; master_volume_set (&vol, u); }

static void midi (b_instance* inst, int a, int b, int c) {
	uint8_t m[3] = { (uint8_t)a, (uint8_t)b, (uint8_t)c };
	parse_raw_midi_data (inst, m, 3);
}

static double cpu_now (void) {
	struct timespec t;
	clock_gettime (CLOCK_PROCESS_CPUTIME_ID, &t);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

int main (int argc, char** argv) {
	double seconds = argc > 1 ? atof (argv[1]) : 60;
	FILE* out = argc > 3 ? fopen (argv[3], "wb") : NULL;
	static b_instance inst;
	inst.state = allocRunningConfig ();
	inst.progs = allocProgs ();
	inst.reverb = allocReverb ();
	inst.whirl = allocWhirl ();
	inst.midicfg = allocMidiCfg (inst.state);
	inst.synth = allocTonegen ();
	inst.preamp = allocPreamp ();
	initControllerTable (inst.midicfg);
	midiPrimeControllerMapping (inst.midicfg);
	if (argc > 2 && argv[2][0])
		parseConfigurationFile (&inst, argv[2]);
	initToneGenerator (inst.synth, inst.midicfg);
	initVibrato (inst.synth, inst.midicfg);
	initPreamp (inst.preamp, inst.midicfg);
	initReverb (inst.reverb, inst.midicfg, SampleRateD);
	initWhirl (inst.whirl, inst.midicfg, SampleRateD);
	useMIDIControlFunction (inst.midicfg, "master.volume", set_vol, NULL);
	initRunningConfig (inst.state, inst.midicfg);
	initMidiTables (inst.midicfg);

	for (int ch = 0; ch < 3; ch++)
		for (int cc = 70; cc < 79; cc++) midi (&inst, 0xB0 | ch, cc, 0);   /* drawbar tutti fuori */
	midi (&inst, 0xB0, 65, 127);                                         /* overdrive */
	midi (&inst, 0xB0, 80, 127);                                         /* percussione */
	midi (&inst, 0xB0, 1, 127);                                          /* Leslie veloce */
	midi (&inst, 0xB0, 11, 127);
	static const int notes[][2] = { { 0, 60 }, { 0, 64 }, { 0, 67 }, { 0, 71 }, { 0, 74 }, { 0, 79 },
	                                { 1, 48 }, { 1, 55 }, { 2, 36 } };
	for (unsigned i = 0; i < sizeof notes / sizeof notes[0]; i++) midi (&inst, 0x90 | notes[i][0], notes[i][1], 100);

	static float a[BUFFER_SIZE_SAMPLES], b[BUFFER_SIZE_SAMPLES], c[BUFFER_SIZE_SAMPLES];
	static float l[BUFFER_SIZE_SAMPLES], r[BUFFER_SIZE_SAMPLES], lr[2 * BUFFER_SIZE_SAMPLES];
	long blocks = (long)(seconds * SampleRateD / BUFFER_SIZE_SAMPLES);
	double energy = 0, t0 = cpu_now ();
	for (long k = 0; k < blocks; k++) {
		if (k % 375 == 0) midi (&inst, 0xB0, 7, (int)(127 - (k / 375) % 3 * 20));   /* ogni secondo: 127 107 87 */
		oscGenerateFragment (inst.synth, a, BUFFER_SIZE_SAMPLES);
		preamp (inst.preamp, a, b, BUFFER_SIZE_SAMPLES);
		reverb (inst.reverb, b, c, BUFFER_SIZE_SAMPLES);
		whirlProc (inst.whirl, c, l, r, BUFFER_SIZE_SAMPLES);
		master_volume_run (&vol, l, r, BUFFER_SIZE_SAMPLES);
		for (int i = 0; i < BUFFER_SIZE_SAMPLES; i++) energy += (double)l[i] * l[i] + (double)r[i] * r[i];
		if (out) {
			for (int i = 0; i < BUFFER_SIZE_SAMPLES; i++) { lr[2 * i] = l[i]; lr[2 * i + 1] = r[i]; }
			fwrite (lr, sizeof lr, 1, out);
		}
	}
	double cpu = cpu_now () - t0, audio = blocks * BUFFER_SIZE_SAMPLES / SampleRateD;
	printf ("%.3f s di CPU per %.1f s di audio = %.2f%% di un core; energia %.6g\n", cpu, audio, 100 * cpu / audio, energy);
	if (out) fclose (out);
	return 0;
}
