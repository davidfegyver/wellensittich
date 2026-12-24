"""What the commands show: one status line that is rewritten in place, and numbers in words."""
import sys
import time

import numpy as np

from .radio import FULL_SCALE

CLEAR_LINE = "\r\x1b[K"


class StatusLine:
    """Only on a terminal; in a pipe or a log file it stays silent. log() prints a lasting line above it."""
    INTERVAL = 0.25     # s

    def __init__(self):
        self.active = sys.stdout.isatty()
        self.shown_at = 0.0

    def is_due(self) -> bool:
        return self.active and time.monotonic() - self.shown_at >= self.INTERVAL

    def show(self, text):
        if self.active:
            self.shown_at = time.monotonic()
            print(CLEAR_LINE + text, end="", flush=True)

    def log(self, text):
        self.clear()
        print(text, flush=True)

    def clear(self):
        if self.active:
            print(CLEAR_LINE, end="", flush=True)


def describe_signal(block) -> str:
    """Frequency, gain and level of a raw block."""
    iq = block.iq - block.iq.mean()
    level = 10 * np.log10(np.vdot(iq, iq).real / len(iq) / FULL_SCALE ** 2 + 1e-12)
    peak = max(np.abs(block.iq.real).max(), np.abs(block.iq.imag).max())
    text = f"{block.freq / 1e6:.3f} MHz   gain {block.gain}   level {level:.0f} dBFS"
    return text + "   TOO STRONG, lower the gain" if peak > 0.9 * FULL_SCALE else text


def describe_problems(stats) -> str:
    """The statistics of Radio.stop() in words. The short gap between two captures is normal and not a problem."""
    names = {"lost": "chunks lost on USB", "bad": "damaged transfers", "stalls": "captures stalled",
             "bad_sets": "settings refused by the phone"}
    problems = [f"{stats[key]} {name}" for key, name in names.items() if stats.get(key)]
    if missing := stats.get("missing_seconds"):
        problems.insert(0, f"{missing:.3g} S OF SIGNAL MISSING, the computer or the disk was too slow")
    return ", ".join(problems) or "nothing lost"
