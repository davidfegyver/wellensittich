// USB device controller (Mentor-style core with a linked-list DMA), polled: EP0 enumeration, bulk OUT and IN
// by one-node DMA lists. High speed only.
#include "fw.h"

#define TXR (USB + 0x100 + 0x10 * (EP_IN & 15))		// bulk IN:  +0 TXMAXP, +2 TXCSRL, +3 TXCSRH
#define RXR (USB + 0x100 + 0x10 * (EP_OUT & 15))	// bulk OUT: +4 RXMAXP, +6 RXCSRL, +7 RXCSRH
#define INTRTX MEM2(USB + 0x02)	// bit 0: EP0 event; cleared by the read
#define INDEX MEM1(USB + 0x0e)
#define CSR0 MEM1(USB + 0x12)	// with INDEX 0
#define FIFO0 MEM1(USB + 0x20)
// DMA channel: +0x04 bit 0 start, +0x08 enables (low) and status (bit 18 list done; cleared through bit 26, and
// 28 on OUT), +0x10 [31:16] bytes left of the node, +0x14 list address
struct node {
	const void *buf;
	uint16_t blk, len;	// blk 0x20 and flags 5 as the boot ROM driver sets them; len is why a message is < 64 KiB
	uint32_t flags;
};

static const uint8_t dev_desc[] = {
	18, 1, 0x00, 0x02, 0, 0, 0, 64, USB_VID & 255, USB_VID >> 8, USB_PID & 255, USB_PID >> 8, 0x00, 0x01, 0, 0, 0, 1,
};
static const uint8_t cfg_desc[] = {
	9, 2, 32, 0, 1, 1, 0, 0xc0, 50,
	9, 4, 0, 0, 2, 0xff, 0, 0, 0,
	7, 5, EP_IN, 2, 0x00, 0x02, 0,
	7, 5, EP_OUT, 2, 0x00, 0x02, 0,
};

uint8_t usb_rx_buf[512] __attribute__((aligned(64)));	// whole cache lines: the OUT DMA writes behind the cache
// 16-byte aligned like the boot ROM driver's nodes: with rx_node at ...4c the OUT DMA swallowed every packet and
// never reported one (first live run).
static const struct node rx_node __attribute__((aligned(16))) = { usb_rx_buf, 0x20, sizeof(usb_rx_buf), 5 };
static struct node tx_node __attribute__((aligned(16)));
static uint8_t rx_idle;	// the OUT DMA has to be started: endpoints just configured, or the last transfer was handed out

static void ep_setup(void) {
	INDEX = EP_IN & 15;
	MEM2(USB + 0x06) = 1 | 1 << (EP_IN & 15);	// INTRTXE
	MEM2(USB + 0x08) = 1 << (EP_OUT & 15);		// INTRRXE
	MEM1(USB + 0x62) = 0x17;			// TXFIFOSZ: 1024 bytes, double buffered
	MEM2(USB + 0x64) = 0x108;			// TXFIFOADD
	MEM2(TXR + 0) = 512;
	MEM1(TXR + 2) = 0x48;				// ClrDataTog | FlushFIFO
	MEM1(TXR + 3) = 0x20;				// Mode = TX
	MEM1(TXR + 3) |= 0x94;				// AutoSet | DMAReqEnab | DMAReqMode
	INDEX = EP_OUT & 15;
	MEM1(USB + 0x63) = 0x17;			// RXFIFOSZ
	MEM2(USB + 0x66) = 8;				// RXFIFOADD: behind the 64 bytes of EP0
	MEM2(RXR + 4) = 512;
	MEM1(RXR + 6) = 0x90;				// ClrDataTog | FlushFIFO
	MEM1(RXR + 7) |= 0xa8;				// AutoClear | DMAReqEnab | DMAReqMode
}

static void ep0(void) {
	static const uint8_t status[2];
	const uint8_t *d;
	uint8_t rq[8];
	uint32_t i, n;
	if (!(INTRTX & 1)) return;
	INDEX = 0;
	if (CSR0 & 4) CSR0 = 0;			// SentStall
	if (!(CSR0 & 1)) return;		// no SETUP packet
	for (i = 0; i < 8; i++) rq[i] = FIFO0;
	if (!(rq[0] & 0x80)) {			// no data stage: accept, also the CDC SET_CONTROL_LINE_STATE of older hosts
		CSR0 |= 0x48;			// ServicedRxPktRdy | DataEnd
		while (!(INTRTX & 1));		// status stage done
		if (rq[0] == 0 && rq[1] == 5) MEM1(USB) = rq[2];			// SET_ADDRESS
		if (rq[0] == 0 && rq[1] == 9 && rq[2]) ep_setup(), rx_idle = 1;	// SET_CONFIGURATION
		return;
	}
	if (rq[0] == 0x80 && rq[1] == 6 && rq[3] == 1) d = dev_desc, n = sizeof(dev_desc);
	else if (rq[0] == 0x80 && rq[1] == 6 && rq[3] == 2) d = cfg_desc, n = sizeof(cfg_desc);
	else if (!(rq[0] & 0x60) && rq[1] == 0) d = status, n = sizeof(status);	// GET_STATUS
	else {					// strings, qualifier
		CSR0 |= 0x60;			// ServicedRxPktRdy | SendStall
		return;
	}
	if (!rq[7] && n > rq[6]) n = rq[6];	// wLength
	CSR0 |= 0x40;
	for (i = 0; i < n; i++) FIFO0 = d[i];
	CSR0 |= 0x0a;				// TxPktRdy | DataEnd
}

int usb_rx(void) {
	uint32_t st;
	ep0();
	if (rx_idle) {
		rx_idle = 0;
		MEM4(USB_RX_CH + 0x08) |= 0x14;
		MEM4(USB_RX_CH + 0x14) = (uint32_t)&rx_node;
		MEM4(USB_RX_CH + 0x04) |= 1;
	}
	st = MEM4(USB_RX_CH + 0x08);
	if (!(st & 1 << 18)) return -1;
	MEM4(USB_RX_CH + 0x08) = st | 0x14000000;
	dc_flush(usb_rx_buf, sizeof(usb_rx_buf));
	rx_idle = 1;	// started again by the next call, when the caller is done with the buffer
	return sizeof(usb_rx_buf) - (MEM4(USB_RX_CH + 0x10) >> 16);
}

void usb_tx_start(const void *p, uint32_t n) {
	tx_node = (struct node){ p, 0x20, n, 5 };
	dc_clean(&tx_node, sizeof(tx_node));
	MEM4(USB_TX_CH + 0x08) |= 4;
	MEM4(USB_TX_CH + 0x14) = (uint32_t)&tx_node;
	MEM4(USB_TX_CH + 0x04) |= 1;
}

int usb_tx_done(void) {
	uint32_t st = MEM4(USB_TX_CH + 0x08);
	if (!(st & 1 << 18)) return 0;
	MEM4(USB_TX_CH + 0x08) = st | 1 << 26;
	return 1;
}

void usb_tx_wait(void) {
	while (!usb_tx_done()) ep0();	// a host that reopens the device still gets its control requests answered
}

void usb_tx(const void *p, uint32_t n) {
	dc_clean(p, n);
	usb_tx_start(p, n);
	usb_tx_wait();
}
