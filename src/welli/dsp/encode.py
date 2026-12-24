"""complex64 in 16-bit units -> the interleaved I/Q a client or a file wants."""
import numpy as np

U8_RMS = 8192.0     # Level target of the 8-bit outputs: |iq| rms 32 of 127 LSB, a noise-only floor of 23 LSB


def to_s16(iq: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(iq.view(np.float32)), -32768, 32767).astype("<i2")


def to_u8(iq: np.ndarray, zero: float) -> np.ndarray:
    """The top 8 bits. `zero` is the byte value the client subtracts: 128 (SpyServer) or 127.5 (rtl_tcp); rounding
    to the wrong one leaves half an LSB of DC, a spike over the noise floor."""
    scaled = iq.view(np.float32) * np.float32(1 / 256) + np.float32(zero + 0.5)
    return np.clip(np.floor(scaled), 0, 255).astype(np.uint8)


def to_f32(iq: np.ndarray) -> np.ndarray:
    """Full scale 1.0."""
    return (iq * np.float32(1 / 32768)).view(np.float32).astype("<f4", copy=False)
