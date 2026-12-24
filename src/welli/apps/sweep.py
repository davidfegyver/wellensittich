"""Spectrum sweep: the host retunes, the tag says which blocks belong to the new centre."""
from datetime import datetime
from itertools import islice

import numpy as np

from ..calibration import Calibration
from ..dsp.measure import power_spectrum
from ..radio import FULL_SCALE, LO_STEP_HZ, MAX_HZ, Radio

NFFT = 4096
STEP_HZ = 4.8e6         # between two hops: the flat part of the receiver
BLOCKS_PER_HOP = 8
SETTLE_BLOCKS = 2       # to skip after a retune
LO_BINS = 2             # on each side of the LO: flicker noise, live 7-10 dB over the floor out to 2 kHz
LO_NEIGHBOURS = 12      # bins on each side whose median replaces them
SMOOTH_HZ = 100e3
MIN_WIDTH_HZ = 150e3    # a single line, smoothed, is SMOOTH_HZ wide


def sweep(radio: Radio, start_hz, stop_hz, cal: Calibration, progress=lambda hz: None):
    """Sweeps a started radio -> (RF Hz, dBFS) within it. Calls progress(Hz) before every hop."""
    blocks = radio.blocks()
    hops = []
    n_hops = int(np.ceil((stop_hz - start_hz) / STEP_HZ - 1e-6))
    for centre in start_hz + STEP_HZ * (np.arange(n_hops) + 0.5):
        progress(centre)
        hops.append(measure_hop(radio, blocks, centre, cal))
    freqs, db = (np.concatenate(column) for column in zip(*hops))
    inside = (freqs >= start_hz) & (freqs < stop_hz)        # the last hop goes past the end
    return freqs[inside], db[inside]


def measure_hop(radio, blocks, centre, cal):
    """(RF Hz, dBFS) of the bins within half a step of the centre, the receiver's response taken out. The bins at the LO
    carry the level of their neighbours."""
    tag = radio.tune(min(round(centre / LO_STEP_HZ) * LO_STEP_HZ, MAX_HZ))
    settled = (block for block in blocks if block.tag >= tag)
    hop = list(islice(settled, SETTLE_BLOCKS, SETTLE_BLOCKS + BLOCKS_PER_HOP))
    if len(hop) < BLOCKS_PER_HOP:
        raise OSError("the phone ended the stream")

    # Per block: a segment across the gap between two blocks would smear every carrier
    spectra = [power_spectrum(block.iq - block.iq.mean(), block.rate, NFFT) for block in hop]
    offsets = spectra[0][0]
    power = np.mean([power for _, power in spectra], axis=0)
    db = 10 * np.log10(power / FULL_SCALE ** 2) - cal.response_db(offsets)

    bin_hz = hop[0].rate / NFFT
    at_lo = np.abs(offsets) <= LO_BINS * bin_hz
    db[at_lo] = np.median(db[np.abs(offsets) <= LO_NEIGHBOURS * bin_hz])

    freqs = hop[0].lo + offsets
    keep = (freqs >= centre - STEP_HZ / 2) & (freqs < centre + STEP_HZ / 2)
    return freqs[keep], db[keep]


def write_csv(path, freqs, db):
    """rtl_power's format: date, time, Hz low, Hz high, Hz step, samples, dB...; a new row where the bin spacing
    breaks (hops whose bin grids do not line up)."""
    step = freqs[1] - freqs[0]
    breaks = np.flatnonzero(~np.isclose(np.diff(freqs), step)) + 1
    now = datetime.now().strftime("%Y-%m-%d, %H:%M:%S")
    with open(path, "w") as f:
        for row_freqs, row_db in zip(np.split(freqs, breaks), np.split(db, breaks)):
            levels = ", ".join(f"{level:.2f}" for level in row_db)
            f.write(f"{now}, {row_freqs[0]:.0f}, {row_freqs[-1] + step:.0f}, {step:.2f}, 1, {levels}\n")


def peaks(freqs, db, min_db=5):
    """Signals at least min_db over the floor -> [(Hz of the middle, dB over the floor, width Hz)].
    Averaged over SMOOTH_HZ first: what cells send is at least 180 kHz wide, the phone's own clock lines a few kHz.
    shortcut: one floor for the whole sweep, the level a tenth of it stays under. So a tenth must be empty (inside one
    wide signal nothing is found), and a sweep over several bands would need a floor per band."""
    step = freqs[1] - freqs[0]
    half = int(SMOOTH_HZ / step / 2)
    power = np.pad(10 ** (db / 10), half, mode="edge")
    level = 10 * np.log10(np.convolve(power, np.full(2 * half + 1, 1 / (2 * half + 1)), "valid"))
    over = level - np.percentile(level, 10)
    strong = np.flatnonzero(over >= min_db)
    signals = []
    for bins in np.split(strong, np.flatnonzero(np.diff(freqs[strong]) > SMOOTH_HZ) + 1):
        if len(bins) and (width := freqs[bins[-1]] - freqs[bins[0]]) >= MIN_WIDTH_HZ:
            signals.append((float(freqs[bins[0]] + width / 2), float(over[bins].max()), float(width)))
    return signals
