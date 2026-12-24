// Internal interfaces of the stub.
#ifndef FW_H
#define FW_H
#include <stddef.h>
#include "hw.h"

// entry.S: n 32-bit loads and stores in order; ST_FAULT when one of them takes a data abort
uint32_t copy32(uint32_t *dst, const uint32_t *src, uint32_t n);

// board.c
extern uint32_t cpu_hz;
void *memset(void *p, int c, size_t n);
void board_init(void);
uint32_t ticks(void);	// CPU clock / 64
void dc_clean(const void *p, uint32_t n);	// write the cache lines back: before a DMA reads the memory
void dc_flush(const void *p, uint32_t n);	// and drop them: before the CPU reads what a DMA wrote

// usb.c
extern uint8_t usb_rx_buf[512];
int usb_rx(void);	// length of a new OUT transfer in usb_rx_buf (valid until the next call), or -1
void usb_tx_start(const void *p, uint32_t n);	// the caller has cleaned the data
int usb_tx_done(void);
void usb_tx_wait(void);
void usb_tx(const void *p, uint32_t n);

// rf.c
extern uint8_t rf_tag;		// settings applied in this stream
void set_apply(int n);		// the CMD_SET of n bytes in usb_rx_buf

// stream.c
extern struct stats stats;
int stream_run(void);		// returns the length of the OUT transfer that ended the stream

// reduce.c: n capture words (even) -> n / 2 output words
void reduce(const uint32_t *in, uint32_t *out, uint32_t n, uint32_t hist[14]);	// n >= 14

// The memory between RING_ADDR and its end: finished chunks for the USB DMA first, then the captures.
enum { OUTPUTS = 4, OUTPUT_BYTES = 64 + CHUNK_BYTES };
#define CAPTURE_RING_ADDR (RING_ADDR + OUTPUTS * OUTPUT_BYTES)
#define CAPTURE_RING_BYTES (RING_BYTES - OUTPUTS * OUTPUT_BYTES)

static inline int is_powered(uint32_t pmu_reg) { return !(MEM4(pmu_reg) & 0x1f); }
static inline int is_set(int n) { return n > 0 && usb_rx_buf[0] == CMD_SET; }
#endif
