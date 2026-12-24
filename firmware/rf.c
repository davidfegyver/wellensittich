// CMD_SET: antenna switch and transceiver register writes. The caller makes sure that no capture runs.
#include "fw.h"

uint8_t rf_tag;

static int is_valid(const struct cmd_hdr *h, const struct set *s, int n) {
	return n >= 12 && h->len == n - 4 && s->n_words <= SET_MAX_WORDS && n == (int)(12 + 4 * s->n_words);
}

// The antenna switch listens on the RFFE bus, which only the event engine can reach. As Mocor sends one action at once:
// action 40, fired by timer 15.
static void antenna_write(uint32_t word) {
	MEM4(GPTA_TIMER(15)) = 0x001d0028;
	MEM4(GPTA_TIMER(15) + 4) = 0x00ffffff;
	MEM4(GPTA_ACTION(40)) = 0x02000000;	// kind 2: an RFFE word
	MEM4(GPTA_ACTION(40) + 4) = word;
	MEM4(GPTA + 4) = 1u << 15;
}

static void rf_write(uint32_t word) {
	uint32_t i;
	MEM4(RFSPI_WR0) = word;
	for (i = 0; i < 1000; i++) (void)MEM4(PMU_MODEM);	// Mocor's wait for the SPI shift; no busy flag is known
}

void set_apply(int n) {
	const struct cmd_hdr *h = (const void *)usb_rx_buf;
	const struct set *s = (const void *)(h + 1);
	uint32_t i;
	if (!is_valid(h, s, n) || !is_powered(PMU_MODEM) || !is_powered(PMU_WCDMA)) {
		stats.bad_sets++;
		return;
	}
	antenna_write(s->antenna);
	for (i = 0; i < s->n_words; i++) rf_write(s->words[i]);
	rf_tag++;
	stats.sets++;
}
