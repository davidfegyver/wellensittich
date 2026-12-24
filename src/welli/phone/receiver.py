"""The phone's cellular receiver as a `Radio`, over a Link to the stub."""
import threading
import time
from typing import NamedTuple

import numpy as np

from ..radio import DEFAULT_GAIN, Block
from . import rf, wire
from .link import read_indirect

CAPTURE_RATE = 15.36e6     # of the engine; the firmware halves it for the stream
CAPTURE_ANTENNA, CAPTURE_CONTROL, CAPTURE_DESTINATION = 0xE0760000, 0xE0760004, 0xE0760008
SENTINEL = 0x7FFE8001       # the capture engine has no done flag: this word sits where its last sample will land


class Setting(NamedTuple):
    freq: float
    lo: float
    gain: int


def to_iq(payload) -> np.ndarray:
    """Little-endian words with I in the upper half and Q in the lower -> complex64."""
    q_i = np.frombuffer(payload, "<i2").reshape(-1, 2)
    return np.ascontiguousarray(q_i[:, ::-1], np.float32).view(np.complex64).ravel()


class Receiver:
    rate = float(wire.SAMPLE_RATE)
    freq = 945.2e6          # where the takeover leaves the receiver
    gain = DEFAULT_GAIN

    def __init__(self, link, clock_ppm=0.0):
        """clock_ppm: how much too high signals appear, because the phone's clock runs that much too slow."""
        self.link = link
        self.lo_scale = 1 - clock_ppm * 1e-6        # real over nominal LO frequency
        self._lock = threading.Lock()
        self._tuner = None
        self._newest = Setting(self.freq, self.freq, self.gain)
        self._forget_settings()

    def _forget_settings(self):
        self._sent = 0          # settings sent in this stream
        self._settings = {}     # 8-bit wire tag -> the setting that has it

    def _read_tuner(self):
        group, port = (read_indirect(self.link, rf.SPI_READ_COMMAND, rf.read_command(reg), rf.SPI_READ_DATA)
                       for reg in (rf.GROUP_REG, rf.PORT_REG))
        self._tuner = rf.Tuner(group, port)

    def start(self) -> None:
        """Stream at freq and gain, from tag 1 on."""
        rf.check_setting(self.freq, self.gain)      # before the phone streams
        self._read_tuner()
        self._forget_settings()
        self.link.stream()
        self.tune(self.freq)

    def stop(self) -> dict:
        """Firmware and host statistics."""
        return self.link.stop()

    def tune(self, hz: float, gain: int | None = None) -> int:
        """Outside the bands of rf.BANDS: the nearest band's antenna path, and little but leakage in the blocks."""
        with self._lock:
            return self._apply(hz, self.gain if gain is None else gain)

    def set_gain(self, index: int) -> int:
        with self._lock:
            return self._apply(self.freq, index)

    def _apply(self, hz, gain) -> int:
        """Under the lock, and so is reading the half of the setting that stays: a client tunes while the protector
        changes the gain."""
        rf.check_setting(hz, gain)
        if self._tuner is None:     # tuned before any start()
            self._read_tuner()
        antenna, words, lo = self._tuner.write_words(hz, gain)
        self.freq, self.gain = hz, gain
        self._sent += 1
        self._newest = Setting(hz, lo * self.lo_scale, gain)
        self._settings[self._sent & 0xFF] = self._newest    # before the phone can apply it
        self.link.set(antenna, words)
        return self._sent

    def blocks(self):
        for header, payload, gap in self.link.chunks():
            sent = self._sent
            tag = sent - (sent - header.tag & 0xFF)     # the 8-bit wire tag as a count of settings
            setting = self._settings.get(header.tag, self._newest)
            yield Block(to_iq(payload), gap, self.rate, setting.freq, setting.lo, setting.gain, tag)

    def snapshot(self, n: int) -> np.ndarray:
        """Idle only: n raw 15.36 Msps samples from one capture."""
        units = (4 * n + 63) // 64      # the engine counts in 64 bytes
        if not 0 < 64 * units <= wire.RING_BYTES:
            raise ValueError(f"a snapshot holds 1..{wire.RING_BYTES // 4} samples")
        last_word = wire.RING_ADDR + 64 * units - 4
        self.link.poke(last_word, [SENTINEL])
        self.link.poke(CAPTURE_DESTINATION, [wire.RING_ADDR])
        self.link.poke(CAPTURE_ANTENNA, [0])
        for control in (1, 0, units << 8 | 2):      # reset pulse, then length | start
            self.link.poke(CAPTURE_CONTROL, [control])
        deadline = time.monotonic() + 1 + n / CAPTURE_RATE
        while self.link.peek(last_word, 1)[0] == SENTINEL:
            if time.monotonic() > deadline:
                raise TimeoutError("the capture did not finish (RF link down?)")
        return to_iq(self.link.peek(wire.RING_ADDR, n))
