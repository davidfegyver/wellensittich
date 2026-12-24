// Command loop: one OUT transfer is one command, one IN transfer its reply.
#include "fw.h"

static struct {
	struct reply_hdr hdr;
	union {
		struct info info;
		struct stats stats;
		uint32_t words[PEEK_MAX_WORDS];
	};
} reply __attribute__((aligned(64)));

// Each command returns its status and, when it has any, sets the length of its reply payload.
static uint32_t cmd_info(uint32_t *reply_len) {
	reply.info = (struct info){
		.magic = INFO_MAGIC,
		.version = WIRE_VERSION,
		.ring_addr = RING_ADDR,
		.ring_bytes = RING_BYTES,
		.cpu_hz = cpu_hz,
	};
	*reply_len = sizeof(reply.info);
	return ST_OK;
}

static uint32_t cmd_peek(const struct peek *p, uint32_t len, uint32_t *reply_len) {
	uint32_t status;
	if (len != sizeof(*p) || p->addr & 3 || p->n_words > PEEK_MAX_WORDS) return ST_BAD_ARG;
	dc_flush((void *)p->addr, 4 * p->n_words);	// a DMA may have written there behind the cache
	status = copy32(reply.words, (void *)p->addr, p->n_words);
	if (status == ST_OK) *reply_len = 4 * p->n_words;
	return status;
}

static uint32_t cmd_poke(const uint32_t *arg, uint32_t len) {	// address, words
	uint32_t status;
	if (len < 8 || len & 3 || len > 4 + 4 * POKE_MAX_WORDS || arg[0] & 3) return ST_BAD_ARG;
	status = copy32((void *)arg[0], arg + 1, len / 4 - 1);
	dc_flush((void *)arg[0], len - 4);	// in DRAM before the reply, for a DMA to read or overwrite
	return status;
}

static uint32_t check_stream(uint32_t len) {
	if (len) return ST_BAD_ARG;
	return is_powered(PMU_WCDMA) ? ST_OK : ST_FAULT;	// off, the capture engine would hang the bus
}

static uint32_t cmd_stop(uint32_t *reply_len) {
	reply.stats = stats;
	*reply_len = sizeof(reply.stats);
	return ST_OK;
}

void main(void) {
	const struct cmd_hdr *h = (const void *)usb_rx_buf;
	const void *arg = h + 1;
	int n = -1;	// length of the command in usb_rx_buf, -1 for none

	board_init();
	for (;;) {
		uint32_t status = ST_BAD_ARG, len = 0;
		while (n < 0) n = usb_rx();
		if (is_set(n)) {	// never answered, not even when malformed
			set_apply(n);
			n = -1;
			continue;
		}
		if (n >= 4 && h->len == n - 4) {
			switch (h->cmd) {
			case CMD_INFO: status = cmd_info(&len); break;
			case CMD_PEEK: status = cmd_peek(arg, h->len, &len); break;
			case CMD_POKE: status = cmd_poke(arg, h->len); break;
			case CMD_STREAM: status = check_stream(h->len); break;
			case CMD_STOP: status = cmd_stop(&len); break;
			}
		}
		reply.hdr = (struct reply_hdr){ REPLY_MAGIC, n ? h->cmd : 0, status, len };
		usb_tx(&reply, sizeof(reply.hdr) + len);
		if (h->cmd == CMD_STREAM && status == ST_OK) n = stream_run();	// ends with the next command
		else n = -1;
	}
}
