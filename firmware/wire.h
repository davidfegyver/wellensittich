// welli wire protocol v3. The firmware includes this file; src/welli/phone/wire.py mirrors
// the values, so change both together. All multi-byte fields are little-endian.
#ifndef WIRE_H
#define WIRE_H
#include <stdint.h>

#define WIRE_VERSION 3
#define USB_VID 0x1782
#define USB_PID 0x4d00
#define EP_OUT 0x06
#define EP_IN 0x85

#define IMAGE_ADDR 0x83800000u	// load address = entry (ARM state); stack grows down from here
#define RING_ADDR 0x83900000u	// capture slots and output buffers
#define RING_BYTES 0x00300000u

enum {
	CMD_INFO = 1,	// -> struct info
	CMD_PEEK = 2,	// struct peek -> n_words words
	CMD_POKE = 3,	// u32 addr, then 1..POKE_MAX_WORDS words -> empty reply
	CMD_STREAM = 4,	// -> empty reply, then chunks until any command but CMD_SET
	CMD_SET = 5,	// struct set; no reply. Streaming: applied between two captures. Idle: applied at once
	CMD_STOP = 6,	// -> struct stats (zeros when no stream ran)
};

enum { ST_OK = 0, ST_BAD_ARG = 1, ST_FAULT = 2 };	// ST_FAULT: data abort in PEEK/POKE

#define SAMPLE_RATE 7680000	// halfband of the 15.36 Msps capture
#define SAMPLE_BYTES 4		// a u32, I = [31:16], Q = [15:0], both signed
#define CHUNK_BYTES 0xfe00u	// payload of every chunk: 16256 samples, 2.117 ms
#define PEEK_MAX_WORDS 0x3f00u
#define POKE_MAX_WORDS 64
#define SET_MAX_WORDS 8

// Commands carry no magic: one OUT transfer = struct cmd_hdr + payload.
#define REPLY_MAGIC 0x5052u	// "RP"
#define CHUNK_MAGIC 0x5149u	// "IQ"
#define INFO_MAGIC 0x52445350u	// "PSDR"

struct cmd_hdr {
	uint8_t cmd, rsv;
	uint16_t len;	// payload bytes that follow
};

struct reply_hdr {	// one IN transfer = reply_hdr + payload
	uint16_t magic;
	uint8_t cmd, status;
	uint32_t len;
};

struct chunk_hdr {	// one IN transfer = chunk_hdr + n_bytes payload
	uint16_t magic;
	uint8_t tag;	// +1 (mod 256) each time a CMD_SET was applied; 0 at stream start
	uint8_t rsv;
	uint32_t seq;	// 0, 1, 2 .. per stream
	uint32_t n_bytes;
	uint32_t dropped;	// samples missing between the previous chunk and this one
};

struct info {
	uint32_t magic;
	uint32_t version;
	uint32_t ring_addr, ring_bytes;
	uint32_t cpu_hz;
};

struct peek {
	uint32_t addr, n_words;
};

struct set {
	uint32_t antenna;	// RFFE word for the antenna switch, sent first
	uint32_t n_words;	// 0..SET_MAX_WORDS
	uint32_t words[SET_MAX_WORDS];	// RFSPI channel-0 write words (addr << 16 | data); only n_words are sent
};

struct stats {
	uint32_t chunks;	// sent
	uint32_t dropped;	// samples, sum of chunk_hdr.dropped
	uint32_t sets, bad_sets;	// CMD_SET applied / rejected (bad length)
	uint32_t stalls;	// captures whose sentinel never changed
	uint32_t cyc_per_sample_x16;	// CPU cycles per captured sample spent in the reduce kernel, * 16
};

_Static_assert(sizeof(struct cmd_hdr) == 4, "cmd_hdr");
_Static_assert(sizeof(struct reply_hdr) == 8, "reply_hdr");
_Static_assert(sizeof(struct chunk_hdr) == 16, "chunk_hdr");
_Static_assert(sizeof(struct info) == 20, "info");
_Static_assert(sizeof(struct stats) == 24, "stats");
#endif
