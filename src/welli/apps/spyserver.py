"""SpyServer for SDR++ and SDR#. The protocol as SDR++ speaks it, all little-endian u32:
* client -> server: (CommandType, BodySize) + body. HELLO 0: protocol version + app name. SET_SETTING 2:
  (Setting, Value). On Play SDR++ sends IQ_FORMAT, IQ_DECIMATION, IQ_FREQUENCY, STREAMING_MODE, GAIN,
  IQ_DIGITAL_GAIN, STREAMING_ENABLED 1 in one burst, and a frequency setting per pixel of a drag.
* server -> client: (ProtocolID, MessageType, StreamType, SequenceNumber, BodySize) + body. DeviceInfo 0 and
  ClientSync 1 on stream type 0; IQ on stream type 1 as UINT8 100, INT16 101 or FLOAT 103, with the digital gain
  in dB in MessageType[31:16] (the client divides it out).
* SDR++ waits 3 s for DeviceInfo, lists the rates MaximumSampleRate / 2^i for i = MinimumIQDecimation ..
  DecimationStageCount and shows a gain slider 0..MaximumGainIndex.
"""
import struct
import time
from dataclasses import dataclass, replace

from ..dsp.encode import U8_RMS, to_f32, to_s16, to_u8
from ..dsp.stages import Level, OutputChain
from ..radio import GAINS, MAX_HZ, MIN_HZ
from .protector import Protector
from .server import Server, receive

VERSION = 2 << 24 | 1700            # 2.0.1700; a client of another major.minor is refused
HELLO, SET_SETTING = 0, 2
ENABLED, GAIN, IQ_FORMAT, IQ_FREQUENCY, IQ_DECIMATION = 1, 2, 100, 101, 102
UINT8, INT16, FLOAT = 1, 2, 4
DEVICE_INFO, CLIENT_SYNC = 0, 1     # message types
CONTROL, IQ = 0, 1                  # stream types
ENCODE = {UINT8: (100, lambda x: to_u8(x, 128.0)), INT16: (101, to_s16), FLOAT: (103, to_f32)}
STAGES = 5
DEBOUNCE = 0.15                     # s without a new setting before the settings are applied
MSG = struct.Struct("<5I")
MAX_SAMPLES = 65536                 # per IQ message: clients hold one body in a 1 MB buffer


@dataclass(frozen=True)
class Settings:
    freq: float
    gain: int
    on: bool = False
    stage: int = 0                  # decimation by 2 ** stage
    fmt: int = INT16


def _command(conn) -> tuple[int, bytes]:
    typ, size = struct.unpack("<II", receive(conn, 8))
    if size > 256:
        raise ConnectionError(f"command {typ} with a body of {size} bytes")
    return typ, receive(conn, size)


class SpyServer(Server):
    """The radio streams while the client plays; retunes and gain changes go into the running stream. `want` is what
    the client asked for, `have` what the sender thread has applied; it outlives the client. auto_gain puts a
    Protector on the raw blocks, with the client's gain as its upper limit."""

    def __init__(self, radio, port=5555, auto_gain=False, **kw):
        self.auto_gain, self.protector = auto_gain, None
        self.have = Settings(radio.freq, radio.gain)
        super().__init__(radio, port, **kw)

    def tap(self, block):
        if self.protector:
            self.protector(block)

    def open(self, conn):
        typ, body = _command(conn)
        if typ != HELLO or len(body) < 4 or int.from_bytes(body[:4], "little") >> 16 != VERSION >> 16:
            return False
        self.want = self.have = replace(self.have, on=False)
        self.changed, self.seq = 0.0, 0
        device_type, serial, rate, bits = 0, 0x9117, int(self.radio.rate), 16
        self._message(conn, DEVICE_INFO, CONTROL, struct.pack(
            "<12I", device_type, serial, rate, rate * 4 // 5, STAGES, GAINS, GAINS - 1, MIN_HZ, MAX_HZ, bits, 0, 0))
        self._sync(conn)
        return True

    def command(self, conn):
        typ, body = _command(conn)
        if typ != SET_SETTING or len(body) < 8:
            return
        name, value = struct.unpack_from("<II", body)
        if name == ENABLED:
            self.want = replace(self.want, on=bool(value))
        elif name == GAIN:
            self.want = replace(self.want, gain=min(value, GAINS - 1))
        elif name == IQ_FORMAT and value in ENCODE:
            self.want = replace(self.want, fmt=value)
        elif name == IQ_FREQUENCY:
            self.want = replace(self.want, freq=min(max(value, MIN_HZ), MAX_HZ))
        elif name == IQ_DECIMATION:
            self.want = replace(self.want, stage=min(value, STAGES))
        else:                       # streaming mode, digital gain, FFT settings: IQ only, Level sets the gain
            return
        self.changed = time.monotonic()

    def send(self, conn):
        if self.changed and time.monotonic() - self.changed >= DEBOUNCE:
            self.changed = 0.0
            self._apply(self.want)
            self._sync(conn)
        if block := self.feed.get():
            msg_type, encode = ENCODE[self.have.fmt]
            iq = self.chain(block).iq
            gain_db = round(self.level.db) if self.level else 0
            for i in range(0, len(iq), MAX_SAMPLES):     # a filled overflow can be a second long
                self._message(conn, msg_type | gain_db << 16, IQ, encode(iq[i:i + MAX_SAMPLES]).tobytes())

    def _message(self, conn, msg_type, stream_type, body):
        conn.sendall(MSG.pack(VERSION, msg_type, stream_type, self.seq, len(body)) + body)
        self.seq = self.seq + 1 & 0xFFFFFFFF

    def _sync(self, conn):
        """ClientSync: CanControl, Gain (slider index), Device/IQ/FFT centre frequency, min/max of IQ and FFT."""
        hz = round(self.have.freq)
        self._message(conn, CLIENT_SYNC, CONTROL, struct.pack(
            "<9I", 1, self.have.gain, hz, hz, hz, MIN_HZ, MAX_HZ, MIN_HZ, MAX_HZ))

    def _apply(self, want):
        have = self.have
        if have.on and not want.on:
            self.feed.stop()
        elif want.on and not have.on:
            # start() applies them. The radio's own gain may still be what the last protector lowered it to.
            self.radio.freq, self.radio.gain = want.freq, want.gain
            self.protector = Protector(self.radio, want.gain) if self.auto_gain else None
            self.feed.start()
        elif want.on:
            gain = want.gain if want.gain != have.gain else None
            if want.freq != have.freq:
                self.radio.tune(want.freq, gain)
            elif gain is not None:
                self.radio.set_gain(gain)
            if self.protector:
                self.protector.user_index = want.gain
        if want.on and (have.on, have.stage, have.fmt) != (True, want.stage, want.fmt):
            self.level = Level(U8_RMS) if want.fmt == UINT8 else None
            self.chain = OutputChain(2 ** want.stage, self.level)
        self.have = want        # only now: after an error the next client must not hear of settings that never applied
