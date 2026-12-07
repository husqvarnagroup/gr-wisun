#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""RSSI calibration: the measured RX gain of an SDR, and its use by the sniffers.

The RX gain is the level of a tone in the SDR's samples [dBFS] less its level at the SDR
input [dBm]. It depends on the SDR (down to its serial number), its settings (centre
frequency, sample rate, bandwidth), the gain and the frequency within the sampled band. One
calibration file holds the measurements for one SDR and one set of settings, on a grid of
channel frequencies and gains; in between, the RX gain is interpolated linearly.

The measurement is made on the SDR's samples rather than at the end of a receive chain: the
channel filters keep a signal's level (qa_receiver_gain pins that), so the RSSI of a channel
in dBm is its RSSI in dBFS less the RX gain, plus whatever fixed attenuation sits ahead of
the SDR input.

Only the standard library is needed, except for `measure_tone`, which imports numpy: the
Python tests run without it.
"""

import contextlib
import csv
import io
import math
import os
import re
import sys
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .sdr import SdrSettings

FORMAT_VERSION = 1

# The signal generator is never set above this, whatever the levels and input attenuation
# asked for: a mistake in either must not destroy an SDR input. Deliberately not an option.
MAX_GENERATOR_AMPLITUDE_DBM = 0

# The tone sits at the channel centre: towards the edges of the sampled band the SDR's
# response can change by several dB within one channel, and the centre is what represents
# the channel there. Only a channel at the centre of the sampled band is measured this
# fraction of the channel spacing above its centre instead, off the DC spike and LO leakage
# and still inside every channel filter's passband.
CW_OFFSET_FRACTION = 0.25

DEFAULT_GAIN_STEP_DB = 10
DEFAULT_TARGET_LEVEL_DBFS = -20
# the level is raised by at most this, so a reading more than this below the target cannot
# be pushed past it
LEVEL_STEP_DB = 10
# a level predicted from a neighbouring point is set this far below the target
PREDICTION_MARGIN_DB = 3
MIN_SNR_DB = 20
# per I/Q component, about -3 dBFS: above this the SDR is close to clipping
OVERLOAD_AMPLITUDE = 0.7
# a capture that clips while the tone itself is far below the overload threshold: another
# signal in the band (a nearby transmitter); captured again this often, this far apart, at the
# same level
CLIP_RETRIES = 3
CLIP_RETRY_DELAY_S = 1
LINEARITY_STEP_DB = 10
# as wide as the signal generator's level accuracy (HP 8648C: +-1 dB), whose 10 dB step the
# check relies on; compression is caught from about 1 dB on
LINEARITY_TOLERANCE_DB = 1.0
# for the duration estimate before anything has been measured
ASSUMED_SECONDS_PER_POINT = 1
LONG_CALIBRATION_S = 300

CSV_COLUMNS = ("channel_frequency_hz", "gain_db", "rx_gain_db", "snr_db")
# frequencies closer than this are the same
FREQUENCY_TOLERANCE_HZ = 1


def cw_frequency(channel_frequency, center_frequency, channel_spacing):
    """Return the frequency of the tone measuring a channel; see CW_OFFSET_FRACTION."""
    if abs(channel_frequency - center_frequency) < channel_spacing / 2:
        return channel_frequency + CW_OFFSET_FRACTION * channel_spacing
    return channel_frequency


class CalibrationError(Exception):
    """A calibration measurement cannot continue."""


def config_dir() -> Path:
    """Return the directory calibration files are kept in (XDG config directory)."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    # the XDG base directory specification says to ignore a relative path
    base = Path(base) if os.path.isabs(base) else Path.home() / ".config"
    return base / "gr-wisun" / "calibration"


