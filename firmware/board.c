// What has to change once Mocor no longer runs: watchdogs, USB identity, address map. Clocks, DRAM, power
// domains, the transceiver and its sample link stay exactly as Mocor left them.
#include "fw.h"

uint32_t cpu_hz;
static uint32_t ttb[4096] __attribute__((aligned(16384)));

// GCC also calls it for zero-initialised aggregates, freestanding or not.
void *memset(void *p, int c, size_t n) {
	volatile uint8_t *b = p;	// volatile, or GCC turns the loop into a call to memset
	while (n--) *b++ = c;
	return p;
}

static uint32_t ms(void) { return MEM4(MS_TIMER); }

static void wait_ms(uint32_t n) {
	uint32_t t = ms();
	while (ms() - t < n);
}

uint32_t ticks(void) {
	uint32_t v;
	__asm__ volatile("mrc p15, 0, %0, c9, c13, 0" : "=r"(v));	// PMCCNTR
	return v;
}

void dc_clean(const void *p, uint32_t n) {
	uint32_t a = (uint32_t)p & ~63u, end = (uint32_t)p + n;
	for (; a < end; a += 64) __asm__ volatile("mcr p15, 0, %0, c7, c10, 1" :: "r"(a) : "memory");	// DCCMVAC
	__asm__ volatile("dsb" ::: "memory");
}

void dc_flush(const void *p, uint32_t n) {
	uint32_t a = (uint32_t)p & ~63u, end = (uint32_t)p + n;
	for (; a < end; a += 64) __asm__ volatile("mcr p15, 0, %0, c7, c14, 1" :: "r"(a) : "memory");	// DCCIMVAC
	__asm__ volatile("dsb" ::: "memory");
}

static void pmic_write(uint32_t reg, uint32_t v) {
	uint32_t t = ms();
	while (MEM4(ADI + 0x30) & 0x800 && ms() - t < 4);
	MEM4(reg) = v;
}

// Mocor fed both watchdogs from its timer tasks; nobody does any more.
static void watchdogs_off(void) {
	uint32_t v, t;
	if (MEM4(AON_EB0) & 0x100) {	// unclocked, the block would hang the bus
		MEM4(AP_WDG + 0x20) = 0xe551;
		MEM4(AP_WDG + 0x08) &= ~0xbu;
		MEM4(AP_WDG + 0x20) = 0xffff1aae;
	}
	pmic_write(PMIC_WDG + 0x20, 0xe551);
	MEM4(ADI + 0x28) = PMIC_WDG + 0x08;
	for (t = ms(); (v = MEM4(ADI + 0x2c)) >> 31 && ms() - t < 4;);
	if (!(v >> 31)) pmic_write(PMIC_WDG + 0x08, v & 0xffff & ~2u);
	pmic_write(PMIC_WDG + 0x20, 0x1aae);
}

// Identity map in 1 MiB sections: DRAM cached write-back, everything else strongly ordered and never executed.
// entry.S left every cache empty and the TLB invalid.
static void mmu_on(void) {
	uint32_t i, r;
	for (i = 0; i < 4096; i++) ttb[i] = i << 20 | (i >= 0x800 && i < 0x840 ? 0x1c0e : 0xc12);
	__asm__ volatile(
		"mcr p15, 0, %0, c2, c0, 2\n\t"		// TTBCR = 0: TTBR0 covers everything
		"mcr p15, 0, %1, c2, c0, 0\n\t"		// TTBR0
		"mcr p15, 0, %2, c3, c0, 0\n\t"		// DACR: every domain client
		"isb" :: "r"(0), "r"(ttb), "r"(0x55555555) : "memory");
	__asm__ volatile("mrc p15, 0, %0, c1, c0, 0" : "=r"(r));
	r |= 0x1805;					// SCTLR.I, Z, C, M
	__asm__ volatile("mcr p15, 0, %0, c1, c0, 0\n\tisb" :: "r"(r) : "memory");
}

void board_init(void) {
	uint32_t t, c;
	watchdogs_off();
	MEM1(USB + 1) &= ~0x40;			// POWER.SoftConn off: the host drops the Mocor device
	MEM4(AHB_RST) |= 0x70;
	wait_ms(10);
	MEM4(AHB_RST) &= ~0x70u;
	MEM4(USB_RX_CH + 8) |= 0x14000000;	// OUT DMA status left over from Mocor
	mmu_on();
	__asm__ volatile("mcr p15, 0, %0, c9, c12, 0" :: "r"(0xd));		// PMCR: enable, reset, cycle counter / 64
	__asm__ volatile("mcr p15, 0, %0, c9, c12, 1" :: "r"(1u << 31));	// PMCNTENSET: cycle counter
	// Stay off the bus long enough for the host to see the detach, and time the CPU clock against it.
	for (t = ms(); ms() == t;);
	c = ticks();
	for (t = ms(); ms() - t < 512;);
	cpu_hz = (ticks() - c) * 125;		// ticks * 64 / 0.512 s
	MEM1(USB + 1) = 0x60;			// SoftConn | HSEnab: usb.c answers the enumeration
	MEM1(USB + 0x0b) = 0xff;		// INTRUSBE, as the boot ROM and Mocor set it
}
