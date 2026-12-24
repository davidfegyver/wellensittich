// Every hardware block the stub touches.
#ifndef HW_H
#define HW_H
#include "wire.h"

#define MEM1(a) (*(volatile uint8_t *)(a))
#define MEM2(a) (*(volatile uint16_t *)(a))
#define MEM4(a) (*(volatile uint32_t *)(a))

// USB controller; the rest of its register layout is in usb.c
#define USB 0x20200000u
#define USB_TX_CH (0x20201be0u + 32 * (EP_IN & 15))	// DMA channel of the bulk IN endpoint
#define USB_RX_CH (0x20201be0u + 32 * (15 + (EP_OUT & 15)))
#define AHB_RST 0x20e00004u	// bits 6:4: USB controller

// Watchdogs, PMIC bus, time
#define AON_EB0 0x402e0004u	// bit 8: clock of the AP watchdog
#define AP_WDG 0x40310000u	// +0x08 control, +0x20 lock
#define ADI 0x40600000u		// bus to the PMIC: +0x28 read command, +0x2c read data (bit 31 busy), +0x30 bit 11 write FIFO full
#define PMIC_WDG 0x40608040u	// +0x08 control (bit 1 = counting), +0x20 lock
#define MS_TIMER 0x4023000cu	// free running, 1 kHz

// Receiver. PMU: power state of a domain in bits 4:0, 0 = on; an access to a block of a domain that is off hangs the bus.
#define PMU_WCDMA 0x402b00c0u	// the domain of IQCAP
#define PMU_MODEM 0x402b00c4u	// the domain of RFSPI
#define IQCAP 0xe0760000u	// capture engine: +0 antenna path (0 primary, 2 diversity), +4 control, +8 destination
#define RFSPI_WR0 0xd15c2050u	// transceiver SPI master, channel 0, immediate write
#define GPTA 0xe0010000u	// WCDMA event engine: +0x04 start timers (bit n = timer n)
#define GPTA_TIMER(n) (GPTA + 0x4000 + 8 * (n))	// two words: which action, when
#define GPTA_ACTION(n) (GPTA + 0x8000 + 8 * (n))	// two words: kind, data
#endif