def interpolate(x, xs, ys):
    """Interpolate linearly in sorted `xs`; clamp outside them."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect_right(xs, x)
    return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / (xs[i] - xs[i - 1])


def _same(a, b):
    return abs(a - b) < FREQUENCY_TOLERANCE_HZ


@dataclass
class Point:
    """One measurement: the RX gain at one channel frequency and gain."""

    channel_frequency: float
    gain: float
    rx_gain: float
    snr: float


@dataclass
class Calibration:
    """The RX gain of one SDR with one set of settings, over channel frequency and gain."""

    device_label: str
    settings: SdrSettings
    actual_bandwidth: float
    points: list[Point] = field(default_factory=list)
    device_string: str = ""
    created: str = ""
    # of the tone measuring the channel at the centre of the sampled band; see cw_frequency
    cw_offset: float = 0
    # frequency offset of the SDR [ppm] against the signal generator; see sdr_frequency_offset
    frequency_offset: float | None = None
    # informative only: the RX gain does not depend on them
    signal_generator: str = ""
    input_attenuation: float = 0
    target_level: float = DEFAULT_TARGET_LEVEL_DBFS
    linearity_deviation: float | None = None
    path: Path | None = None

    def matches(self, device_label, settings, actual_bandwidth) -> bool:
        """Check whether this calibration is for the given SDR and settings."""
        return (self.device_label == device_label
                and _same(self.settings.center_frequency, settings.center_frequency)
                and _same(self.settings.sample_rate, settings.sample_rate)
                and _same(self.settings.bandwidth, settings.bandwidth)
                and _same(self.actual_bandwidth, actual_bandwidth))

    def frequencies(self) -> list[float]:
        """Return the measured channel frequencies, sorted."""
        return sorted({point.channel_frequency for point in self.points})

    def covers(self, frequencies) -> bool:
        """Check whether all frequencies are within the measured ones (no extrapolation)."""
        measured = self.frequencies()
        return bool(measured) and all(measured[0] - FREQUENCY_TOLERANCE_HZ <= f <= measured[-1] + FREQUENCY_TOLERANCE_HZ
                                      for f in frequencies)

    def rx_gain(self, frequency, gain) -> float:
        """Return the RX gain [dB], interpolated in gain and then in frequency.

        Outside the measured gains the nearest is used; the calibration measures the full
        gain range of the SDR, so that only happens for a gain the SDR does not offer.
        """
        frequencies = self.frequencies()
        values = []
        for f in frequencies:
            points = sorted((p.gain, p.rx_gain) for p in self.points if p.channel_frequency == f)
            values.append(interpolate(gain, [g for g, _ in points], [r for _, r in points]))
        return interpolate(frequency, frequencies, values)

    def rssi_offset(self, frequency, gain, input_attenuation) -> float:
        """Return the offset [dB] that turns an RSSI in dBFS into dBm."""
        return input_attenuation - self.rx_gain(frequency, gain)

    def file_name(self) -> str:
        """Return a descriptive file name: SDR, settings, measured range and grid, creation time.

        With the time in it, no calibration replaces another; which one a sniffer uses is up
        to `best`.
        """
        label = re.sub(r"[^A-Za-z0-9.-]+", "_", self.device_label).strip("_")
        name = (f"{label}_{self.settings.center_frequency / 1e6:.6g}MHz_{self.settings.sample_rate / 1e6:.6g}Msps_"
                f"bw{self.settings.bandwidth / 1e6:.6g}MHz")
        frequencies = self.frequencies()
        if frequencies:
            gains = {p.gain for p in self.points}
            name += (f"_{frequencies[0] / 1e6:.6g}-{frequencies[-1] / 1e6:.6g}MHz_"
                     f"{len(frequencies)}x{len(gains)}")
        with contextlib.suppress(ValueError):
            name += datetime.fromisoformat(self.created).strftime("_%Y-%m-%d_%H:%M")
        return name + ".csv"

    def header(self) -> list[tuple[str, str]]:
        """Return the header entries, as (key, value)."""
        entries = [
            ("format", str(FORMAT_VERSION)),
            ("created", self.created),
            ("device label", self.device_label),
            ("device string", self.device_string),
            ("center frequency [Hz]", f"{self.settings.center_frequency:.0f}"),
            ("sample rate [Hz]", f"{self.settings.sample_rate:.0f}"),
            ("bandwidth [Hz]", f"{self.settings.bandwidth:.0f}"),
            ("actual bandwidth [Hz]", f"{self.actual_bandwidth:.0f}"),
            ("IF gain [dB]", "0"),
            ("BB gain [dB]", "0"),
            ("CW offset at the centre [Hz]", f"{self.cw_offset:.0f}"),
        ]
        if self.frequency_offset is not None:
            entries.append(("SDR frequency offset [ppm]", f"{self.frequency_offset:+.3f}"))
        entries += [
            (None, "informative only (the RX gain does not depend on these):"),
            ("signal generator", self.signal_generator),
            ("input attenuation [dB]", f"{self.input_attenuation:g}"),
            ("target level [dBFS]", f"{self.target_level:g}"),
        ]
        if self.linearity_deviation is not None:
            entries.append(("linearity max deviation [dB]", f"{self.linearity_deviation:.2f}"))
        return entries

    def write(self, stream):
        """Write the calibration: a commented header, then one CSV row per point."""
        stream.write("# gr-wisun RSSI calibration\n")
        stream.write("# RX gain [dB] = tone level [dBFS] - level at the SDR input [dBm]\n")
        stream.write("# RSSI [dBm] = RSSI [dBFS] - RX gain + input attenuation\n")
        for key, value in self.header():
            stream.write(f"# {value}\n" if key is None else f"# {key}: {value}\n")
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for p in sorted(self.points, key=lambda p: (p.channel_frequency, p.gain)):
            writer.writerow([f"{p.channel_frequency:.0f}", f"{p.gain:g}", f"{p.rx_gain:.2f}", f"{p.snr:.1f}"])

    def save(self, directory=None) -> Path:
        """Write the calibration into the calibration directory; return its path."""
        directory = config_dir() if directory is None else Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / self.file_name()
        with open(self.path, "w") as f:
            self.write(f)
        return self.path

    @classmethod
    def read(cls, stream, path=None):
        """Read a calibration written by `write`; raise ValueError if it is not one."""
        header = {}
        rows = []
        for line in stream:
            if line.startswith("#"):
                key, sep, value = line[1:].strip().partition(": ")
                if sep:
                    header[key] = value
            elif line.strip():
                rows.append(line)
        try:
            if int(header["format"]) != FORMAT_VERSION:
                raise ValueError(f"unsupported format {header['format']}")
            reader = csv.DictReader(io.StringIO("".join(rows)))
            points = [Point(float(row["channel_frequency_hz"]), float(row["gain_db"]), float(row["rx_gain_db"]),
                            float(row["snr_db"])) for row in reader]
            linearity = header.get("linearity max deviation [dB]")
            frequency_offset = header.get("SDR frequency offset [ppm]")
            return cls(device_label=header["device label"],
                       settings=SdrSettings(float(header["center frequency [Hz]"]),
                                            float(header["sample rate [Hz]"]),
                                            float(header["bandwidth [Hz]"])),
                       actual_bandwidth=float(header["actual bandwidth [Hz]"]),
                       points=points,
                       device_string=header.get("device string", ""),
                       created=header.get("created", ""),
                       cw_offset=float(header.get("CW offset at the centre [Hz]", 0)),
                       frequency_offset=None if frequency_offset is None else float(frequency_offset),
                       signal_generator=header.get("signal generator", ""),
                       input_attenuation=float(header.get("input attenuation [dB]", 0)),
                       target_level=float(header.get("target level [dBFS]", DEFAULT_TARGET_LEVEL_DBFS)),
                       linearity_deviation=None if linearity is None else float(linearity),
                       path=path)
        except (KeyError, TypeError) as e:
            raise ValueError(f"not a gr-wisun RSSI calibration: {e}") from e


def load(path) -> Calibration:
    """Read a calibration file."""
    with open(path) as f:
        return Calibration.read(f, Path(path))


def matching(device_label, settings, actual_bandwidth, directory=None) -> list[Calibration]:
    """Return all calibrations for the given SDR and settings."""
    directory = config_dir() if directory is None else Path(directory)
    calibrations = []
    for path in sorted(directory.glob("*.csv")):
        try:
            calibration = load(path)
        except (OSError, ValueError) as e:
            sys.stderr.write(f"WARNING: ignoring calibration file '{path}': {e}\n")
            continue
        if calibration.matches(device_label, settings, actual_bandwidth):
            calibrations.append(calibration)
    return calibrations


def best(calibrations, frequencies=None) -> Calibration | None:
    """Return the calibration covering the frequencies with the most points, the newest on a tie."""
    def created(calibration):
        try:
            return datetime.fromisoformat(calibration.created).timestamp()
        except ValueError:
            return 0

    candidates = [c for c in calibrations if frequencies is None or c.covers(frequencies)]
    return max(candidates, key=lambda c: (len(c.points), created(c)), default=None)


def find(device_label, settings, actual_bandwidth, frequencies=None, directory=None) -> Calibration | None:
    """Return the best calibration for the given SDR and settings covering the frequencies, or None."""
    return best(matching(device_label, settings, actual_bandwidth, directory), frequencies)


def select_frequencies(frequencies, steps=None) -> list[float]:
    """Return the frequencies to measure: all, or `steps` of them spread evenly, ends included."""
    frequencies = sorted(set(frequencies))
    if steps is None or steps >= len(frequencies):
        return frequencies
    if steps < 2:
        raise ValueError("at least 2 frequency steps are needed to cover more than one channel")
    n = len(frequencies)
    return [frequencies[round(i * (n - 1) / (steps - 1))] for i in range(steps)]


def gain_steps(start, stop, steps=None, step_db=DEFAULT_GAIN_STEP_DB) -> list[float]:
    """Return the gains to measure, highest first, spread evenly with both ends.

    `steps` of them, or else as few as keep them at most `step_db` apart.
    """
    if stop <= start:
        return [stop]
    if steps is None:
        if step_db <= 0:
            raise ValueError("the gain step has to be positive")
        steps = math.ceil((stop - start) / step_db - 1e-9) + 1
    if steps < 2:
        raise ValueError("at least 2 gain steps are needed to cover the gain range")
    return [round(stop - i * (stop - start) / (steps - 1), 1) for i in range(steps)]


def generator_amplitude(level, input_attenuation) -> float:
    """Return the generator amplitude [dBm] for a level at the SDR input; refuse one above the limit."""
    amplitude = level + input_attenuation
    if amplitude > MAX_GENERATOR_AMPLITUDE_DBM + 1e-9:
        raise CalibrationError(f"signal generator amplitude {amplitude:.1f}\u202fdBm (level {level:.1f}\u202fdBm + "
                               f"{input_attenuation:g}\u202fdB input attenuation) exceeds the hard limit of "
                               f"{MAX_GENERATOR_AMPLITUDE_DBM}\u202fdBm")
    return amplitude


def starting_level(target_level, start_level, neighbour_rx_gain=None, previous_rx_gain=None) -> float:
    """Return the level [dBm at the SDR input] to start a point at.

    Predicted from the RX gain of the neighbouring frequency at the same gain, or else of the
    same frequency at the previous gain (corrected for the gain step by the caller), with a
    margin below the target. Without either, it is the start level - only for the very first
    point. Never below the start level.
    """
    for rx_gain in (neighbour_rx_gain, previous_rx_gain):
        if rx_gain is not None:
            return max(start_level, target_level - rx_gain - PREDICTION_MARGIN_DB)
    return start_level


def next_level(level, tone_level, target_level) -> float | None:
    """Return the next level to try, or None if the tone is close enough below the target.

    Only ever raises the level, by LEVEL_STEP_DB, and only while the tone is more than that
    below the target: for a linear receiver it cannot end up above the target.
    """
    if tone_level >= target_level - LEVEL_STEP_DB:
        return None
    return level + LEVEL_STEP_DB


def compression_possible(tone_level, target_level) -> bool:
    """Check whether a tone is close enough to the target level for the linearity check to tell anything.

    A tone far below the target, where the level was capped, cannot compress the receiver;
    checking it would only test the signal generator's level steps.
    """
    return tone_level >= target_level - LEVEL_STEP_DB


def linearity_deviation(level_a, tone_level_a, level_b, tone_level_b) -> float:
    """Return how far the step in tone level [dB] deviates from the step in input level [dB]."""
    return (tone_level_a - tone_level_b) - (level_a - level_b)


def estimate_duration(n_points, seconds_per_point=ASSUMED_SECONDS_PER_POINT) -> float:
    """Return the expected duration [s] of a calibration with the given number of points."""
    return n_points * seconds_per_point


def format_duration(seconds) -> str:
    """Return a duration in minutes and seconds."""
    seconds = round(seconds)
    return f"{seconds // 60}\u202fmin {seconds % 60:02d}\u202fs" if seconds >= 60 else f"{seconds}\u202fs"


@dataclass
class ToneMeasurement:
    """Level and quality of a tone in a block of samples."""

    level: float      # dBFS, mean |x|^2 as rssi_tag_cc computes it
    snr: float        # dB, tone against the noise in the same bins
    frequency: float  # Hz, offset of the tone from the centre frequency, interpolated between bins
    peak: float       # largest I or Q magnitude, full scale 1

    def overloaded(self) -> bool:
        """Check whether the SDR is close to clipping."""
        return self.peak > OVERLOAD_AMPLITUDE

    def overloaded_by_tone(self) -> bool:
        """Check whether the tone itself may be what overloads the SDR, rather than another signal.

        Only a tone within 6 dB of the overload threshold can be; with a weaker one (at the
        default target level, -20 dBFS against about -3), the overload comes from something
        else in the band.
        """
        return self.overloaded() and self.level >= 20 * math.log10(OVERLOAD_AMPLITUDE / 2)


# bins either side of the peak summed for the tone: the Blackman-Harris main lobe is +-4
TONE_BINS = 5
# bins around 0 Hz excluded from the peak search, against the DC spike
DC_BINS = 5


def measure_tone(samples, sample_rate, offset_hz, search_hz) -> ToneMeasurement:
    """Measure the tone nearest `offset_hz` (from the centre frequency) within +-`search_hz`.

    The power of the tone is summed over its main lobe in a Blackman-Harris windowed FFT and
    normalized to the window, which gives the mean |x|^2 of the tone alone, independent of
    where it falls between bins.
    """
    import numpy as np

    x = np.asarray(samples, dtype=np.complex128)
    n = len(x)
    k = np.arange(n)
    window = (0.35875 - 0.48829 * np.cos(2 * np.pi * k / n) + 0.14128 * np.cos(4 * np.pi * k / n)
              - 0.01168 * np.cos(6 * np.pi * k / n))
    power = np.abs(np.fft.fft(x * window)) ** 2 / (n * np.sum(window ** 2))
    frequencies = np.fft.fftfreq(n, 1 / sample_rate)
    candidates = np.flatnonzero((np.abs(frequencies - offset_hz) <= search_hz)
                                & (np.abs(np.fft.fftfreq(n) * n) > DC_BINS))
    if len(candidates) == 0:
        raise ValueError("no FFT bins within the search range")
    peak_bin = candidates[np.argmax(power[candidates])]
    tone = np.sum(power[(peak_bin + np.arange(-TONE_BINS, TONE_BINS + 1)) % n])
    # parabola through the log power of the peak and its neighbours: the Blackman-Harris main
    # lobe is close to a Gaussian, whose logarithm is one
    below, at, above = np.log(np.maximum(power[[(peak_bin - 1) % n, peak_bin, (peak_bin + 1) % n]], 1e-300))
    curvature = below - 2 * at + above
    shift = 0.5 * (below - above) / curvature if curvature < 0 else 0
    # median of an exponential distribution is ln 2 times its mean
    noise = np.median(power) / math.log(2) * (2 * TONE_BINS + 1)
    return ToneMeasurement(level=10 * math.log10(max(tone, 1e-30)),
                           snr=10 * math.log10(max(tone, 1e-30) / max(noise, 1e-30)),
                           frequency=float(frequencies[peak_bin] + shift * sample_rate / n),
                           peak=float(max(np.max(np.abs(x.real)), np.max(np.abs(x.imag)))))


def sdr_frequency_offset(measured_offset, expected_offset, tone_frequency) -> float:
    """Return the frequency offset [ppm] of the SDR from where a tone of the generator lands.

    An SDR whose oscillator runs e ppm high puts a tone e ppm of its frequency lower; with
    the sample clock from the same oscillator, as usual, that holds for the tone frequency
    as a whole. A packet's frequency offset, measured against the SDR, is corrected by
    adding this.
    """
    return -(measured_offset - expected_offset) / tone_frequency * 1e6


def calibration_command(subcommand, args) -> str:
    """Return the command recording a calibration for a sniffer started with `args`.

    `subcommand` is the calibration application's subcommand for the sniffer. The signal
    generator command is left as a placeholder: it depends on the generator.
    """
    import shlex

    def number(value):
        return str(int(value)) if float(value).is_integer() else str(value)

    parts = ["gr-wisun-rssi-calibration", subcommand]
    if args.device:
        parts += ["--device", shlex.quote(args.device)]
    parts += ["-r", shlex.quote(args.regulatory_domain)]
    if subcommand == "multi-mode":
        parts += ["-s", number(args.sample_rate), "-f", number(args.frequency)]
        for mode in args.mode:
            parts += ["-m", shlex.quote(mode)]
    else:
        parts += ["-p", str(args.channel_plan), "-t", str(args.phy_type), "-m", str(args.phy_mode)]
        if subcommand == "single-channel":
            parts += ["-c", str(args.channel)]
        elif args.channels:
            parts += ["-c", shlex.quote(args.channels)]
    if args.mask_channels_only:
        parts.append("--mask-channels-only")
    if args.input_attenuation:
        parts += ["--input-attenuation", number(args.input_attenuation)]
    parts += ["--signal-generator", "'<SIGNAL GENERATOR COMMAND>'"]
    return " ".join(parts)


class Correction:
    """What a sniffer corrects by a calibration: RSSI offsets and the SDR's frequency offset."""

    def __init__(self, calibration, input_attenuation):
        """Use `calibration` (None: RSSI stays in dBFS) with the given input attenuation [dB]."""
        self.calibration = calibration
        self.input_attenuation = input_attenuation

    @property
    def ppm_correction(self) -> float:
        """Return the frequency offset [ppm] of the SDR, which corrects those of packets; 0 if unknown."""
        if self.calibration is None or self.calibration.frequency_offset is None:
            return 0.0
        return self.calibration.frequency_offset

    def offsets(self, channel_frequencies, gain) -> dict:
        """Return the RSSI offset [dB] per channel, for a dict of channel frequencies [Hz]."""
        if self.calibration is None:
            return dict.fromkeys(channel_frequencies, 0.0)
        return {channel: self.calibration.rssi_offset(frequency, gain, self.input_attenuation)
                for channel, frequency in channel_frequencies.items()}


