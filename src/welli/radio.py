"""The contract between the phone and everything that uses its samples. `dsp` and `apps` know
the receiver only through this file; `phone.receiver.Receiver` implements it."""
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

import numpy as np

MIN_HZ, MAX_HZ = 300_000_000, 3_200_000_000     # what tune() accepts
GAINS, DEFAULT_GAIN = 22, 11    # gain indices, about 1 dB apart; 11: front-end noise about 20 dB over the converter's
LO_SPLIT_HZ = 1_500_000_000     # below and above it the LO goes through another divider
LO_STEP_HZ = 100e3
FULL_SCALE = 32767      # |I| or |Q| at which the converter clips


def band_group(hz) -> int:
    """1 below the LO divider split, 2 above: it follows the frequency, not the antenna path."""
    return 1 if hz < LO_SPLIT_HZ else 2


@dataclass
class Block:
    iq: np.ndarray      # complex64, 16-bit units: the converter clips at FULL_SCALE
    gap: int            # samples missing before iq[0], at `rate`
    rate: float         # samples per second of iq
    freq: float         # Hz the client asked for
    lo: float           # Hz at 0 Hz of iq as it leaves the radio (100 kHz grid); the Mix stage makes it `freq`
    gain: int           # hardware gain index 0..GAINS - 1
    tag: int            # changes when a tune or gain change took effect; stages reset their state on it


class Radio(Protocol):
    rate: float         # samples per second of the blocks
    freq: float         # last requested values; start() applies them
    gain: int

    def start(self) -> None: ...

    def stop(self) -> dict:
        """End the stream; its statistics."""

    def tune(self, hz: float, gain: int | None = None) -> int:
        """Non-blocking, thread-safe. Returns the tag the first block at the new setting will carry. Two settings
        that land between the same two captures skip a tag: wait for `block.tag >= tag`, never `==`."""

    def set_gain(self, index: int) -> int:
        """The same with the frequency unchanged."""

    def blocks(self) -> Iterator[Block]:
        """In order, blocking; ends after stop(), or when the phone is gone."""
