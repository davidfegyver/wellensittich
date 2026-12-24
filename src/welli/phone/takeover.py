"""Stock firmware -> our image: the steps between a DIAG port and the jump.

The DIAG task looks its handlers up in a table in RAM. Two of its slots are free: one gets the kernel's own cache flush
routine, the other our image. A frame of that type then makes the stock firmware call us, and it never runs again."""
import struct
import time

from . import PhoneError
from .wire import IMAGE_ADDR

HANDLER_TABLE = 0x817DE888          # one handler address per DIAG frame type
TYPE_FLUSH, TYPE_JUMP = 0x50, 0x51  # frame types without a handler of their own
FLUSH_SLOT = HANDLER_TABLE + 4 * TYPE_FLUSH
JUMP_SLOT = HANDLER_TABLE + 4 * TYPE_JUMP
FLUSH_ROUTINE = 0x81482C0C          # kernel: clean and invalidate all caches
FLUSH_FIRST_WORD = 0xE92D5FFF

# Calibration messages. Any id the kernel does not know reboots the phone.
CAL_TEST_MODE, CAL_RX_ON, CAL_RF_DEBUG = 0xA501, 0xA508, 0xA522
RF_DEBUG_READ = 0x94                # reads transceiver registers 0x3e00-0x3fff
ANCHOR_BAND, ANCHOR_CHANNEL = 8, 3026       # WCDMA downlink, 945.2 MHz

# Both read these values when samples flow from the transceiver to the baseband
LINK_SYNC_REG, LINK_SYNC_OK = 0x3FA2, 0x7000            # transceiver
RFTI_STATUS, RFTI_STATUS_OK = 0x40070074, 0x00600000    # baseband

MMU_STATE = 0x817520D4              # +4: the stock L1 translation table
KERNEL_DATA = 0x81800000            # its section gives the attributes for the ones we add
WINDOW_START, WINDOW_END = 0x83700000, 0x83D00000       # DRAM the stock firmware leaves alone: our stack, image, ring
MIB = 0x100000


class TakeoverError(PhoneError):
    pass


def takeover(diag, image: bytes, log=print):
    """Returns after sending the jump. On any failure before it the stock firmware keeps running, unchanged."""
    log(f"stock firmware: {diag.version()}")
    check_kernel(diag)      # only reads; another build could reboot on the messages that follow
    start_receiver(diag)
    check_receiver(diag)
    try:
        diag.write_word(FLUSH_SLOT, FLUSH_ROUTINE)
        if map_window(diag, log):
            flush_caches(diag)      # the new entries reach memory before any table walk
        check_window_is_unused(diag, log)
        upload(diag, image)
        flush_caches(diag)          # instruction fetches must see DRAM, not stale cache lines
        diag.write_word(JUMP_SLOT, IMAGE_ADDR)
    except BaseException:           # Ctrl-C too: a slot left set would crash or block a later run
        diag.write_word(FLUSH_SLOT, 0)
        diag.write_word(JUMP_SLOT, 0)
        raise
    log("jumping")
    diag.post(TYPE_JUMP)


def start_receiver(diag):
    diag.calibrate(CAL_TEST_MODE, timeout=5.0)      # WCDMA sleep off: the modem domain and RFSPI stay up for good
    path, carrier, on, gain_index = 0, 0, 1, 0
    diag.calibrate(CAL_RX_ON, struct.pack("<HBBHHHH", ANCHOR_BAND, path, carrier, on, ANCHOR_CHANNEL, gain_index, 0))


def check_receiver(diag):
    reply = diag.calibrate(CAL_RF_DEBUG, struct.pack("<6I", RF_DEBUG_READ, 1, LINK_SYNC_REG, 0, 0, 0))
    _, _, value = struct.unpack_from("<3I", reply)      # command, count, first register
    sync = value & 0xFFFF
    rfti = diag.read_word(RFTI_STATUS)
    if (sync, rfti) != (LINK_SYNC_OK, RFTI_STATUS_OK):
        raise TakeoverError(f"RF link not up: 0x3fa2 = {sync:#06x} (want {LINK_SYNC_OK:#06x}), "
                            f"RFTI+0x74 = {rfti:#010x} (want {RFTI_STATUS_OK:#010x})")


def check_kernel(diag):
    """The addresses above belong to one kernel build. Nothing has been written yet."""
    flush_slot, jump_slot = diag.read_word(FLUSH_SLOT), diag.read_word(JUMP_SLOT)
    if flush_slot not in (0, FLUSH_ROUTINE) or jump_slot not in (0, IMAGE_ADDR):    # our own values: an aborted run
        raise TakeoverError(f"DIAG slots 0x50/0x51 are in use: {flush_slot:#x}, {jump_slot:#x}")
    if diag.read_word(FLUSH_ROUTINE) != FLUSH_FIRST_WORD:
        raise TakeoverError(f"{FLUSH_ROUTINE:#x} is not the cache flush routine: another kernel build")


def flush_caches(diag):
    diag.post(TYPE_FLUSH)
    diag.version()      # the DIAG task is serial: this reply proves the flush ran


def is_identity_section(entry, addr) -> bool:
    """Does this L1 entry map the MiB at addr onto itself?"""
    return entry & 0x40003 == 2 and entry >> 20 == addr >> 20


def map_window(diag, log) -> bool:
    """Make every MiB of the window accessible at its physical address. True if an entry had to be added."""
    table = diag.read_word(MMU_STATE + 4) & ~0x3FFF

    def entry_addr(addr):
        return table + (addr >> 20) * 4

    kernel_entry = diag.read_word(entry_addr(KERNEL_DATA))
    if not is_identity_section(kernel_entry, KERNEL_DATA):
        raise TakeoverError(f"L1 table {table:#x}: kernel data is not an identity section ({kernel_entry:#x})")
    added = False
    for addr in range(WINDOW_START, WINDOW_END, MIB):
        entry = diag.read_word(entry_addr(addr))
        if is_identity_section(entry, addr):
            continue
        if entry & 3:
            raise TakeoverError(f"{addr:#x} is mapped elsewhere (L1 entry {entry:#x})")
        log(f"mapping {addr:#x}")
        attributes = kernel_entry & 0xFFFFF
        diag.write_word(entry_addr(addr), addr | attributes)    # a fault is never cached: no TLB maintenance
        added = True
    return added


def check_window_is_unused(diag, log):
    """The stock firmware must leave canaries all over the window alone for 10 s."""
    def canary(addr):
        return struct.pack("<4I", 0x52445350, addr, ~addr & 0xFFFFFFFF, 0x52445350)

    addrs = range(WINDOW_START, WINDOW_END, 0x10000)
    for addr in addrs:
        diag.write(addr, canary(addr))
    log(f"{len(addrs)} canaries in {WINDOW_START:#x}-{WINDOW_END:#x}, waiting 10 s")
    time.sleep(10)
    overwritten = [addr for addr in addrs if diag.read(addr, 16) != canary(addr)]
    if overwritten:
        raise TakeoverError("Mocor writes the takeover window: " + ", ".join(f"{a:#x}" for a in overwritten[:8]))


def upload(diag, image):
    image += bytes(-len(image) % 4)
    diag.write(IMAGE_ADDR, image)
    if diag.read(IMAGE_ADDR, len(image)) != image:
        raise TakeoverError("read-back of the image differs")
