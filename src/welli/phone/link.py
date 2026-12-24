"""Commands and the chunk stream of the stub, over any port."""
import contextlib
import queue
import struct
import threading
import time

import numpy as np

from . import wire

STATUS_TEXT = {
    wire.ST_OK: "ok",
    wire.ST_BAD_ARG: "bad argument",
    wire.ST_FAULT: "fault (data abort, or STREAM with the modem off)",
}
READERS = 2         # threads that read from USB while streaming; each has one transfer in flight
QUEUED_CHUNKS = 64  # 0.14 s


class LinkError(OSError):
    pass


class ChunkSorter:
    """Two readers can finish out of order. This puts chunks back into `seq` order and turns a chunk that never came
    into samples missing in front of the next one."""

    def __init__(self, counters: dict):
        self.counters = counters
        self.next_seq = 0
        self.waiting = {}       # seq -> (header, samples), ahead of next_seq

    def _gap(self, header, lost) -> int:
        """Samples missing in front of a chunk. Between two captures it is always a few; a whole chunk or more means
        that the host did not keep up, and is counted."""
        samples_per_chunk = header.n_bytes // wire.SAMPLE_BYTES
        gap = header.dropped + lost * samples_per_chunk
        if gap >= samples_per_chunk:
            self.counters["missing_seconds"] += gap / wire.SAMPLE_RATE
        return gap

    def add(self, header, samples) -> list:
        """The chunks that are now in order: (header, samples, samples missing in front of it)."""
        if header.seq < self.next_seq:
            self.counters["late"] += 1
            return []
        self.waiting[header.seq] = header, samples
        ready = []
        # With more chunks waiting than there are readers, the missing one is not under way any more: it is lost.
        while self.next_seq in self.waiting or len(self.waiting) > READERS:
            header, samples = self.waiting.pop(min(self.waiting))
            lost = header.seq - self.next_seq
            self.counters["lost"] += lost
            self.next_seq = header.seq + 1
            ready.append((header, samples, self._gap(header, lost)))
        return ready


