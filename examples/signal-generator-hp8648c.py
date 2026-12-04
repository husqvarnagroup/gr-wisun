#!/usr/bin/env python3
#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""Set an HP 8648C signal generator to a CW signal; signal generator command for gr-wisun-rssi-calibration.

The generator is reached through a Prologix GPIB-USB controller. Standard library only.

With --model, prints the generator's *IDN? reply instead, or DEFAULT_MODEL if it does not
answer, and exits with 0. With --rf-off, switches the RF output off and returns the generator
to local control (front panel).

Exit codes: 0 CW signal on as asked (RF output off with --rf-off), 2 invalid argument,
3 communication failure, 4 setting not confirmed by the generator.
"""

import argparse
import contextlib
import os
import select
import sys
import time
import tty

FREQUENCY_RANGE_MHZ = (0.009, 3200)
# the instrument goes up to +13 dBm; never above 0 dBm, the hard limit of gr-wisun-rssi-calibration, so
# that a mistake there or here does not destroy an SDR input
AMPLITUDE_RANGE_DBM = (-136, 0)
DEFAULT_CONNECTION = "/dev/ttyUSB0,18"
DEFAULT_MODEL = "HP 8648C"
READ_TIMEOUT_S = 1
# a port that stays quiet this long has no stale replies left
QUIET_S = 0.2
# GPIB access is occasionally unreliable: set, read back, retry
ATTEMPTS = 3
RETRY_DELAY_S = 0.1
FREQUENCY_TOLERANCE_HZ = 10
AMPLITUDE_TOLERANCE_DB = 0.05

EXIT_COMMUNICATION = 3
EXIT_NOT_CONFIRMED = 4


class CommunicationError(Exception):
    """No (sensible) reply from the controller or the generator."""


class NotConfirmedError(Exception):
    """The generator does not report the setting asked for."""


class Prologix:
    """Prologix GPIB-USB controller, through its serial port (raw, no pyserial)."""

    def __init__(self, port, address):
        """Open the port and set the controller up for the instrument at the GPIB address."""
        try:
            self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            raise CommunicationError(f"cannot open {port}: {e}") from e
        tty.setraw(self.fd)
        # replies to read requests of an earlier process can still be on their way
        self.drain()
        # ++savecfg 0 first, so that the settings after it are not written to the EEPROM
        for command in ("++savecfg 0", "++mode 1", f"++addr {address}", "++auto 0", "++eoi 1", "++eos 2",
                        "++read_tmo_ms 500", "++ifc"):
            self.write(command)

    def close(self):
        """Close the port."""
        os.close(self.fd)

    def write(self, command):
        """Send a controller command or, without `++`, a command to the instrument."""
        data = (command + "\n").encode()
        while data:
            select.select([], [self.fd], [], READ_TIMEOUT_S)
            with contextlib.suppress(BlockingIOError):
                data = data[os.write(self.fd, data):]

    def read_line(self):
        """Read one reply line."""
        line = b""
        deadline = time.monotonic() + READ_TIMEOUT_S
        while not line.endswith(b"\n"):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CommunicationError("no reply from the signal generator (timeout)")
            select.select([self.fd], [], [], remaining)
            # select may report readable and read still find nothing
            with contextlib.suppress(BlockingIOError):
                line += os.read(self.fd, 256)
        return line.decode(errors="replace").strip()

    def drain(self):
        """Discard input until the port stays quiet."""
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            readable, _, _ = select.select([self.fd], [], [], QUIET_S)
            if not readable:
                return
            with contextlib.suppress(BlockingIOError):
                os.read(self.fd, 4096)

    def query(self, command):
        """Send a query and read its reply; the HP 8648C ends replies with LF, not EOI."""
        self.write(command)
        self.write("++read 10")
        return self.read_line()


def set_cw(gpib, frequency_hz, amplitude_dbm):
    """Set the CW signal and switch the RF output on; read it back."""
    identity = gpib.query("*IDN?")
    if "8648C" not in identity:
        raise CommunicationError(f"not an HP 8648C: '{identity}'")
    # one modulation at most can be on; none is wanted
    gpib.write(":AM:STAT OFF;:FM:STAT OFF;:PM:STAT OFF")
    gpib.write(f":FREQ:CW {frequency_hz:.0f} HZ")
    gpib.write(f":POW:AMPL {amplitude_dbm:.1f} DBM")
    gpib.write(":OUTP:STAT ON")
    reply = gpib.query(":FREQ:CW?;:POW:AMPL?;:OUTP:STAT?")
    try:
        frequency, amplitude, output = reply.split(";")
        frequency, amplitude, output = float(frequency), float(amplitude), int(output)
    except ValueError as e:
        raise CommunicationError(f"unexpected reply '{reply}'") from e
    error = gpib.query(":SYST:ERR?")
    if not error.startswith("+0"):
        raise NotConfirmedError(f"generator reports error {error}")
    if (abs(frequency - frequency_hz) > FREQUENCY_TOLERANCE_HZ
            or abs(amplitude - amplitude_dbm) > AMPLITUDE_TOLERANCE_DB or output != 1):
        raise NotConfirmedError(f"generator reports {frequency:.0f} Hz, {amplitude:.1f} dBm, RF output "
                                f"{'on' if output else 'off'}")


def rf_off(gpib):
    """Switch the RF output off and read it back; then return the generator to local control."""
    gpib.write(":OUTP:STAT OFF")
    state = gpib.query(":OUTP:STAT?")
    if state != "0":
        raise NotConfirmedError(f"generator reports RF output state '{state}'")
    error = gpib.query(":SYST:ERR?")
    if not error.startswith("+0"):
        raise NotConfirmedError(f"generator reports error {error}")
    gpib.write("++loc")


def model(port, address):
    """Return the generator's *IDN? reply, or DEFAULT_MODEL if there is none."""
    try:
        gpib = Prologix(port, address)
    except CommunicationError:
        return DEFAULT_MODEL
    try:
        return gpib.query("*IDN?") or DEFAULT_MODEL
    except CommunicationError:
        return DEFAULT_MODEL
    finally:
        gpib.close()


