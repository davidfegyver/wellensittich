"""What was measured on this phone: `data/cal.json`."""
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

PATH = Path(__file__).parent / "data" / "cal.json"


@dataclass(frozen=True)
class Calibration:
    """The keys of cal.json."""
    clock_ppm: float        # signals appear this much too high
    response: dict          # {"hz": [...], "db": [...]}: baseband magnitude

    def response_db(self, offsets_hz) -> np.ndarray:
        """Receiver magnitude at baseband offsets, dB."""
        return np.interp(offsets_hz, self.response["hz"], self.response["db"])


def load() -> Calibration:
    return Calibration(**json.loads(PATH.read_text()))
