"""The phone's USB devices, the only user of pyusb. A port has write(data) and read(timeout_ms) -> bytes, b"" on a
timeout; everything it raises is an OSError."""
import contextlib
import errno

import usb.core
import usb.util

from . import PhoneError, wire

PID_STORAGE = 0x4D01        # normal boot: mass storage, no DIAG
BOOT_WINDOW_EP_OUT = 0x04
SET_CONTROL_LINE_STATE = 0x22
WRITE_TIMEOUT = 2000        # ms


def find(**wanted):
    try:
        return usb.core.find(idVendor=wire.USB_VID, **wanted)
    except usb.core.NoBackendError:
        raise PhoneError("the system library libusb-1.0 is missing (see README)") from None


def is_stub(device) -> bool:
    """1782:4d00 is also the stock kernel's boot window (EP 0x83/0x04); the stub (and the BROM) has EP 0x06."""
    endpoints = [e.bEndpointAddress for interface in device[0] for e in interface]
    return device.idProduct == wire.USB_PID and wire.EP_OUT in endpoints


class StubPort:
    """The stub's bulk pair. A timeout is not an error: the device is never reset or re-enumerated."""

    def __init__(self):
        self._open()

    def _open(self):
        device = find(custom_match=is_stub)
        if device is None:
            raise OSError("no welli device (1782:4d00)")
        device.set_configuration()          # the stub sets its bulk endpoints up on this request
        usb.util.claim_interface(device, 0)
        self.device = device

    def write(self, data):
        """Every exchange starts here, so a phone that was unplugged and is back is opened again here."""
        try:
            self.device.write(wire.EP_OUT, data, WRITE_TIMEOUT)
        except usb.core.USBError as error:
            if error.errno != errno.ENODEV:
                raise
            self._open()
            self.device.write(wire.EP_OUT, data, WRITE_TIMEOUT)

    def read(self, timeout_ms):
        try:
            return self.device.read(wire.EP_IN, 0x10000, timeout_ms)
        except usb.core.USBTimeoutError:
            return b""


class StockPort:
    """One vendor bulk pair of the stock firmware. ValueError when the interface does not have one."""

    def __init__(self, device, interface):
        bulk = [e for e in interface if usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK]
        self.ep_in, = (e for e in bulk if e.bEndpointAddress & 0x80)
        self.ep_out, = (e for e in bulk if not e.bEndpointAddress & 0x80)
        self.is_boot_window = (device.idProduct == wire.USB_PID
                               and self.ep_out.bEndpointAddress == BOOT_WINDOW_EP_OUT)
        number = interface.bInterfaceNumber
        usb.util.claim_interface(device, number)
        # Mocor opens a vendor port on this request; the value is OUT endpoint number << 8 | DTR
        with contextlib.suppress(usb.core.USBError):
            device.ctrl_transfer(0x21, SET_CONTROL_LINE_STATE, (self.ep_out.bEndpointAddress & 0xF) << 8 | 1, number)

    def write(self, data):
        self.ep_out.write(data, WRITE_TIMEOUT)

    def read(self, timeout_ms) -> bytes:
        try:
            return bytes(self.ep_in.read(0x4000, timeout_ms))
        except usb.core.USBTimeoutError:
            return b""


def stock_devices() -> list:
    """The BROM is left out with the stub, whose descriptor it shares: three 7E bytes would start a download."""
    return [device for device in find(find_all=True) if device.idProduct != PID_STORAGE and not is_stub(device)]


def stock_ports(device):
    try:
        configuration = device.get_active_configuration()
    except usb.core.USBError:       # not configured yet
        device.set_configuration()
        configuration = device.get_active_configuration()
    for interface in configuration:
        try:
            yield StockPort(device, interface)
        except (ValueError, usb.core.USBError):
            pass                    # no bulk pair, or busy
