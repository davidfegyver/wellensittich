"""The power management chip. It sits behind the ADI bus: a write is a store to the register, a read goes through a
command register."""
import contextlib

from .link import read_indirect

ADI_READ_COMMAND, ADI_READ_DATA = 0x40600028, 0x4060002C
RESET_MODE = 0x40608E24                     # bits 8:4
MODULE_ENABLE, CLOCK_ENABLE = 0x40608C08, 0x40608C10
WATCHDOG_BIT = 4                            # in both of them
WATCHDOG_LOAD_LOW, WATCHDOG_LOAD_HIGH = 0x40608040, 0x40608044
WATCHDOG_CONTROL, WATCHDOG_LOCK = 0x40608048, 0x40608060
UNLOCK = 0xE551


def reset(link):
    """Restart the chip through the watchdog with reset mode 0. With the cable in, the stock firmware opens its 5 s mode
    window again, so the next boot.up() takes over without a battery pull (live in phonelab, 2026-12-02)."""
    def read(reg):
        return read_indirect(link, ADI_READ_COMMAND, reg, ADI_READ_DATA)

    def write(reg, value):
        link.poke(reg, [value])

    write(RESET_MODE, read(RESET_MODE) & ~0x1F0)
    for reg in (MODULE_ENABLE, CLOCK_ENABLE):
        write(reg, read(reg) | WATCHDOG_BIT)
    write(WATCHDOG_LOCK, UNLOCK)
    control = read(WATCHDOG_CONTROL)
    write(WATCHDOG_CONTROL, control | 0x8)
    write(WATCHDOG_CONTROL, control | 0xC)
    write(WATCHDOG_LOAD_HIGH, 0)
    write(WATCHDOG_LOAD_LOW, 0x50)          # a few ms
    with contextlib.suppress(OSError):      # reset enable: the reply may not make it out
        write(WATCHDOG_CONTROL, control | 0xE)
