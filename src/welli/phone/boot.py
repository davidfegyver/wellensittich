"""From whatever state the phone is in to a Link: attach to a running stub, or take the stock firmware over."""
import errno
import time
from pathlib import Path

from . import PhoneError, ports
from .diag import DIAG_MODE_REQUEST, Diag, DiagError
from .link import Link, LinkError
from .takeover import takeover

IMAGE = Path(__file__).parents[1] / "data" / "welli.bin"     # built by make -C firmware


class BootError(PhoneError):
    pass


def up(log=print) -> Link:
    if link := attach():
        return link
    if not IMAGE.exists():
        raise BootError("the firmware is missing: download or build it (see README)")
    takeover(wait_for_diag(log), IMAGE.read_bytes(), log)
    return wait_for_stub(log)


def attach() -> Link | None:
    """Link to a stub that already runs."""
    try:
        link = Link(ports.StubPort())
        link.info()
        return link
    except LinkError as error:      # it answers, but not as we expect
        raise BootError(f"{error}: pull the battery and start again") from error
    except OSError as error:        # no device or no answer
        raise_if_forbidden(error)
        if error.errno == errno.EBUSY:
            raise BootError("another program is using the phone, maybe a welli that still runs") from error
        return None


def wait_for_diag(log, timeout=120.0) -> Diag:
    """Wait for the stock phone. A charger boot first shows a 5 s window that must be asked for DIAG mode; the phone
    echoes the request and enumerates again, with DIAG on one of its ports."""
    log("waiting for the phone: plug the cable into the switched-off phone, no key held")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for device in ports.stock_devices():
            try:
                if diag := open_diag(device, log):
                    return diag
            except OSError as error:        # vanished mid-handshake
                raise_if_forbidden(error)
        time.sleep(0.2)
    raise BootError("no phone found: battery out and in, leave it off, start again and then plug in USB")


def open_diag(device, log) -> Diag | None:
    """Each request goes only where it is known to be harmless: the mode request to the boot window, the version request
    to everything else."""
    for port in ports.stock_ports(device):
        if port.is_boot_window:
            port.write(DIAG_MODE_REQUEST)
            if DIAG_MODE_REQUEST in port.read(200):
                log("boot window: asked for DIAG mode")
            continue
        diag = Diag(port)
        try:
            diag.version(timeout=0.5)
            return diag
        except DiagError:       # not the DIAG interface
            pass
    return None


def wait_for_stub(log, timeout=20.0) -> Link:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.2)
        if link := attach():
            log("our firmware is running")
            return link
    if ports.stock_devices():
        raise BootError("the stock device is still there: the jump did not happen")
    raise BootError("no stub after the jump: power-cycle the phone")


def raise_if_forbidden(error: OSError):
    if error.errno == errno.EACCES:
        raise BootError("no permission to open the phone: install udev/70-welli.rules (see README)") from error
