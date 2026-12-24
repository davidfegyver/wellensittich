/* One image at IMAGE_ADDR (wire.h), entry.S first so that offset 0 is the entry. The MiB below it is the
   stack. bss follows the image, is not part of welli.bin, and must end below RING_ADDR (wire.h). */
ENTRY(vectors)
SECTIONS {
	.text 0x83800000 : {
		*(.entry) *(.text*) *(.rodata*) *(.data*)
		. = ALIGN(4);
	}
	.bss (NOLOAD) : {
		__bss_start = .;
		*(.bss*) *(COMMON)
		. = ALIGN(4);
		__bss_end = .;
	}
	ASSERT(__bss_end <= 0x83900000, "image and bss run into the ring")
	/DISCARD/ : { *(.ARM.exidx*) }
}
