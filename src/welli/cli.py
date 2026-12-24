"""The welli command. Every subcommand takes the phone over first if needed. The only module that joins the phone to
the apps."""
import argparse
import contextlib
import os
import sys
import time
from datetime import datetime

import numpy as np

from . import calibration
from .apps.cells import read_cells
from .apps.recorder import record
from .apps.rtltcp import RtlTcp
from .apps.spyserver import SpyServer
from .apps.sweep import peaks, sweep, write_csv
from .phone import PhoneError, boot, pmic
from .phone.receiver import CAPTURE_RATE, Receiver
from .radio import DEFAULT_GAIN, GAINS, MAX_HZ, MIN_HZ
from .terminal import StatusLine, describe_problems, describe_signal


SETTLE_SECONDS = 0.02       # after a tune, before a snapshot
MIN_SWEEP_MHZ = 0.2         # narrower holds no signal the sweep would list


# Commands

def open_receiver(link) -> Receiver:
    return Receiver(link, calibration.load().clock_ppm)


def run_up(link, args):
    print("the phone is ready")


def run_status(link, args):
    info, radio = link.info(), open_receiver(link)
    radio.tune(radio.freq)
    time.sleep(SETTLE_SECONDS)
    iq = radio.snapshot(25600)
    rms = np.sqrt(np.mean(np.abs(iq - iq.mean()) ** 2))
    print(f"the phone is ready, CPU at {info['cpu_hz'] / 1e6:.0f} MHz")
    print(f"receiver: {'on' if rms > 1 else 'SILENT'}, level {rms:.0f} at {radio.freq / 1e6:g} MHz "
          "(about 22 is noise only, a cell nearby gives hundreds)")


def run_reset(link, args):
    pmic.reset(link)
    print("the phone restarts; the next command takes it over again")


def run_listen(link, args):
    radio, line = open_receiver(link), StatusLine()
    radio.freq, radio.gain = args.mhz * 1e6, args.gain
    if args.rtl_tcp:
        server = RtlTcp(radio, args.port or 1234, log=line.log)
        print(f"rtl_tcp server on 127.0.0.1:{server.port}, for GQRX and others")
    else:
        server = SpyServer(radio, args.port or 5555, auto_gain=args.auto_gain, log=line.log)
        print(f"In SDR++ choose the source SpyServer, address 127.0.0.1, port {server.port}, and press play")
    print("Ctrl-C stops", flush=True)
    try:
        show_server(server, link, line)
    except KeyboardInterrupt:
        pass
    finally:
        line.clear()
        server.close()
        print(describe_problems(radio.stop()))      # also ends a stream a client left running


def show_server(server, link, line):
    """The status line, until Ctrl-C."""
    seen = dropped = 0
    while True:
        time.sleep(0.5)
        feed = server.feed
        new, new_dropped = feed.samples - seen, feed.dropped - dropped
        seen, dropped = feed.samples, feed.dropped
        if not feed.is_running or feed.latest is None:
            line.show("waiting for a program to connect and play")
            continue
        text = f"{describe_signal(feed.latest)}   lost {link.counters['lost']}"
        if new_dropped > 0:
            text += f"   COMPUTER TOO SLOW, {new_dropped / new:.0%} dropped"
        line.show(text)


def run_record(link, args):
    path = args.file or f"{args.mhz:g}MHz_{datetime.now():%Y%m%d_%H%M%S}.sigmf-data"
    line = StatusLine()

    def show(block, share):
        if line.is_due():
            line.show(f"{share:4.0%}   {describe_signal(block)}")

    with streaming(link, args.mhz, args.gain) as (radio, stats):
        n = record(radio, path, args.seconds, args.decimate, show)
        line.clear()
    print(f"{path}: {n} samples at {radio.rate / args.decimate / 1e6:g} Msps, {describe_problems(stats)}")


def run_sweep(link, args):
    line = StatusLine()

    def show(hz):
        if line.is_due():
            line.show(f"{hz / 1e6:.0f} of {args.start:g}-{args.stop:g} MHz")

    with streaming(link, args.start, args.gain) as (radio, stats):
        freqs, db = sweep(radio, args.start * 1e6, args.stop * 1e6, calibration.load(), show)
        line.clear()
    if args.csv:
        write_csv(args.csv, freqs, db)
    carriers = peaks(freqs, db)
    print(f"{args.start:g}-{args.stop:g} MHz: signals found: {len(carriers)}, {describe_problems(stats)}")
    for hz, over, width in carriers:
        print(f"{hz / 1e6:9.3f} MHz  +{over:4.1f} dB  {width / 1e3:6.0f} kHz wide")


