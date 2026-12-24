// Continuous IQ stream: capture ring -> reduce -> output ring -> USB. Everything is polled from one
// loop, in steps short enough that a finished capture never waits long for the next one to be armed.
#include "capture.h"

#define PIECE 256	// capture words reduced per step
#define OUT_WORDS (CHUNK_BYTES / 4)
_Static_assert(CAPTURE_WORDS % PIECE == 0, "a capture is a whole number of pieces");

struct output {
	uint8_t pad[64 - sizeof(struct chunk_hdr)];	// the header ends a cache line: one DMA sends it and the samples
	struct chunk_hdr hdr;
	uint32_t samples[OUT_WORDS];
};
_Static_assert(sizeof(struct output) == OUTPUT_BYTES, "output ring layout");
#define outputs ((struct output *)RING_ADDR)

struct stats stats;
static uint32_t history[14];		// the halfband filter's memory across pieces and captures
static uint32_t reduced;		// words of the oldest capture that are done
static uint32_t reduce_ticks;		// CPU time spent on it
static uint32_t oldest, finished;	// the finished outputs: outputs[oldest] and the ones after it
static uint32_t seq;
static int sending;

static void stream_init(void) {
	stats = (struct stats){ 0 };
	rf_tag = 0;
	memset(history, 0, sizeof(history));
	reduced = reduce_ticks = oldest = finished = seq = 0;
	sending = 0;
	capture_init();
}

static void finish_output(struct output *out, const struct capture *c) {
	out->hdr = (struct chunk_hdr){
		.magic = CHUNK_MAGIC,
		.tag = c->tag,
		.seq = seq++,
		.n_bytes = CHUNK_BYTES,
		.dropped = c->dropped,
	};
	dc_clean(&out->hdr, sizeof(out->hdr));
	stats.cyc_per_sample_x16 = reduce_ticks * 1024 / CAPTURE_WORDS;	// a tick is 64 cycles
	reduced = reduce_ticks = 0;
	finished++;
	capture_release();
}

// One piece of the oldest capture -> the next free output.
static void reduce_step(void) {
	const struct capture *c = capture_oldest();
	uint32_t i = oldest + finished, start;
	struct output *out;
	uint32_t *from, *to;
	if (!c || finished == OUTPUTS) return;
	out = &outputs[i < OUTPUTS ? i : i - OUTPUTS];
	from = c->words + reduced;
	to = out->samples + reduced / 2;
	start = ticks();

	dc_flush(from, 4 * PIECE);	// the capture DMA wrote it behind the cache
	reduce(from, to, PIECE, history);
	dc_clean(to, 2 * PIECE);	// for the USB DMA
	reduce_ticks += ticks() - start;

	reduced += PIECE;
	if (reduced == CAPTURE_WORDS) finish_output(out, c);
}

static void send_step(void) {
	if (sending && usb_tx_done()) {
		sending = 0;
		stats.chunks++;
		finished--;
		if (++oldest == OUTPUTS) oldest = 0;
	}
	if (!sending && finished) {
		usb_tx_start(&outputs[oldest].hdr, sizeof(struct chunk_hdr) + CHUNK_BYTES);
		sending = 1;
	}
}

int stream_run(void) {
	int set = 0, n;	// length of a CMD_SET that waits in usb_rx_buf; the next packet waits in the controller
	stream_init();
	for (;;) {
		if (!set && (n = usb_rx()) >= 0) {
			if (!is_set(n)) break;
			set = n;
		}
		if (!capture_running()) {
			if (set) set_apply(set);
			set = 0;
			capture_arm();
		}
		reduce_step();
		send_step();
	}
	capture_stop();
	if (sending) {			// the host is reading until the reply
		usb_tx_wait();
		stats.chunks++;
	}
	return n;
}
