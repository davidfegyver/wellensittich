"""Finds LTE cells and reads the first message they broadcast, the MIB, from the middle of a recording.

A cell sends two synchronisation signals (PSS, SSS) every 5 ms and the MIB every 10 ms, all in the clear and all within
the middle 1.08 MHz, whatever its width. The steps: `pss_peaks` finds where such signals start, `identify` reads the
cell ID off them, `read_mib` decodes the message. Sources: 3GPP TS 36.211 (signals), 36.212 (coding), 36.331 (the MIB).
Only FDD with the normal cyclic prefix."""
from typing import NamedTuple

import numpy as np

RATE = 1.92e6               # the lowest LTE rate: 128 points per symbol, of which 72 carry something
NFFT = 128
SLOT = 960                  # samples; two make a subframe, ten subframes a frame
HALF_FRAME, FRAME = 10 * SLOT, 20 * SLOT
PREFIX = 9                  # samples in front of a symbol; the first one of a slot has one more
SYMBOL_STARTS = 10 + (NFFT + PREFIX) * np.arange(7)     # where the useful part of a slot's symbols starts
PSS_SYMBOL = 6              # of slots 0 and 10; the SSS is the symbol before
CARRIERS = np.r_[-36:0, 1:37]       # the 72 in use
SYNC_CARRIERS = np.r_[-31:0, 1:32]  # the 62 of the synchronisation signals

SEARCH_HZ = np.arange(-15e3, 15.1e3, 3e3)   # frequency offsets tried; one subcarrier is 15 kHz
MAX_CANDIDATES = 6
SAME_PEAK = 20              # samples: closer peaks are one signal and its echoes
MIN_MARGIN = 1.25           # the best SSS over the second best; noise and echoes gave up to 1.2 live


class Mib(NamedTuple):
    bandwidth_rb: int       # width in resource blocks of 180 kHz; 5 per MHz of nominal width
    phich: tuple            # (duration, resource) codes, needed to read further
    ports: int              # transmit antennas
    frame: int              # number of the frame that Cell.start points at, 0..1023


class Cell(NamedTuple):
    pci: int                # physical cell ID, 0..503
    snr_db: float           # of the synchronisation signals
    offset_hz: float        # carrier minus the middle of the recording
    mib: Mib | None         # None: not readable; such a cell may be an echo or noise
    start: int              # of a frame, in samples at RATE


def find_cells(iq, rate) -> list[Cell]:
    """The cells centred in a recording without gaps, strongest first. Its rate must be a multiple of RATE."""
    x = to_lte_rate(iq, rate)
    cells = {}
    for at, sector, coarse_hz in pss_peaks(x):
        pci, start, offset, snr_db, margin = identify(x, at, sector, coarse_hz)
        if margin < MIN_MARGIN or pci in cells:
            continue
        offset += residual_offset(shift(x, offset), start, pci)
        cells[pci] = Cell(pci, snr_db, offset, read_mib(shift(x, offset), start, pci), start)
    return sorted(cells.values(), key=lambda cell: -cell.snr_db)


def to_lte_rate(iq, rate):
    """rate -> RATE, with everything beyond 0.7 MHz from the middle removed."""
    factor = round(rate / RATE)
    n = len(iq) // (2 * factor) * 2 * factor
    spectrum = np.fft.fft(iq[:n] - iq[:n].mean())
    spectrum[np.abs(np.fft.fftfreq(n, 1 / rate)) > 0.7e6] = 0
    half = n // factor // 2
    return np.fft.ifft(np.r_[spectrum[:half], spectrum[-half:]]) / factor


def shift(x, hz):
    """x with everything moved down by hz."""
    return x * np.exp(-2j * np.pi * hz / RATE * np.arange(len(x)))


