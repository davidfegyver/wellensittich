# wellensittich 🦜

> **Turn your Nokia 225 4G into a radio receiver using `welli`**

The `Unisoc UMS9117` chip inside this phone has some pretty cool features, and it allows us to experiment with it by writing our own code.

(A)I discovered that the phone can save the raw signal of its radio to memory, and that its diagnostic features can be used to load a small program that sends it over USB.

## What it can do

- delivers 7.68 million samples per second, 16-bit I/Q
- works with SDR++ and SDR# (SpyServer), GQRX and others (rtl_tcp)
- also does recordings, spectrum sweeps and reads LTE cells

It hears best where the phone has a filter and an amplifier:

| MHz                  | What is there (in Europe)                                 |
| -------------------- | --------------------------------------------------------- |
| 758-788, 791-821     | LTE and 5G                                                |
| 869-894              | short-range devices; mobile networks in the Americas      |
| 925-960              | GSM, 3G, LTE                                              |
| 1805-1880            | GSM, LTE                                                  |
| 2110-2170            | 3G, LTE, 5G                                               |
| 2300-2435            | LTE in some countries, the lower Wi-Fi channels           |
| 2480-2620, 2620-2690 | LTE; no signal has been confirmed in the second range yet |

Other frequencies from 300 to 3200 MHz can be tuned, but you will mostly hear nothing. FM radio and aircraft don't work.

## What you need

- A **Nokia 225 4G** with the Unisoc UMS9117 chip. For now, only the `MOCOR_20A_MP_W22.04.6_P5` firmware is supported, others may follow!
- **Linux**, Python 3.10 or newer, [uv](https://docs.astral.sh/uv/) and libusb (`libusb` on Arch, `libusb-1.0-0` on
  Debian and Ubuntu).

## Install

```bash
git clone https://github.com/davidfegyver/wellensittich
cd wellensittich
uv sync

# the program for the phone
curl -fL -o src/welli/data/welli.bin https://github.com/davidfegyver/wellensittich/releases/latest/download/welli.bin

# lets you open the phone without root, once
sudo cp udev/70-welli.rules /etc/udev/rules.d/ && sudo udevadm control --reload
```

To build the phone's program yourself, install `arm-none-eabi-gcc` and run `make -C firmware` instead of the `curl` line.

## Start

1. Unplug USB. Take the battery out and put it back in. Do not switch the phone on.
2. Run `uv run welli status`.
3. Plug USB in. After about half a minute it should say that the phone is ready.

To get your normal phone back, take the battery out.

### Listen with SDR++

```bash
uv run welli listen 945.2
```

In SDR++ choose the source **SpyServer**, address `127.0.0.1`, port `5555`, and press play. For GQRX and other rtl_tcp programs add `--rtl-tcp` and use port `1234`.

### All commands

| Command                          | What it does                                                                |
| -------------------------------- | --------------------------------------------------------------------------- |
| `welli status`                   | checks that the receiver works                                              |
| `welli listen 945.2`             | serves SDR++, SDR# or, with `--rtl-tcp`, other programs                     |
| `welli record 945.2 --seconds 5` | records to a SigMF file, or to bare samples if you name it `something.cs16` |
| `welli sweep 925 960`            | lists the signals in a range; `--csv FILE` also saves the spectrum          |
| `welli cells 947.5 1815`         | reads the LTE cells centred there: ID, width, antennas, signal              |
| `welli up`                       | only gets the phone ready                                                   |
| `welli reset`                    | restarts the phone without touching the battery                             |

Put `uv run` in front of each command. `uv run welli COMMAND --help` lists the options.

## Set your phone's clock

Every phone's clock is a little off, so signals appear slightly beside their real frequency. Run `welli cells` on an LTE frequency near you and put the `ppm` number it prints into `clock_ppm` in `src/welli/data/cal.json`. The value in there belongs to my phone.

## How it works

```mermaid
flowchart LR
  A[Radio chip] --> B[welli.bin on the phone]
  B -->|USB| C[welli on the computer]
  C --> D[SDR++ / rtl_tcp]
  C --> E[Recordings]
  C --> F[Sweeps and LTE cells]
```

The phone starts its normal software first, because that switches the radio on. `welli` then uses the phone's own diagnostic features to load its program into free memory and jump into it.

| Folder               | What is in it                                       |
| -------------------- | --------------------------------------------------- |
| `firmware/`          | the program for the phone, in C, under 4 KB         |
| `src/welli/phone/`   | getting the phone ready, USB, tuning                |
| `src/welli/dsp/`     | signal processing                                   |
| `src/welli/apps/`    | servers, recorder, sweep, cell reader               |
| `src/welli/radio.py` | the interface between the phone and everything else |

## See also

- [fpdoom](https://github.com/ilyakurdyukov/fpdoom): Doom for feature phones
- [spreadtrum_flash](https://github.com/ilyakurdyukov/spreadtrum_flash): firmware dumper for Spreadtrum phones

## Licence

[GPL-3.0-or-later](LICENSE)