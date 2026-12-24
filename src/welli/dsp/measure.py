"""Spectra."""
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def power_spectrum(iq: np.ndarray, rate: float, nfft: int):
    """Welch (Hann, 50 % overlap) -> (offsets from the centre in Hz, power). A tone of amplitude A on a bin reads A²."""
    window = np.hanning(nfft).astype(np.float32)
    segments = sliding_window_view(iq, nfft)[::nfft // 2] * window
    spectra = np.fft.fftshift(np.fft.fft(segments, axis=1), axes=1)
    power = (np.abs(spectra) ** 2).mean(axis=0) / window.sum() ** 2
    return np.fft.fftshift(np.fft.fftfreq(nfft, 1 / rate)), power
