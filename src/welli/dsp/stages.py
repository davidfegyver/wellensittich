"""Stages between the radio and an output. A stage is `stage(block) -> block` with its own state; none changes its
input, and `rate`, `gap` and `lo` of the result are true for the samples it carries."""
from dataclasses import replace

import numpy as np

from ..radio import Block


class RemoveDc:
    """Removes the LO leakage of the zero-IF receiver. It wanders at 60-240 Hz, so each 2 ms block loses its own
    mean (a slow average left a 5 dB centre spike)."""

    def __call__(self, block):
        return replace(block, iq=block.iq - block.iq.mean())


class Mix:
    """Shifts `freq` to 0 Hz (the LO sits on a 100 kHz grid). The phase runs on across blocks and across gaps."""

    def __init__(self):
        self.phase = 0.0                            # of the next sample
        self.rotation = np.empty(0, np.complex64)   # one block of the oscillator, from phase 0

    def __call__(self, block):
        step = 2 * np.pi * (block.lo - block.freq) / block.rate     # radians per sample
        if step == 0:
            return block
        n = len(block.iq)
        if len(self.rotation) < n:
            self.rotation = np.exp(1j * step * np.arange(n)).astype(np.complex64)
        self.phase += step * block.gap
        iq = block.iq * (self.rotation[:n] * np.complex64(np.exp(1j * self.phase)))
        self.phase = (self.phase + step * n) % (2 * np.pi)
        return replace(block, iq=iq, lo=block.freq)


class FillGaps:
    """Makes the time axis continuous: `gap` zeros go in front of the block. Hard edges splatter strong carriers
    over the band (floor +12 dB in every FFT holding a gap), so both edges fade over FADE samples (+1 dB). The last
    FADE samples of each block wait for the next one, because only then is it known whether they must fade."""
    FADE = 48
    FADE_OUT = (0.5 + 0.5 * np.cos(np.pi * (np.arange(FADE) + 0.5) / FADE)).astype(np.float32)
    FADE_IN = FADE_OUT[::-1]

    def __init__(self):
        self.held = np.zeros(0, np.complex64)

    def __call__(self, block):
        if block.gap:
            faded_end = self.held * self.FADE_OUT[self.FADE - len(self.held):]
            # shortcut: at most 1 s of zeros per gap, longer outages shorten the time axis; fine for live viewing
            silence = np.zeros(min(block.gap, int(block.rate)), np.complex64)
            faded_start = block.iq.copy()
            n = min(len(faded_start), self.FADE)
            faded_start[:n] *= self.FADE_IN[:n]
            iq = np.concatenate((faded_end, silence, faded_start))
        else:
            iq = np.concatenate((self.held, block.iq))
        self.held = iq[-self.FADE:]
        return replace(block, iq=iq[:-self.FADE], gap=0)


class Decimate:
    """Low-pass and keep every n-th sample of a gap-free stream (put FillGaps in front). Kaiser FIR of 26 taps per
    output sample: flat within 0.01 dB to 0.4 of the output rate, 75 dB down from 0.6 on (all that folds back)."""
    SPAN = 26       # output samples the filter covers

    def __init__(self, n: int):
        self.n = n
        n_taps = self.SPAN * n
        taps = np.sinc((np.arange(n_taps) - (n_taps - 1) / 2) / n) * np.kaiser(n_taps, 7.5)
        self.taps = (taps / taps.sum()).astype(np.complex64).reshape(self.SPAN, n)
        self.history = np.zeros(n_taps - n, np.complex64)   # so the first n samples already give an output

    def __call__(self, block):
        if self.n == 1:
            return block
        iq = np.concatenate((self.history, block.iq))
        n_rows = len(iq) // self.n
        n_out = max(0, n_rows - self.SPAN + 1)
        out = np.zeros(n_out, np.complex64)
        if n_out:
            # Output k is the sum over i of row i of the taps times row k + i of the samples. All those products are one
            # matrix product, which BLAS does several times faster than sliding the whole filter along.
            products = self.taps @ iq[:n_rows * self.n].reshape(n_rows, self.n).T
            for i in range(self.SPAN):
                out += products[i, i:i + n_out]
        self.history = iq[n_out * self.n:]
        return replace(block, iq=out, rate=block.rate / self.n, gap=round(block.gap / self.n))


class Level:
    """Slow digital gain for the 8-bit outputs: brings the rms of |iq| to target_rms, moving in dB with a 0.5 s
    time constant (0.4 % of the error per 2 ms block; the first block sets it outright). `db` is the gain in
    use. Never below 0 dB: 16-bit full scale already is 8-bit full scale."""
    TIME_CONSTANT = 0.5

    def __init__(self, target_rms: float):
        self.target_db = 20 * np.log10(target_rms)
        self.db = 0.0
        self.is_set = False

    def __call__(self, block):
        n = np.count_nonzero(block.iq)      # gap fill (after a queue overflow: a lot of it) is not signal
        if n:
            mean_power = np.vdot(block.iq, block.iq).real / n
            wanted_db = max(0.0, self.target_db - 10 * np.log10(mean_power))
            share = 1 - np.exp(-n / block.rate / self.TIME_CONSTANT) if self.is_set else 1.0
            self.db += share * (wanted_db - self.db)
            self.is_set = True
        return replace(block, iq=block.iq * np.float32(10 ** (self.db / 20)))


class OutputChain:
    """What every output does to the radio's blocks: `freq` at 0 Hz, no gaps, radio.rate / n. The stages are new after
    each retune, so none carries state across it; only `level` lives on."""

    def __init__(self, n: int, level: Level | None = None):
        self.n, self.level = n, level
        self.tag, self.stages = None, []

    def _build(self) -> list:
        stages = [RemoveDc(), Mix(), FillGaps(), Decimate(self.n)]
        if self.level:
            stages.append(self.level)
        return stages

    def __call__(self, block: Block) -> Block:
        if block.tag != self.tag:
            self.tag, self.stages = block.tag, self._build()
        for stage in self.stages:
            block = stage(block)
        return block
