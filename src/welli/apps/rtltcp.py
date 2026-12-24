"""rtl_tcp server (GQRX, gr-gsm, rtl_power, rtl_433). The osmocom protocol, big-endian: on connect the server sends
"RTL0", u32 tuner type, u32 gain count; then unsigned 8-bit I/Q flows out (zero at 127.5) and 5-byte commands
(u8 command, u32 value) come in."""
import struct

from ..dsp.encode import U8_RMS, to_u8
from ..dsp.stages import Level, OutputChain
from ..radio import GAINS, MAX_HZ, MIN_HZ
from .protector import Protector
from .server import Server, receive

SET_FREQ, SET_RATE, SET_GAIN_MODE, SET_GAIN, SET_AGC, SET_GAIN_INDEX = 1, 2, 3, 4, 8, 13
R820T = 5           # the tuner we claim to be
ZERO = 127.5        # the byte value of a zero sample
MAX_DECIMATION = 32


class RtlTcp(Server):
    """The radio streams while a client is connected. Rates are radio.rate / n, n = 1..32. A gain in dB is taken as the
    gain index (the steps are about 1 dB). Tuner gain mode "auto" or RTL AGC "on" puts the Protector on the raw
    blocks."""

    def __init__(self, radio, port=1234, **kw):
        self.user_gain = radio.gain     # what was asked for; the protector may have left the radio lower
        super().__init__(radio, port, **kw)

    def tap(self, block):
        if self.tuner_auto or self.agc:
            self.protector(block)

    def open(self, conn):
        self.radio.gain = self.user_gain
        self.protector, self.tuner_auto, self.agc = Protector(self.radio, self.user_gain), False, False
        self._set_rate(round(self.radio.rate / 3))      # 2.56 Msps until the client says otherwise
        conn.sendall(b"RTL0" + struct.pack(">II", R820T, GAINS))
        self.feed.start()
        return True

    def send(self, conn):
        if block := self.feed.get():
            conn.sendall(to_u8(self.chain(block).iq, ZERO))

    def command(self, conn):
        cmd, value = struct.unpack(">BI", receive(conn, 5))
        if cmd == SET_FREQ:
            self.radio.tune(min(max(value, MIN_HZ), MAX_HZ))
        elif cmd == SET_RATE:
            self._set_rate(value)
        elif cmd in (SET_GAIN, SET_GAIN_INDEX):
            index = round(value / 10) if cmd == SET_GAIN else value     # tenths of a dB, about one index per dB
            index = min(index, GAINS - 1)
            self.user_gain = self.protector.user_index = index
            self.radio.set_gain(index)
        elif cmd == SET_GAIN_MODE:
            self.tuner_auto = value == 0
        elif cmd == SET_AGC:
            self.agc = value == 1

    def _set_rate(self, value):
        n = min(max(round(self.radio.rate / max(value, 1)), 1), MAX_DECIMATION)
        rate = self.radio.rate / n
        if abs(rate - value) > 1e-3 * value:
            self.log(f"{value} samples/s is not possible; sending {rate:.0f}, set the program to that")
        self.chain = OutputChain(n, Level(U8_RMS))
