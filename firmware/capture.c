// Capture engine -> ring of slots. The engine is one-shot, with no done flag and no interrupt: the last word of a slot
// holds SENTINEL until the capture DMA overwrites it.
#include <stddef.h>
#include "capture.h"

#define SENTINEL 0x7ffe8001u	// a real sample with this value costs one stall
enum { SLOTS = CAPTURE_RING_BYTES / CAPTURE_BYTES };
_Static_assert(SLOTS >= 2 && CAPTURE_BYTES % 64 == 0, "capture ring layout");

static struct capture slots[SLOTS];
static uint32_t oldest, finished;	// the finished captures: slots[oldest] and the ones after it
static struct capture *current;		// what the engine is filling, NULL when it is idle

#define START ((CAPTURE_BYTES >> 6) << 8 | 2)	// engine control word: length in 64-byte units, tap 0, go
static uint32_t pulse_ticks, stall_ticks;
static uint32_t armed_at, finished_at;

static uint32_t samples_per_tick;	// output samples per CPU tick, Q24
static int64_t unaccounted;		// samples the clock says have passed and no chunk accounts for yet, Q24
static int first;

static void wait_ticks(uint32_t n) {
	uint32_t start = ticks();
	while (ticks() - start < n);
}

static uint32_t *sentinel(const struct capture *c) { return c->words + CAPTURE_WORDS - 1; }

void capture_init(void) {
	uint32_t i;
	for (i = 0; i < SLOTS; i++) slots[i].words = (uint32_t *)(CAPTURE_RING_ADDR + i * CAPTURE_BYTES);
	oldest = finished = 0;
	current = NULL;

	pulse_ticks = cpu_hz / 24576000 + 2;	// 10 chips
	stall_ticks = cpu_hz / 8000;		// 8 ms, four capture times
	MEM4(IQCAP) = 0;			// primary antenna path

	samples_per_tick = ((uint64_t)SAMPLE_RATE << 30) / cpu_hz;	// a tick is 64 cycles
	unaccounted = 0;
	first = 1;
}

// Samples lost between the previous capture and the one that finished now. Whatever the clock says went by and no
// chunk holds is lost; the remainder, also a negative one, carries over, so the sum never drifts from real time.
static uint32_t count_dropped(uint32_t now) {
	uint32_t dropped = 0;
	// shortcut: a pause over 275 s (tick counter wrap) is under-counted, keep 64-bit time if hosts stall that long
	if (!first)
		unaccounted += (int64_t)((uint64_t)(now - finished_at) * samples_per_tick)
			- ((int64_t)(CHUNK_BYTES / SAMPLE_BYTES) << 24);
	first = 0;
	if (unaccounted > 0) {
		dropped = unaccounted >> 24;
		unaccounted -= (int64_t)dropped << 24;
	}
	return dropped;
}

int capture_running(void) {
	uint32_t now;
	if (!current) return 0;
	dc_flush(sentinel(current), 4);
	now = ticks();
	if (*(volatile uint32_t *)sentinel(current) != SENTINEL) {
		current->dropped = count_dropped(now);
		stats.dropped += current->dropped;
		finished_at = now;
		finished++;
		current = NULL;
	} else if (now - armed_at > stall_ticks) {	// given up: capture_arm uses the same slot again
		stats.stalls++;
		current = NULL;
	}
	return current != NULL;
}

void capture_arm(void) {
	uint32_t i = oldest + finished;
	if (finished == SLOTS) return;
	current = &slots[i < SLOTS ? i : i - SLOTS];
	current->tag = rf_tag;
	*sentinel(current) = SENTINEL;
	dc_flush(sentinel(current), 4);

	MEM4(IQCAP + 8) = (uint32_t)current->words;
	MEM4(IQCAP + 4) = 1;	// without this reset pulse only the first capture ever completes
	wait_ticks(pulse_ticks);
	MEM4(IQCAP + 4) = 0;
	wait_ticks(pulse_ticks);
	MEM4(IQCAP + 4) = START;
	armed_at = ticks();
}

const struct capture *capture_oldest(void) { return finished ? &slots[oldest] : NULL; }

void capture_release(void) {
	finished--;
	if (++oldest == SLOTS) oldest = 0;
}

void capture_stop(void) { MEM4(IQCAP + 4) &= ~2u; }
