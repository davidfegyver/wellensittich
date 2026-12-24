"""Reads the LTE cells on the frequency a radio is tuned to."""
from ..dsp.lte import Cell, find_cells

SECONDS = 0.05          # per capture: a cell sends its message every 10 ms and a new one every 40
CAPTURES = 6            # neighbours on one frequency take turns at being readable
MIN_READ = 2            # times the same: up to 360 decoding attempts per capture against a 16-bit checksum, so chance
                        # can pass a wrong message about once in 200 captures


def read_cells(capture, rate, progress=lambda done, of: None) -> list[Cell]:
    """The cells that were read at least MIN_READ times, each as at its best, strongest first. capture(n) returns n
    samples without a gap. Calls progress(captures done, CAPTURES) before every capture."""
    sightings = {}
    for done in range(CAPTURES):
        progress(done, CAPTURES)
        for cell in find_cells(capture(round(SECONDS * rate)), rate):
            if cell.mib:
                sightings.setdefault((cell.pci, cell.mib.bandwidth_rb, cell.mib.ports), []).append(cell)
    cells = [max(same, key=lambda cell: cell.snr_db) for same in sightings.values() if len(same) >= MIN_READ]
    return sorted(cells, key=lambda cell: -cell.snr_db)
