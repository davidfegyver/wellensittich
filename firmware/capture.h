// The capture side of a stream (capture.c): the engine fills slots of a ring, the reducer empties them in order.
#ifndef CAPTURE_H
#define CAPTURE_H
#include "fw.h"

#define CAPTURE_BYTES (2 * CHUNK_BYTES)	// the reduction turns one capture into one chunk
#define CAPTURE_WORDS (CAPTURE_BYTES / 4)

struct capture {
	uint32_t *words;
	uint8_t tag;		// the setting these samples were taken with
	uint32_t dropped;	// samples missing in front of this capture
};

void capture_init(void);
int capture_running(void);	// is the engine busy? Files the capture when it has just finished
void capture_arm(void);		// start the next one, if a slot is free
const struct capture *capture_oldest(void);	// the oldest finished capture, or NULL
void capture_release(void);	// done with that one, its slot is free again
void capture_stop(void);
#endif
