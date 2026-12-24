"""Wire protocol v3: firmware/wire.h for the host."""
from collections import namedtuple

# Mirror of firmware/wire.h: every value, struct layout and field name. Change both together.
WIRE_VERSION = 3
USB_VID, USB_PID = 0x1782, 0x4D00
EP_OUT, EP_IN = 0x06, 0x85
IMAGE_ADDR, RING_ADDR, RING_BYTES = 0x83800000, 0x83900000, 0x00300000
CMD_INFO, CMD_PEEK, CMD_POKE, CMD_STREAM, CMD_SET, CMD_STOP = range(1, 7)
ST_OK, ST_BAD_ARG, ST_FAULT = range(3)
SAMPLE_RATE, SAMPLE_BYTES = 7_680_000, 4
CHUNK_BYTES = 0xFE00
PEEK_MAX_WORDS, POKE_MAX_WORDS, SET_MAX_WORDS = 0x3F00, 64, 8
REPLY_MAGIC, CHUNK_MAGIC, INFO_MAGIC = 0x5052, 0x5149, 0x52445350
CMD_HDR = "<BBH"
REPLY_HDR = "<HBBI"
CHUNK_HDR = "<HBBIII"
INFO = "<IIIII"
PEEK = "<II"
SET = "<II"                 # antenna, n_words; followed by n_words u32
STATS = "<6I"
Chunk = namedtuple("Chunk", "magic tag rsv seq n_bytes dropped")
INFO_FIELDS = ("magic", "version", "ring_addr", "ring_bytes", "cpu_hz")
STATS_FIELDS = ("chunks", "dropped", "sets", "bad_sets", "stalls", "cyc_per_sample_x16")
