"""What the two network servers share: the radio's blocks behind a bounded queue, and the life of a client."""
import contextlib
import queue
import socket
import struct
import sys
import threading
from dataclasses import replace

from ..radio import Radio

GREETING_SECONDS, SEND_SECONDS = 3, 5       # a client that is silent or stuck for longer blocks the next one


class Feed:
    """start() starts the radio and a thread that queues its blocks (after showing each raw one to `tap`); stop()
    ends both and forgets what is still queued. A slow consumer must not stall the radio, so a block that does
    not fit is dropped and its samples (its gap + its length) are added to the gap of the next block: FillGaps
    then fills them with zeros and the time axis stays exact."""

    def __init__(self, radio: Radio, tap, depth: int):
        self.radio, self.tap, self.depth = radio, tap, depth
        self.thread, self.blocks = None, queue.Queue(depth)
        self.latest = None                  # raw block, for a status display
        self.samples = self.dropped = 0     # from the radio; of these, not taken by the consumer in time

    @property
    def is_running(self) -> bool:
        return self.thread is not None

    def start(self):
        self.radio.start()
        self.thread = threading.Thread(target=self._run, args=(self.blocks,), daemon=True)
        self.thread.start()

    def stop(self):
        """No-op when not started."""
        if not self.thread:
            return
        try:
            self.radio.stop()
        finally:
            self.thread.join()
            self.thread, self.blocks = None, queue.Queue(self.depth)

    def get(self):
        """The next block, or None if none came within 50 ms. OSError once the radio has ended the stream itself."""
        try:
            return self.blocks.get(timeout=0.05)
        except queue.Empty:
            if self.thread and not self.thread.is_alive():
                raise OSError("the phone ended the stream") from None
            return None

    def _run(self, blocks):
        lost = 0
        for block in self.radio.blocks():
            self.tap(block)
            self.latest = block
            self.samples += len(block.iq)
            block = replace(block, gap=block.gap + lost)
            try:
                blocks.put_nowait(block)
                lost = 0
            except queue.Full:
                lost = block.gap + len(block.iq)
                self.dropped += len(block.iq)


def receive(conn, n: int) -> bytes:
    data = conn.recv(n, socket.MSG_WAITALL)
    if len(data) < n:
        raise ConnectionError("client closed")
    return data


def set_timeout(conn, option, seconds):
    """SO_RCVTIMEO or SO_SNDTIMEO, 0 for none. conn.settimeout() would set both, and break MSG_WAITALL."""
    conn.setsockopt(socket.SOL_SOCKET, option,
                    seconds * 1000 if sys.platform == "win32" else struct.pack("ll", seconds, 0))


class Server:
    """One client at a time, on two threads: one runs `command` for what the client sends, the other runs `send` and is
    the only writer to the socket. Either one failing ends the session, and with it the radio's stream. Only programs
    on this computer can connect: the protocols have no password.
    A subclass has open(conn) -> bool (handshake; False refuses the client), command(conn), send(conn) and tap(block).
    """

    def __init__(self, radio: Radio, port: int, depth=64, log=print):       # 64 blocks: 0.14 s
        self.radio, self.log, self.conn = radio, log, None
        self.feed = Feed(radio, self.tap, depth)
        self.sock = socket.create_server(("127.0.0.1", port))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.sock.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:         # closed
                return
            with conn, self._client_errors():
                self._session(conn)

    def _session(self, conn):
        try:
            set_timeout(conn, socket.SO_SNDTIMEO, SEND_SECONDS)
            set_timeout(conn, socket.SO_RCVTIMEO, GREETING_SECONDS)
            if not self.open(conn):
                return
            set_timeout(conn, socket.SO_RCVTIMEO, 0)        # from here on it may be silent
            self.conn = conn
            sender = threading.Thread(target=self._sender, args=(conn,), daemon=True)
            sender.start()
            try:
                while True:
                    self.command(conn)
            finally:
                self.conn = None
                self._hang_up(conn)     # frees a sender stuck in sendall to a client that stopped reading
                sender.join()
        finally:
            self.feed.stop()

    def _sender(self, conn):
        try:
            with self._client_errors():
                while self.conn is conn:
                    self.send(conn)
        finally:
            self._hang_up(conn)         # frees the other thread, which waits for a command

    @contextlib.contextmanager
    def _client_errors(self):
        """A client that leaves is normal. Anything else the OS reports is the phone: say so and drop the client."""
        try:
            yield
        except ConnectionError:
            pass
        except BlockingIOError:     # one of the two timeouts
            self.log("client dropped: it does not respond")
        except OSError as error:
            self.log(f"client dropped: {error}")

    @staticmethod
    def _hang_up(conn):
        with contextlib.suppress(OSError):
            conn.shutdown(socket.SHUT_RDWR)
