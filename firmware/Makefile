# welli.bin: the one image the host uploads to IMAGE_ADDR (wire.h) and enters at offset 0. It is built into the
# Python package, where phone/boot.py finds it.
BIN = ../src/welli/data/welli.bin
CROSS ?= arm-none-eabi-
CFLAGS = -Os -mcpu=cortex-a7 -mthumb -mfloat-abi=soft -ffreestanding -fno-strict-aliasing -Wall -Wextra
SRC = entry.S board.c usb.c cmd.c stream.c capture.c rf.c reduce.c

$(BIN): welli.elf
	$(CROSS)objcopy -O binary $< $@

welli.elf: $(SRC) fw.h capture.h hw.h wire.h link.ld
	$(CROSS)gcc $(CFLAGS) -nostdlib -static -Wl,-T,link.ld $(SRC) -lgcc -o $@

clean:
	rm -f welli.elf $(BIN)
.PHONY: clean
