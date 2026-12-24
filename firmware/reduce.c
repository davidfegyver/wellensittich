// Halves the rate of the 15.36 Msps capture (words: I = [31:16], Q = [15:0]). One body for the phone and for the
// host test; only the four primitives differ: ARMv6 SIMD there, plain C here.
#include "fw.h"

#ifdef __arm__
#include <arm_acle.h>
#pragma GCC optimize("O2")	// the image is -Os; this loop is the CPU budget
#define hadd __shadd16
#define mla_hi __smlatb
#define mla_lo __smlabb
#define ssat __ssat
#else
static int32_t hadd(int32_t a, int32_t b) {	// both halves at once: (a + b) >> 1
	return (int32_t)((uint32_t)(((a >> 16) + (b >> 16)) >> 1) << 16 | (uint16_t)(((int16_t)a + (int16_t)b) >> 1));
}
static int32_t mla_hi(int32_t p, int32_t t, int32_t acc) { return acc + (p >> 16) * (int16_t)t; }
static int32_t mla_lo(int32_t p, int32_t t, int32_t acc) { return acc + (int16_t)p * (int16_t)t; }
static int32_t ssat(int32_t x, int bits) {
	int32_t max = (1 << (bits - 1)) - 1;
	return x > max ? max : x < ~max ? ~max : x;
}
#endif

// 15-tap halfband, y[j] from x[2j .. 2j+14]: centre 1/2, Q15 taps on the halved sum of the two samples at
// +-1, +-3, +-5, +-7. Flat to 0.15 fs, 48 dB down from 0.35 fs. The accumulator cannot overflow.
#define TAP(o, t) p = hadd((int32_t)x[7 - o], (int32_t)x[7 + o]), i = mla_hi(p, t, i), q = mla_lo(p, t, q)
static void halfband(const uint32_t *x, uint32_t *y, uint32_t n) {
	for (; n--; x += 2) {
		int32_t i = ((int32_t)x[7] >> 16) * 16384, q = (int16_t)x[7] * 16384, p;
		TAP(1, 20290);
		TAP(3, -5381);
		TAP(5, 1959);
		TAP(7, -558);
		*y++ = (uint32_t)ssat((i + 16384) >> 15, 16) << 16 | (uint16_t)ssat((q + 16384) >> 15, 16);
	}
}

// hist is the last 14 words of the previous call (zeros at the start of a stream).
void reduce(const uint32_t *in, uint32_t *out, uint32_t n, uint32_t hist[14]) {
	uint32_t head[28], i;
	for (i = 0; i < 14; i++) head[i] = hist[i], head[14 + i] = in[i];
	halfband(head, out, 7);
	halfband(in, out + 7, n / 2 - 7);
	for (i = 0; i < 14; i++) hist[i] = in[n - 14 + i];
}