def look_up_correction(device_label, settings, actual_bandwidth, frequencies, input_attenuation, command,
                       directory=None) -> Correction:
    """Look up the calibration for a sniffer and report what was found.

    `frequencies` are the channel frequencies received, which the calibration has to cover;
    `command` is the command that records a calibration, shown if there is none.
    """
    calibrations = matching(device_label, settings, actual_bandwidth, directory)
    calibration = best(calibrations, frequencies)
    if calibration is None and calibrations:
        sys.stderr.write(f"WARNING: {len(calibrations)} calibration(s) for these settings, but none covers all "
                         "received channels\n")
    sys.stdout.flush()
    if calibration is None:
        sys.stderr.write(f"WARNING: no calibration for SDR '{device_label}' with these settings; "
                         "RSSI values are relative (dBFS), frequency offsets relative to the SDR.\n"
                         f"         To record one:\n         {command}\n")
    else:
        if calibration.frequency_offset is None:
            frequency = "no SDR frequency offset in it; frequency offsets are relative to the SDR"
        else:
            frequency = f"SDR frequency offset {calibration.frequency_offset:+.2f}\u202fppm, corrected"
        print(f"Calibration: {calibration.path}\n"
              f"  created {calibration.created}, signal generator '{calibration.signal_generator}', "
              f"measured with {calibration.input_attenuation:g}\u202fdB input attenuation; "
              f"now {input_attenuation:g}\u202fdB; RSSI values are in dBm\n"
              f"  {frequency}")
    return Correction(calibration, input_attenuation)
