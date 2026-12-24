"""The stock firmware's DIAG port: frames, memory access, calibration messages."""
import struct
import time

from . import PhoneError

TYPE_VERSION, TYPE_MEMORY, TYPE_CALIBRATION, TYPE_MODE = 0x00, 0x0B, 0x2A, 0xFE
MEMORY_READ, MEMORY_WRITE = 0xA003, 0xA004
MEMORY_MAX = 1000       # bytes per request
WIDTH_32_BIT = 2

FRAME_HEADER = "<IHBB"          # serial number, length with this header, type, subtype
MEMORY_HEADER = "<HHIII"        # operation, length with this header, width, address, count; status of a reply at +8
CALIBRATION_HEADER = "<HH12x"   # message, length with this header; a reply has its status behind it
FLAG = b"\x7e"


class DiagError(PhoneError):
    pass


def encode_frame(serial, type_, subtype=0, payload=b"") -> bytes:
    raw = struct.pack(FRAME_HEADER, serial, 8 + len(payload), type_, subtype) + payload
    escaped = raw.replace(b"\x7d", b"\x7d\x5d").replace(FLAG, b"\x7d\x5e")
    return FLAG + escaped + FLAG


def unescape(raw: bytes) -> bytes:
    return raw.replace(b"\x7d\x5e", FLAG).replace(b"\x7d\x5d", b"\x7d")


DIAG_MODE_REQUEST = encode_frame(0, TYPE_MODE, 0x85)    # to the boot window: go on booting with DIAG on USB


class Diag:
    """What the takeover needs of the DIAG port. `port` has write(data) and read(timeout_ms)."""

    def __init__(self, port):
        self.port = port
        self.serial = 0
        self.received = b""     # an incomplete frame

    def post(self, type_, payload=b""):
        """Send a frame without waiting for a reply."""
        self.serial += 1
        self.port.write(encode_frame(self.serial, type_, 0, payload))

    def request(self, type_, payload=b"", timeout=2.0) -> bytes:
        """Reply payload. Replies carry the request's serial number and type; log frames in between are dropped."""
        self.post(type_, payload)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.received += self.port.read(200)
            *frames, self.received = self.received.split(FLAG)
            for frame in map(unescape, frames):
                if len(frame) >= 8 and struct.unpack_from("<IHB", frame) == (self.serial, len(frame), type_):
                    return frame[8:]
        raise DiagError(f"no reply to DIAG type {type_:#x}")

    def version(self, timeout=2.0) -> str:
        return self.request(TYPE_VERSION, timeout=timeout).rstrip(b"\0").decode("ascii", "replace")

    def _memory(self, operation, addr, n_words, data=b"") -> bytes:
        header = struct.pack(MEMORY_HEADER, operation, 16 + len(data), WIDTH_32_BIT, addr, n_words)
        reply = self.request(TYPE_MEMORY, header + data)
        if len(reply) < 16 or struct.unpack_from("<I", reply, 8)[0] != 0:
            raise DiagError(f"memory access at {addr:#x} failed: {reply[:16].hex()}")
        return reply[16:]

    def read(self, addr, size) -> bytes:
        data = b""
        for offset in range(0, size, MEMORY_MAX):
            data += self._memory(MEMORY_READ, addr + offset, min(MEMORY_MAX, size - offset) // 4)
        if len(data) != size:
            raise DiagError(f"short memory read at {addr:#x}: {len(data)} of {size} bytes")
        return data

    def write(self, addr, data):
        for offset in range(0, len(data), MEMORY_MAX):
            piece = data[offset:offset + MEMORY_MAX]
            self._memory(MEMORY_WRITE, addr + offset, len(piece) // 4, piece)

    def read_word(self, addr) -> int:
        return struct.unpack("<I", self.read(addr, 4))[0]

    def write_word(self, addr, value):
        self.write(addr, struct.pack("<I", value))

    def calibrate(self, message, body=b"", timeout=2.0) -> bytes:
        """One WCDMA calibration message; returns what follows the status in its reply."""
        header = struct.pack(CALIBRATION_HEADER, message, 16 + len(body))
        reply = self.request(TYPE_CALIBRATION, header + body, timeout)
        if (len(reply) < 20 or struct.unpack_from("<H", reply)[0] != message
                or struct.unpack_from("<I", reply, 16)[0] != 0):
            raise DiagError(f"calibration message {message:#x} failed: {reply[:20].hex()}")
        return reply[20:]
