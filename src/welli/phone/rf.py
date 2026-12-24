"""The transceiver and the antenna switch: what tunes them to a frequency."""
from typing import NamedTuple

from ..radio import GAINS, LO_STEP_HZ, MAX_HZ, MIN_HZ, band_group


class Band(NamedTuple):
    low_mhz: int
    high_mhz: int
    port: int       # transceiver input, for PORT_REG
    group: int      # LO divider, for GROUP_REG
    antenna: int    # code for the antenna switch


ANTENNA_TX = 0x02           # this bit in an antenna code selects a transmit path: never send one
BANDS = (           # the inputs with a filter and an LNA; the antenna codes are the stock firmware's LTE ones
    Band(758, 788, port=6, group=1, antenna=0x88),
    Band(791, 821, port=1, group=1, antenna=0x81),
    Band(869, 894, port=2, group=1, antenna=0x85),
    Band(925, 960, port=3, group=1, antenna=0x89),
    Band(1805, 1880, port=5, group=2, antenna=0x84),
    Band(2110, 2170, port=7, group=2, antenna=0x94),
    Band(2300, 2435, port=9, group=2, antenna=0x91),        # with the lower Wi-Fi channels
    Band(2480, 2620, port=10, group=2, antenna=0x99),
    Band(2620, 2690, port=4, group=2, antenna=0x8D),
)
GAIN_CODES = (      # for GAIN_REG, rising gain, about 1 dB apart
    0x4300, 0x43E6, 0x43B9, 0x439B, 0x431F, 0x43AB, 0x436E, 0x439D, 0x43CB, 0x43AD, 0x43DB,
    0x43BD, 0x43DC, 0x43BE, 0x43EC, 0x43FC, 0x43DE, 0x43FD, 0x43EE, 0x43FE, 0x43EF, 0x43FF)

GROUP_REG = 0x100           # bits 5:4 band group, bit 2 TX enable
PORT_REG = 0x101            # bits 8:0 RX antenna port
LO_REG = 0x102              # in steps of LO_STEP_HZ
GAIN_REG = 0x104
WRITABLE_REGS = (GROUP_REG, PORT_REG, LO_REG, GAIN_REG)    # others transmit, or stop the crystal and kill the phone
TX_ENABLE = 0x04            # in GROUP_REG

# The SPI bus to it (RFSPI), as the phone's CPU sees it. Writes go to the phone as SET words instead.
SPI_READ_COMMAND, SPI_READ_DATA = 0xD15C2054, 0xD15C2058


def read_command(reg) -> int:
    return 1 << 31 | reg << 16


def antenna_word(code) -> int:
    """The RFFE command that gives the antenna switch a code."""
    if code & ANTENNA_TX:
        raise ValueError(f"antenna code {code:#x} connects the transmitter")
    return code << 14 | 0x100C


def write_word(reg, value) -> int:
    if reg not in WRITABLE_REGS or reg == GROUP_REG and value & TX_ENABLE:
        raise ValueError(f"RF register {reg:#x} must not be set to {value:#x}")
    return reg << 16 | value & 0xFFFF


def nearest_band(hz) -> Band:
    """The band holding hz, else the nearest one on the same side of the LO divider split."""
    def distance(band):
        return max(band.low_mhz * 1e6 - hz, hz - band.high_mhz * 1e6)

    return min((band for band in BANDS if band.group == band_group(hz)), key=distance)


def check_setting(hz, gain):
    if not MIN_HZ <= hz <= MAX_HZ or not 0 <= gain < GAINS:
        raise ValueError(f"cannot tune to {hz / 1e6:.1f} MHz with gain index {gain}")


class Tuner:
    """Knows what is in the registers that hold more than our fields, so that a write changes nothing else."""

    def __init__(self, group_value, port_value):
        self.group_value, self.port_value = group_value, port_value     # GROUP_REG and PORT_REG as stock left them

    def write_words(self, hz, gain) -> tuple[int, list[int], float]:
        """(antenna switch word, register writes in the order they must happen, LO in Hz)."""
        band = nearest_band(hz)
        lo_code = round(hz / LO_STEP_HZ)
        words = []
        group_value = self.group_value & ~(0x30 | TX_ENABLE) | band.group << 4
        if self.group_value != group_value:
            self.group_value = group_value
            words.append(write_word(GROUP_REG, group_value))
        words.append(write_word(GAIN_REG, GAIN_CODES[gain]))
        words.append(write_word(PORT_REG, self.port_value & ~0x1FF | band.port))
        words.append(write_word(LO_REG, lo_code))       # last: a port write without it leaves the receiver deaf
        return antenna_word(band.antenna), words, lo_code * LO_STEP_HZ