def run_cells(link, args):
    radio, line = open_receiver(link), StatusLine()
    for mhz in args.mhz:
        radio.tune(mhz * 1e6, args.gain)
        time.sleep(SETTLE_SECONDS)
        cells = read_cells(radio.snapshot, CAPTURE_RATE,
                           lambda done, of: line.show(f"{mhz:g} MHz: capture {done + 1} of {of}"))
        line.clear()
        for cell in cells:
            print(f"{mhz:9.3f} MHz  cell {cell.pci:3d}  {cell.mib.bandwidth_rb / 5:4.3g} MHz wide  "
                  f"{cell.mib.ports} antennas  SNR {cell.snr_db:5.1f} dB  {cell.offset_hz / mhz:+.1f} ppm")
        if not cells:
            print(f"{mhz:9.3f} MHz  no LTE cell")


@contextlib.contextmanager
def streaming(link, mhz, gain):
    """(radio, stats): a radio past the blocks captured before the setting took effect; stats is filled at the end."""
    radio, stats = open_receiver(link), {}
    radio.freq, radio.gain = mhz * 1e6, gain
    radio.start()                   # tunes: tag 1
    try:
        if not any(block.tag >= 1 for block in radio.blocks()):
            raise OSError("the phone ended the stream")
        yield radio, stats
    except BaseException:
        with contextlib.suppress(OSError):      # of an unplugged phone: the first error says more
            radio.stop()
        raise
    stats |= radio.stop()


# Command line

def megahertz(text) -> float:
    mhz = float(text)
    if not MIN_HZ <= mhz * 1e6 <= MAX_HZ:
        raise argparse.ArgumentTypeError(f"{text} MHz is outside {MIN_HZ // 10**6}-{MAX_HZ // 10**6} MHz")
    return mhz


def gain_index(text) -> int:
    index = int(text)
    if not 0 <= index < GAINS:
        raise argparse.ArgumentTypeError(f"the gain goes from 0 to {GAINS - 1}")
    return index


def positive(number_type):
    def convert(text):
        value = number_type(text)
        if not value > 0:
            raise argparse.ArgumentTypeError("must be more than 0")
        return value
    convert.__name__ = number_type.__name__     # argparse names it in its message
    return convert


def make_parser():
    parser = argparse.ArgumentParser(prog="welli", description="A Nokia 225 4G as a radio receiver.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def add(name, run, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(run=run)
        return command

    def add_gain(command):
        command.add_argument("--gain", type=gain_index, default=DEFAULT_GAIN, metavar="N",
                             help=f"0 to {GAINS - 1}, about 1 dB each (default {DEFAULT_GAIN})")

    listen = add("listen", run_listen, "receive with SDR++, SDR# or an rtl_tcp program")
    listen.add_argument("mhz", type=megahertz, nargs="?", default=945.2, help="where to start (default 945.2)")
    add_gain(listen)
    listen.add_argument("--port", type=int, help="default 5555, with --rtl-tcp 1234")
    kind = listen.add_mutually_exclusive_group()
    kind.add_argument("--auto-gain", action="store_true", help="lower the gain while the signal is too strong")
    kind.add_argument("--rtl-tcp", action="store_true", help="serve rtl_tcp programs (GQRX, rtl_433) instead of SDR++")

    recording = add("record", run_record, "record to a file")
    recording.add_argument("mhz", type=megahertz)
    recording.add_argument("file", nargs="?", help=".sigmf-data, .cs16 or a FIFO (default: named after the frequency)")
    recording.add_argument("--seconds", type=positive(float), default=5, metavar="S", help="default 5")
    recording.add_argument("--decimate", type=positive(int), default=1, metavar="N", help="7.68 Msps / N (default 1)")
    add_gain(recording)

    sweeping = add("sweep", run_sweep, "list the signals in a frequency range; it must include some empty spectrum")
    sweeping.add_argument("start", type=megahertz, help="MHz")
    sweeping.add_argument("stop", type=megahertz, help="MHz")
    sweeping.add_argument("--csv", metavar="FILE", help="also write the spectrum, in rtl_power's format")
    add_gain(sweeping)

    cells = add("cells", run_cells, "read the LTE cells on these frequencies")
    cells.add_argument("mhz", type=megahertz, nargs="+", help="the middle of a carrier, e.g. 1815 (see sweep)")
    add_gain(cells)

    add("status", run_status, "check that the receiver works")
    add("up", run_up, "only take the phone over")
    add("reset", run_reset, "restart the phone, e.g. to load new firmware")
    return parser


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    if args.command == "sweep" and args.stop - args.start < MIN_SWEEP_MHZ:
        parser.error(f"sweep: the start must be below the stop, by at least {MIN_SWEEP_MHZ} MHz")
    try:
        args.run(boot.up(), args)
    except KeyboardInterrupt:
        sys.exit("\nstopped")
    except BrokenPipeError:         # `welli sweep ... | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (OSError, PhoneError) as error:
        sys.exit(f"\nwelli: {error}")


if __name__ == "__main__":
    main()
