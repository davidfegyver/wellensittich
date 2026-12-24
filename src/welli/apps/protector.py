"""Overload protector. Not an AGC: the default gain already puts the front-end noise 20 dB over the converter noise,
so more gain never helps sensitivity. The one job is to back off while the converter clips and to come back."""
import numpy as np

from ..radio import DEFAULT_GAIN, FULL_SCALE, Block, Radio


class Protector:
    """Call with every raw block of one stream (tags restart with the stream, so build a new one per start).
    `user_index` is the gain the user wants; the protector never goes above it."""
    WINDOW = 0.05               # s over which clipping is judged
    HOT = 0.9                   # of full scale: a sample over this counts as clipped
    TOLERATED = 1e-4            # fraction of clipped samples
    STEP_DOWN = 3               # gain indices
    QUIET = 0.1                 # of full scale: with the peak below this ...
    QUIET_SECONDS = 2.0         # ... for this long, one index comes back

    def __init__(self, radio: Radio, user_index: int = DEFAULT_GAIN):
        self.radio, self.user_index = radio, user_index
        self.own_tag = 0        # of our last change; older blocks still show the old gain
        self._start_over()

    def _start_over(self):
        self.samples = self.clipped = 0     # in the running window
        self.quiet_for = 0.0                # s

    def __call__(self, block: Block) -> None:
        if block.tag < self.own_tag:
            return
        peaks = np.maximum(np.abs(block.iq.real), np.abs(block.iq.imag))
        self.samples += len(peaks)
        self.clipped += np.count_nonzero(peaks > self.HOT * FULL_SCALE)
        if peaks.max() < self.QUIET * FULL_SCALE:
            self.quiet_for += len(peaks) / block.rate
        else:
            self.quiet_for = 0.0

        if self.samples >= self.WINDOW * block.rate:
            overloaded = self.clipped > self.TOLERATED * self.samples
            self.samples = self.clipped = 0
            if overloaded and block.gain > 0:
                self._set_gain(max(0, block.gain - self.STEP_DOWN))
        if self.quiet_for >= self.QUIET_SECONDS and block.gain < self.user_index:
            self._set_gain(block.gain + 1)

    def _set_gain(self, index):
        self.own_tag = self.radio.set_gain(index)
        self._start_over()
