"""Recording: interleaved little-endian int16 to a `.cs16` file, a FIFO, or SigMF (`x.sigmf-data`, which also gets
its `x.sigmf-meta`)."""
import json
from datetime import datetime, timezone
from pathlib import Path

from ..dsp.encode import to_s16
from ..dsp.stages import OutputChain
from ..radio import Radio


def record(radio: Radio, path, seconds: float, decimation: int, progress=lambda block, share: None) -> int:
    """Writes `seconds` of a started, tuned radio. Returns the number of samples written. Calls
    progress(raw block, share done) for every block. OSError when the stream ends early; what was
    recorded until then stays."""
    path = Path(path)
    chain = OutputChain(decimation)
    rate = radio.rate / decimation
    started = datetime.now(timezone.utc)
    wanted, written = seconds * rate, 0
    with open(path, "wb") as f:
        if path.suffix == ".sigmf-data":    # first: a recording that is interrupted needs it as well
            meta = sigmf_meta(rate, radio.freq, started)
            path.with_suffix(".sigmf-meta").write_text(json.dumps(meta, indent=1))
        for block in radio.blocks():
            iq = chain(block).iq
            iq = iq[:int(min(wanted - written, len(iq)))]
            f.write(to_s16(iq))
            written += len(iq)
            progress(block, written / wanted)
            if written > wanted - 1:
                break
    if written <= wanted - 1:
        raise OSError(f"the phone ended the stream after {written / rate:.1f} s, {path} is incomplete")
    return written


def sigmf_meta(rate, freq, started) -> dict:
    return {
        "global": {"core:datatype": "ci16_le", "core:sample_rate": rate, "core:version": "1.0.0"},
        "captures": [{
            "core:sample_start": 0,
            "core:frequency": freq,
            "core:datetime": started.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }],
        "annotations": [],
    }
