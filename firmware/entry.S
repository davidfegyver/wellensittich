@ Entry and exception vectors. The host points a Mocor DIAG handler slot at the image and the
@ DIAG task calls it with blx: ARM state, privileged, interrupts on, MMU and caches on, VA == PA.
	.arch armv7-a
	.syntax unified
	.arm
	.section .entry, "ax", %progbits

	.global vectors
vectors:				@ image offset 0: the reset slot is the entry, VBAR points here
	b	start
	b	.			@ undefined instruction
	b	.			@ svc
	b	.			@ prefetch abort
	b	dabt
	b	.
	b	.			@ irq: never unmasked
	b	.			@ fiq: never unmasked

@ uint32_t copy32(uint32_t *dst, const uint32_t *src, uint32_t n). A leaf, so that dabt can return for it.
	.global copy32
	.type copy32, %function
copy32:
	subs	r2, r2, #1
	ldrhs	r3, [r1], #4
	strhs	r3, [r0], #4
	bhs	copy32
	mov	r0, #0			@ ST_OK
	bx	lr
copy32_end:

dabt:					@ lr = aborted instruction + 8
	adr	r12, copy32
	sub	r12, lr, r12
	sub	r12, r12, #8
	cmp	r12, #(copy32_end - copy32)
	bhs	.			@ an abort anywhere else is a bug in the stub
	cps	#0x13			@ SVC again: sp and lr of copy32's caller
	mov	r0, #2			@ ST_FAULT
	bx	lr

start:
	cpsid	aif, #0x13		@ SVC, everything masked for good: the RTOS never runs again
	@ D-cache off, then write back and drop every level. No store before the MMU is off: it would bypass the
	@ cache and the pass would put the stale line back over it.
	mrc	p15, 0, r0, c1, c0, 0
	bic	r0, r0, #4		@ SCTLR.C
	mcr	p15, 0, r0, c1, c0, 0
	isb
	mrc	p15, 1, r0, c0, c0, 1	@ CLIDR
	ubfx	r3, r0, #24, #3		@ levels to walk
	mov	r10, #0			@ level * 2
1:	cmp	r3, r10, lsr #1
	bls	5f
	add	r2, r10, r10, lsr #1
	lsr	r1, r0, r2
	and	r1, r1, #7
	cmp	r1, #2
	blo	4f			@ no data cache at this level
	mcr	p15, 2, r10, c0, c0, 0	@ CSSELR
	isb
	mrc	p15, 1, r1, c0, c0, 0	@ CCSIDR
	and	r2, r1, #7
	add	r2, r2, #4		@ log2(line bytes)
	ubfx	r4, r1, #3, #10		@ ways - 1
	clz	r5, r4
	ubfx	r7, r1, #13, #15	@ sets - 1
2:	mov	r9, r7
3:	orr	r11, r10, r4, lsl r5
	orr	r11, r11, r9, lsl r2
	mcr	p15, 0, r11, c7, c14, 2	@ DCCISW
	subs	r9, r9, #1
	bhs	3b
	subs	r4, r4, #1
	bhs	2b
4:	add	r10, r10, #2
	b	1b
5:	dsb
	mrc	p15, 0, r0, c1, c0, 0
	movw	r1, #0x3807		@ SCTLR.V, I, Z, C, A, M
	movt	r1, #0x7200		@ TE, AFE, TRE, EE: Mocor sets A and TRE
	bic	r0, r0, r1
	mcr	p15, 0, r0, c1, c0, 0
	isb
	mov	r0, #0
	mcr	p15, 0, r0, c7, c5, 0	@ ICIALLU
	mcr	p15, 0, r0, c7, c5, 6	@ BPIALL
	mcr	p15, 0, r0, c8, c7, 0	@ TLBIALL
	dsb
	isb
	adr	r0, vectors
	mcr	p15, 0, r0, c12, c0, 0	@ VBAR
	mov	sp, r0			@ the stack is the MiB below the image
	ldr	r1, =__bss_start
	ldr	r2, =__bss_end
	mov	r3, #0
6:	cmp	r1, r2
	strlo	r3, [r1], #4
	blo	6b
	bl	main			@ does not return