def smooth(values, n):
    """Running mean over n (odd) values, the edges repeated."""
    return np.convolve(np.pad(values, n // 2, mode="edge"), np.full(n, 1 / n), "valid")


# Sequences (36.211 6.10, 6.11, 7.2)

def pss(root):
    n = np.arange(62)
    return np.exp(-1j * np.pi * root * np.where(n < 31, n * (n + 1), (n + 1) * (n + 2)) / 63)


def pss_waveform(root):
    spectrum = np.zeros(NFFT, complex)
    spectrum[SYNC_CARRIERS] = pss(root)
    waveform = np.fft.ifft(spectrum)
    return waveform / np.linalg.norm(waveform)


def m_sequence(*taps):
    x = [0, 0, 0, 0, 1]
    for i in range(26):
        x.append(sum(x[i + t] for t in taps) % 2)
    return 1 - 2 * np.array(x)


S, C, Z = m_sequence(0, 2), m_sequence(0, 3), m_sequence(0, 1, 2, 4)


def sss(group, sector):
    """The secondary signal in the first and in the second half of a frame."""
    q = group // 30
    q = (group + q * (q + 1) // 2) // 30
    m = group + q * (q + 1) // 2
    m0, m1 = m % 31, (m % 31 + m // 31 + 1) % 31
    s0, s1 = np.roll(S, -m0), np.roll(S, -m1)
    c0, c1 = np.roll(C, -sector), np.roll(C, -sector - 3)
    z0, z1 = np.roll(Z, -(m0 % 8)), np.roll(Z, -(m1 % 8))
    first = np.column_stack((s0 * c0, s1 * c1 * z0)).ravel()
    second = np.column_stack((s1 * c0, s0 * c1 * z1)).ravel()
    return first, second


PSS_ROOTS = (25, 29, 34)            # by sector
PSS_WAVEFORMS = [pss_waveform(root) for root in PSS_ROOTS]
SSS = np.array([[sss(group, sector) for group in range(168)] for sector in range(3)])   # [sector, group, half frame]


def gold(seed, n):
    """n bits of the scrambling sequence."""
    x1, x2 = np.zeros(1600 + n + 31, np.uint8), np.zeros(1600 + n + 31, np.uint8)
    x1[0] = 1
    x2[:31] = seed >> np.arange(31) & 1
    for i in range(1600 + n):
        x1[i + 31] = x1[i + 3] ^ x1[i]
        x2[i + 31] = x2[i + 3] ^ x2[i + 2] ^ x2[i + 1] ^ x2[i]
    return x1[1600:1600 + n] ^ x2[1600:1600 + n]


def reference_signal(pci, slot, symbol, port):
    """(positions among the 72 carriers, values)."""
    bits = 1 - 2.0 * gold(1024 * (7 * (slot + 1) + symbol + 1) * (2 * pci + 1) + 2 * pci + 1, 440)
    values = (bits[::2] + 1j * bits[1::2]) / np.sqrt(2)
    if port < 2:
        first = 3 * (port ^ (symbol == 4))
    else:
        first = 3 * (slot % 2) + 3 * (port == 3)
    return 6 * np.arange(12) + (first + pci) % 6, values[104:116]       # the middle 6 of 110 resource blocks


# Synchronisation

def pss_peaks(x):
    """[(position within 5 ms, sector, rough offset in Hz)] of what looks like a PSS, most prominent first."""
    halves = (len(x) - NFFT) // HALF_FRAME
    size = 1 << (len(x) + NFFT - 1).bit_length()
    filters = [np.conj(np.fft.fft(waveform, size)) for waveform in PSS_WAVEFORMS]
    peaks = []
    for hz in SEARCH_HZ:
        spectrum = np.fft.fft(shift(x, hz), size)
        for sector, matched in enumerate(filters):
            power = np.abs(np.fft.ifft(spectrum * matched)[:halves * HALF_FRAME]) ** 2
            power = power.reshape(halves, HALF_FRAME).sum(axis=0)
            power /= np.median(power)
            for _ in range(3):
                at = int(np.argmax(power))
                peaks.append((float(power[at]), at, sector, hz))
                power[max(0, at - SAME_PEAK):at + SAME_PEAK] = 0
    kept = []
    for _, at, sector, hz in sorted(peaks, reverse=True):
        if all(sector != other[1] or abs(at - other[0]) > SAME_PEAK for other in kept):
            kept.append((at, sector, hz))
    return kept[:MAX_CANDIDATES]


def sync_symbol(x, start):
    return np.fft.fft(x[start:start + NFFT])[SYNC_CARRIERS]


def identify(x, at, sector, coarse_hz):
    """Reads the SSS in front of every PSS at `at` + n * 5 ms -> (cell ID, start of a frame, offset in Hz, SNR in dB, how
    many times better this ID fits than the second best)."""
    starts = np.arange(at, len(x) - NFFT, HALF_FRAME)
    starts = starts[starts >= NFFT + 2 * PREFIX]        # the SSS must be in the recording too
    offset = coarse_hz + turn_within_pss(shift(x, coarse_hz), starts, sector)
    x = shift(x, offset)

    fit, signal, noise = np.zeros((168, 2)), 0.0, 0.0   # [group, half frame of the first PSS]
    for n, start in enumerate(starts):
        response = sync_symbol(x, start) * np.conj(pss(PSS_ROOTS[sector]))
        smoothed = smooth(response, 5)
        signal += np.sum(np.abs(smoothed) ** 2)
        noise += np.sum(np.abs(response - smoothed) ** 2) * 5 / 4      # the mean of 5 took a fifth of the noise along
        received = sync_symbol(x, start - NFFT - PREFIX) * np.conj(smoothed)
        received /= np.linalg.norm(received) + 1e-12
        match = (SSS[sector] @ received).real
        fit += match if n % 2 == 0 else match[:, ::-1]

    group, half = np.unravel_index(np.argmax(fit), fit.shape)
    second_best = np.delete(fit.max(axis=1), group).max()
    snr = max(signal / noise - 1 / 5, 1e-3)             # a fifth of the noise is still in the signal
    frame_start = starts[0] - half * HALF_FRAME - SYMBOL_STARTS[PSS_SYMBOL]
    return 3 * int(group) + sector, int(frame_start % FRAME), offset, 10 * np.log10(snr), fit[group, half] / second_best


def turn_within_pss(x, starts, sector):
    """Frequency offset in Hz (within 15 kHz) from the turn between the first and the second half of the PSS."""
    half = NFFT // 2
    waveform = PSS_WAVEFORMS[sector]
    turn = 0
    for start in starts:
        first, second = (np.vdot(waveform[part], x[start:start + NFFT][part]) for part in (slice(half), slice(half, None)))
        turn += np.conj(first) * second
    return np.angle(turn) / (2 * np.pi * half / RATE)


def residual_offset(x, frame_start, pci):
    """What is left of the offset in Hz (within 1 kHz), from the turn of the reference signals between slots 0 and 1.
    The MIB needs it to about 100 Hz."""
    turn = 0
    for start in frame_starts(x, frame_start):
        first, second = (slot_carriers(x, start + slot * SLOT)[0][at] * np.conj(values)
                         for slot, (at, values) in enumerate(reference_signal(pci, slot, 0, 0) for slot in (0, 1)))
        turn += np.vdot(first, second)
    return np.angle(turn) / (2 * np.pi * SLOT / RATE)


# Broadcast channel (36.211 6.6, 36.212 5.1 and 5.3.1)

MIB_BITS, CHECK_BITS = 24, 16
CODED_BITS = 3 * (MIB_BITS + CHECK_BITS)
FRAME_BITS = 480                    # sent per frame; the coded bits repeat over four frames
CHECK_MASKS = {1: 0x0000, 2: 0xFFFF, 4: 0x5555}     # by the number of ports: this is how a phone learns it
BANDWIDTHS_RB = (6, 15, 25, 50, 75, 100)
GENERATORS = (0o133, 0o171, 0o165)  # of the convolutional code
COLUMN_ORDER = np.array([1, 17, 9, 25, 5, 21, 13, 29, 3, 19, 11, 27, 7, 23, 15, 31,
                         0, 16, 8, 24, 4, 20, 12, 28, 2, 18, 10, 26, 6, 22, 14, 30])


def interleaving():
    """For every bit sent in four frames, which coded bit it is."""
    n = CODED_BITS // 3
    order = np.r_[np.full(64 - n, -1), np.arange(n)].reshape(2, 32)[:, COLUMN_ORDER].T.ravel()
    order = order[order >= 0]
    return np.resize(np.concatenate([order, order + n, order + 2 * n]), 4 * FRAME_BITS)


INTERLEAVING = interleaving()


def read_mib(x, frame_start, pci) -> Mib | None:
    """Tries every number of ports, every first frame and every place of it in the 40 ms the message lasts."""
    scrambling = 1 - 2.0 * gold(pci, 4 * FRAME_BITS)
    for ports in CHECK_MASKS:
        received = [broadcast_bits(x, start, pci, ports) for start in frame_starts(x, frame_start)]
        for first in range(len(received)):
            for quarter in range(4):
                coded = np.zeros(CODED_BITS)
                for n, soft_bits in enumerate(received[first:first + 4 - quarter], start=quarter):
                    part = slice(n * FRAME_BITS, (n + 1) * FRAME_BITS)
                    np.add.at(coded, INTERLEAVING[part], soft_bits * scrambling[part])
                if mib := parse_mib(viterbi(coded.reshape(3, -1).T), ports):
                    return mib._replace(frame=(mib.frame + quarter - first) % 1024)
    return None


def parse_mib(bits, ports) -> Mib | None:
    """The message if its checksum fits this number of ports; `frame` is that of the first of its four frames."""
    message, check = to_int(bits[:MIB_BITS]), to_int(bits[MIB_BITS:])
    width = message >> 21
    if not message or crc16(bits[:MIB_BITS]) ^ check != CHECK_MASKS[ports] or width >= len(BANDWIDTHS_RB):
        return None
    return Mib(BANDWIDTHS_RB[width], (message >> 20 & 1, message >> 18 & 3), ports, 4 * (message >> 10 & 0xFF))


def to_int(bits) -> int:
    return int("".join(map(str, bits)), 2)


def crc16(bits) -> int:
    crc = 0
    for bit in bits:
        feedback = 0x1021 if crc >> 15 ^ int(bit) else 0
        crc = (crc << 1 & 0xFFFF) ^ feedback
    return crc


def frame_starts(x, first):
    """Starts of the frames of which x holds at least the first subframe."""
    return range(first, len(x) - 2 * SLOT, FRAME)


def slot_carriers(x, start):
    """[symbol, carrier] of the slot at start. Each FFT begins 2 samples early, inside the prefix, and the phase that
    adds is taken out: a start that is a little late does no harm."""
    early = 2
    rows = np.array([np.fft.fft(x[at:at + NFFT])[CARRIERS] for at in start + SYMBOL_STARTS - early])
    return rows * np.exp(2j * np.pi * CARRIERS * early / NFFT)


def channel(slots, pci, port):
    """The way from one port to us on the 72 carriers, from the reference signals of slots 0 and 1."""
    total, count = np.zeros(72, complex), np.zeros(72)
    for slot, rows in enumerate(slots):
        for symbol in (0, 4) if port < 2 else (1,):
            at, values = reference_signal(pci, slot, symbol, port)
            total[at] += rows[symbol][at] * np.conj(values)
            count[at] += 1
    known = np.flatnonzero(count)
    response = smooth(total[known] / count[known], 3)
    return np.interp(np.arange(72), known, response)


def broadcast_bits(x, frame_start, pci, ports):
    """The broadcast channel of one frame as FRAME_BITS soft bits, positive for 0: symbols 0 to 3 of slot 1."""
    slots = [slot_carriers(x, frame_start), slot_carriers(x, frame_start + SLOT)]
    channels = np.array([channel(slots, pci, port) for port in range(ports)])
    beside_references = (np.arange(72) - pci) % 3 != 0      # symbols 0 and 1 leave room for the references of 4 ports
    received, gains = [], []
    for symbol in range(4):
        carriers = beside_references if symbol < 2 else slice(None)
        received.append(slots[1][symbol][carriers])
        gains.append(channels[:, carriers])
    symbols = undo_diversity(np.concatenate(received), np.concatenate(gains, axis=1))
    symbols /= np.mean(np.abs(symbols)) + 1e-12
    return np.column_stack((symbols.real, symbols.imag)).ravel()


def undo_diversity(y, h):
    """Symbols from what arrived (y) over the channels h[port]. Two ports send pairs of symbols as (a, b) and (-b*, a*);
    of four ports, 0 with 2 and 1 with 3 take turns at that."""
    if len(h) == 1:
        return y * np.conj(h[0])
    even = np.arange(0, len(y), 2)
    odd = even + 1
    one = even // 2 % 2 if len(h) == 4 else np.zeros_like(even)
    other = one + len(h) // 2
    symbols = np.empty(len(y), complex)
    symbols[even] = np.conj(h[one, even]) * y[even] + h[other, odd] * np.conj(y[odd])
    symbols[odd] = np.conj(h[one, odd]) * y[odd] - h[other, even] * np.conj(y[even])
    return symbols


# The convolutional code: 64 states, the last 6 bits with the newest on top. Two states lead to each.
STATES = np.arange(64)
PREDECESSORS = np.column_stack((STATES << 1 & 63, STATES << 1 & 63 | 1))
NEWEST_BIT = STATES >> 5


def coder_outputs():
    """[state, which predecessor, generator]: what the coder sends on the way into a state, +1 for 0 and -1 for 1."""
    registers = NEWEST_BIT[:, None] << 6 | PREDECESSORS
    return np.array([[[1 - 2 * ((register & g).bit_count() % 2) for g in GENERATORS] for register in row]
                     for row in registers.tolist()])


OUTPUTS = coder_outputs()


def viterbi(soft_bits):
    """[bit, generator] soft bits -> the most likely bits. The code bites its tail (it starts in the state it ends in),
    so go round three times and keep the middle."""
    n = len(soft_bits)
    metric, choices = np.zeros(64), []
    for triple in np.tile(soft_bits, (3, 1)):
        paths = metric[PREDECESSORS] + OUTPUTS @ triple
        choices.append(np.argmax(paths, axis=1))
        metric = paths.max(axis=1)
    state, bits = int(np.argmax(metric)), []
    for choice in reversed(choices):
        bits.append(int(NEWEST_BIT[state]))
        state = PREDECESSORS[state, choice[state]]
    return bits[::-1][n:2 * n]