class Link:
    """`port` has write(data) and read(timeout_ms) -> one transfer, or b"" on a timeout."""

    def __init__(self, port):
        self.port = port
        # Of the present or last stream; the first four count chunks
        self.counters = dict(received=0, lost=0, late=0, bad=0, missing_seconds=0)
        self._chunks = queue.Queue()
        self._sorter_lock = threading.Lock()
        self._readers = []
        self._streaming = False     # chunks are wanted; False discards what is still under way
        self._command = None        # whose reply the readers look for
        self._reply = None
        self._deadline = 0.0        # when they give up

    # Commands

    def info(self) -> dict:
        values = struct.unpack(wire.INFO, self._request(wire.CMD_INFO))
        info = dict(zip(wire.INFO_FIELDS, values))
        if info["magic"] != wire.INFO_MAGIC or info["version"] != wire.WIRE_VERSION:
            raise LinkError("the phone runs another version of our firmware")
        return info

    def peek(self, addr, n_words) -> np.ndarray:
        words = np.empty(n_words, "<u4")
        done = 0
        while done < n_words:
            n = min(wire.PEEK_MAX_WORDS, n_words - done)
            if n % 128 == 126:      # a reply of k * 512 bytes never ends: the stub sends no zero-length packet
                n -= 1
            reply = self._request(wire.CMD_PEEK, struct.pack(wire.PEEK, addr + 4 * done, n))
            words[done:done + n] = np.frombuffer(reply, "<u4")
            done += n
        return words

    def poke(self, addr, words):
        self._request(wire.CMD_POKE, struct.pack(f"<I{len(words)}I", addr, *words))

    def set(self, antenna, words):
        """Antenna switch word, RF register write words. No reply; the first capture after it carries tag + 1."""
        if len(words) > wire.SET_MAX_WORDS:
            raise ValueError(f"{len(words)} words in one SET, at most {wire.SET_MAX_WORDS}")
        self._send(wire.CMD_SET, struct.pack(f"{wire.SET}{len(words)}I", antenna, len(words), *words))

    def stream(self):
        """Start streaming; chunks() delivers until the next command other than set()."""
        self._request(wire.CMD_STREAM)
        self.counters = dict.fromkeys(self.counters, 0)
        self._sorter = ChunkSorter(self.counters)
        self._chunks = queue.Queue(QUEUED_CHUNKS)
        self._streaming, self._deadline = True, float("inf")
        self._readers = [threading.Thread(target=self._read_stream, daemon=True) for _ in range(READERS)]
        for reader in self._readers:
            reader.start()

    def chunks(self):
        """(header, samples, samples missing in front of it) in order; ends when the stream has."""
        while True:
            try:
                yield self._chunks.get(timeout=0.1)
            except queue.Empty:
                if not self._streaming:
                    return

    def stop(self) -> dict:
        """End the stream. The firmware's counters and ours."""
        values = struct.unpack(wire.STATS, self._request(wire.CMD_STOP))
        return dict(zip(wire.STATS_FIELDS, values)) | self.counters

    # Transfers

    def _send(self, command, payload):
        self.port.write(struct.pack(wire.CMD_HDR, command, 0, len(payload)) + payload)

    def _request(self, command, payload=b"", timeout=2.0) -> memoryview:
        """Send a command and return its reply payload. It ends a running stream: chunks still under way are thrown
        away until the reply shows up. So is a reply to another command, left unread by a host that died."""
        self._streaming, self._command, self._deadline = False, command, time.monotonic() + timeout
        self._reply = None
        self._send(command, payload)
        for reader in self._readers:    # they are on the endpoint already and find the reply
            reader.join()
        self._readers = []
        if self._reply is None:         # there were none, or they died with the port
            self._read()

        reply, self._reply = self._reply, None
        if reply is None:
            raise TimeoutError(f"no reply to command {command}")
        _, _, status, length = struct.unpack_from(wire.REPLY_HDR, reply)
        body = memoryview(reply)[struct.calcsize(wire.REPLY_HDR):]
        if status != wire.ST_OK or length != len(body):
            raise LinkError(f"command {command}: {STATUS_TEXT.get(status, status)}, {len(body)} of {length} bytes")
        return body

    def _is_reply(self, transfer) -> bool:
        if len(transfer) < struct.calcsize(wire.REPLY_HDR):
            return False
        magic, command, _, _ = struct.unpack_from(wire.REPLY_HDR, transfer)
        return magic == wire.REPLY_MAGIC and command == self._command

    def _read_stream(self):
        """A reader thread. A port that fails ends chunks(); the next command reports the reason."""
        with contextlib.suppress(OSError):
            self._read()

    def _read(self):
        """Until the reply to the present command is there."""
        try:
            while self._reply is None and time.monotonic() < self._deadline:
                transfer = self.port.read(200)
                if self._is_reply(transfer):
                    self._reply = transfer
                elif self._streaming and len(transfer) >= struct.calcsize(wire.CHUNK_HDR):
                    self._take_chunk(transfer)
        finally:
            self._streaming = False     # a dead port ends chunks() as well

    def _take_chunk(self, transfer):
        header = wire.Chunk._make(struct.unpack_from(wire.CHUNK_HDR, transfer))
        samples = memoryview(transfer)[struct.calcsize(wire.CHUNK_HDR):]
        with self._sorter_lock:         # held while delivering too, or the other reader could overtake
            self.counters["received"] += 1
            if header.magic != wire.CHUNK_MAGIC or header.n_bytes != len(samples):
                self.counters["bad"] += 1
                return
            for chunk in self._sorter.add(header, samples):
                self._deliver(chunk)

    def _deliver(self, chunk):
        # A full queue blocks the readers, the phone's ring fills and the firmware counts what it drops.
        while self._streaming:
            try:
                self._chunks.put(chunk, timeout=0.1)
                return
            except queue.Full:
                pass


def read_indirect(link, command_reg, command, data_reg) -> int:
    """A 16-bit register behind one of the phone's serial buses: the command goes to command_reg, then data_reg holds
    the value once its busy bit (31) clears."""
    link.poke(command_reg, [command])
    for _ in range(10):
        value = int(link.peek(data_reg, 1)[0])
        if not value >> 31:
            return value & 0xFFFF
    raise TimeoutError(f"the bus at {command_reg:#x} stays busy after command {command:#x}")