def ranged(low, high):
    """Return an argparse type for a float within [low, high]."""
    def parse(text):
        value = float(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{value:g} is not within {low:g} … {high:g}")
        return value
    return parse


def parse_connection(text):
    """Parse `PORT[,GPIB_ADDRESS]`; the address defaults to that of DEFAULT_CONNECTION."""
    port, _, address = text.rpartition(",")
    if not port:
        port, address = text, DEFAULT_CONNECTION.rpartition(",")[2]
    if not address.isdigit() or not 0 <= int(address) <= 30:
        raise argparse.ArgumentTypeError(f"invalid GPIB address '{address}'")
    return port, int(address)


def main():
    """Parse the command line and set the generator; return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--frequency", type=ranged(*FREQUENCY_RANGE_MHZ), help="Frequency [MHz]")
    parser.add_argument("--amplitude", type=ranged(*AMPLITUDE_RANGE_DBM), help="Amplitude [dBm]")
    parser.add_argument("--connection", type=parse_connection, default=DEFAULT_CONNECTION,
                        help="Prologix serial port and GPIB address, as PORT[,GPIB_ADDRESS]")
    parser.add_argument("--model", action="store_true", help="Print the generator model and exit")
    parser.add_argument("--rf-off", action="store_true",
                        help="Switch the RF output off and return the generator to local control")
    args = parser.parse_args()
    port, address = args.connection
    if args.model:
        print(model(port, address))
        return 0
    if not args.rf_off and (args.frequency is None or args.amplitude is None):
        parser.error("--frequency and --amplitude are required")

    try:
        gpib = Prologix(port, address)
    except CommunicationError as e:
        sys.stderr.write(f"ERROR: {e}\n")
        return EXIT_COMMUNICATION
    try:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                if args.rf_off:
                    rf_off(gpib)
                else:
                    set_cw(gpib, args.frequency * 1e6, args.amplitude)
            except (CommunicationError, NotConfirmedError) as e:
                sys.stderr.write(f"attempt {attempt}/{ATTEMPTS}: {e}\n")
                failure = e
                time.sleep(RETRY_DELAY_S)
                gpib.drain()
            else:
                return 0
        sys.stderr.write(f"ERROR: could not {'switch off' if args.rf_off else 'set'} the signal generator\n")
        return EXIT_NOT_CONFIRMED if isinstance(failure, NotConfirmedError) else EXIT_COMMUNICATION
    finally:
        gpib.close()


if __name__ == "__main__":
    sys.exit(main())
