#
# Copyright (c) 2026 Gardena GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pytest tests for the RSSI calibration in calibration.py (measure_tone: qa_calibration.py)."""

import io
from argparse import Namespace

import pytest

from . import calibration as cal
from .sdr import SdrSettings

SETTINGS = SdrSettings(866_500_000, 7_200_000)
LABEL = "Realtek RTL2838UHIDIR SN: 00000001"


def make_calibration(**kwargs):
    """Return a calibration with RX gain = gain - 30 + 1 dB per MHz above 866 MHz, at 2 frequencies."""
    points = [cal.Point(f, g, g - 30 + (f - 866e6) / 1e6, 40.0)
              for f in (865e6, 868e6) for g in (0.0, 10.0, 20.0)]
    defaults = {"device_label": LABEL, "settings": SETTINGS, "actual_bandwidth": 0, "points": points,
                "device_string": "rtl=0", "created": "2026-12-04T10:00:00+01:00", "cw_offset": 50_000,
                "signal_generator": "HP 8648C", "input_attenuation": 20, "linearity_deviation": 0.12,
                "frequency_offset": -0.4}
    defaults.update(kwargs)
    return cal.Calibration(**defaults)


def test_config_dir_follows_xdg(monkeypatch, tmp_path):
    """XDG_CONFIG_HOME if absolute, ~/.config otherwise."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cal.config_dir() == tmp_path / "gr-wisun" / "calibration"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cal.config_dir() == tmp_path / ".config" / "gr-wisun" / "calibration"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert cal.config_dir() == tmp_path / ".config" / "gr-wisun" / "calibration"


def test_cw_frequency():
    """At the channel centre, except for the channel at the centre of the sampled band."""
    assert cal.cw_frequency(863_100_000, 866_500_000, 200_000) == 863_100_000
    assert cal.cw_frequency(866_300_000, 866_500_000, 200_000) == 866_300_000
    assert cal.cw_frequency(866_500_000, 866_500_000, 200_000) == 866_550_000
    # the single-channel sniffer tunes 300 kHz off its channel
    assert cal.cw_frequency(863_800_000, 863_500_000, 100_000) == 863_800_000


def test_interpolate():
    """Linear in between, clamped outside."""
    assert cal.interpolate(5, [0, 10], [0, 20]) == 10
    assert cal.interpolate(-5, [0, 10], [0, 20]) == 0
    assert cal.interpolate(15, [0, 10], [0, 20]) == 20
    assert cal.interpolate(3, [3], [7]) == 7


def test_rx_gain_interpolates_in_gain_and_frequency():
    """Bilinear interpolation of the RX gain."""
    c = make_calibration()
    assert c.rx_gain(865e6, 10) == pytest.approx(-21)
    assert c.rx_gain(865e6, 15) == pytest.approx(-16)
    assert c.rx_gain(866.5e6, 15) == pytest.approx(-14.5)
    # gains outside the measured range use the nearest
    assert c.rx_gain(868e6, 30) == pytest.approx(-8)


def test_rssi_offset_adds_input_attenuation():
    """RSSI [dBm] = RSSI [dBFS] - RX gain + input attenuation."""
    c = make_calibration()
    assert c.rssi_offset(865e6, 10, 0) == pytest.approx(21)
    assert c.rssi_offset(865e6, 10, 30) == pytest.approx(51)


def test_covers_only_measured_range():
    """No extrapolation in frequency."""
    c = make_calibration()
    assert c.covers([865e6, 866e6, 868e6])
    assert not c.covers([864.9e6])
    assert not c.covers([868.1e6])
    assert not make_calibration(points=[]).covers([866e6])


def test_matches():
    """Device label and all SDR settings have to match."""
    c = make_calibration()
    assert c.matches(LABEL, SETTINGS, 0)
    assert not c.matches("Realtek RTL2838UHIDIR SN: 00000002", SETTINGS, 0)
    assert not c.matches(LABEL, SdrSettings(866_400_000, 7_200_000), 0)
    assert not c.matches(LABEL, SdrSettings(866_500_000, 2_400_000), 0)
    assert not c.matches(LABEL, SdrSettings(866_500_000, 7_200_000, 5e6), 0)
    assert not c.matches(LABEL, SETTINGS, 6e6)


def test_file_round_trip():
    """What is written is read back, header and points."""
    c = make_calibration()
    stream = io.StringIO()
    c.write(stream)
    text = stream.getvalue()
    assert text.startswith("# gr-wisun RSSI calibration\n")
    assert "# device label: Realtek RTL2838UHIDIR SN: 00000001\n" in text
    assert "# signal generator: HP 8648C\n" in text
    assert "# SDR frequency offset [ppm]: -0.400\n" in text
    assert "\nchannel_frequency_hz,gain_db,rx_gain_db,snr_db\n865000000,0,-31.00,40.0\n" in text
    back = cal.Calibration.read(io.StringIO(text))
    assert back == c


def test_frequency_offset_is_optional():
    """A calibration without the SDR frequency offset has none, and writes none."""
    stream = io.StringIO()
    make_calibration(frequency_offset=None).write(stream)
    assert "frequency offset" not in stream.getvalue()
    assert cal.Calibration.read(io.StringIO(stream.getvalue())).frequency_offset is None


def test_sdr_frequency_offset():
    """An SDR running high puts the tone low; its offset is in ppm of the tone frequency."""
    # tone expected 100 kHz above the centre, found 868 Hz lower: the SDR runs 1 ppm high
    assert cal.sdr_frequency_offset(100_000 - 868, 100_000, 868e6) == pytest.approx(1)
    assert cal.sdr_frequency_offset(100_000 + 434, 100_000, 868e6) == pytest.approx(-0.5)


def test_read_rejects_other_files():
    """A file without the header is not a calibration."""
    with pytest.raises(ValueError):
        cal.Calibration.read(io.StringIO("a,b\n1,2\n"))
    with pytest.raises(ValueError):
        cal.Calibration.read(io.StringIO("# format: 99\n"))


def test_save_and_find(monkeypatch, tmp_path):
    """Saved into the XDG directory, found by device and settings; one of the same minute replaces it."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = make_calibration().save()
    assert path.parent == tmp_path / "gr-wisun" / "calibration"
    assert path.name == "Realtek_RTL2838UHIDIR_SN_00000001_866.5MHz_7.2Msps_bw0MHz_865-868MHz_2x3_2026-12-04_10:00.csv"
    (path.parent / "broken.csv").write_text("nonsense\n")
    assert cal.find(LABEL, SETTINGS, 0).path == path
    assert cal.find(LABEL, SdrSettings(866_500_000, 2_400_000), 0) is None
    make_calibration(signal_generator="other").save()
    assert cal.find(LABEL, SETTINGS, 0).signal_generator == "other"
    assert len(list(path.parent.glob("*.csv"))) == 2


def points(frequencies, gains=(0.0, 10.0, 20.0)):
    """Return points with RX gain = gain - 30 at the given frequencies."""
    return [cal.Point(f, g, g - 30, 40.0) for f in frequencies for g in gains]


def test_calibrations_of_other_channels_are_kept(monkeypatch, tmp_path):
    """Calibrations of the same settings over other channels are kept side by side.

    The one covering the channels with the most points is used, the newest on a tie.
    """
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    full = make_calibration(points=points([865e6, 866e6, 867e6, 868e6])).save()
    coarse = make_calibration(points=points([865e6, 868e6])).save()
    narrow = make_calibration(points=points([865e6, 866e6, 867e6]), created="2026-12-05T10:00:00+01:00").save()
    assert len({full, coarse, narrow}) == 3
    assert cal.find(LABEL, SETTINGS, 0, [865e6, 868e6]).path == full
    assert cal.find(LABEL, SETTINGS, 0, [866e6]).path == full
    assert cal.find(LABEL, SETTINGS, 0, [869e6]) is None
    # same number of points, both covering: the newer one
    newer = make_calibration(points=points([864e6, 865e6, 866e6, 867e6]), created="2026-12-06T10:00:00+01:00").save()
    assert cal.find(LABEL, SETTINGS, 0, [866e6]).path == newer
    # the same coverage at another time gets a file of its own, and is the one used on a tie
    later = make_calibration(points=points([865e6, 868e6]), created="2026-12-07T09:30:00+01:00").save()
    assert later != coarse and later.name.endswith("_2x3_2026-12-07_09:30.csv") and coarse.exists()
    assert cal.find(LABEL, SETTINGS, 0, [865e6, 868e6]).path == full


def test_find_without_directory(tmp_path):
    """No calibration directory yet: nothing found."""
    assert cal.find(LABEL, SETTINGS, 0, directory=tmp_path / "missing") is None


def test_select_frequencies():
    """All by default, else spread evenly with both ends."""
    frequencies = [float(f) for f in range(10)]
    assert cal.select_frequencies(reversed(frequencies)) == frequencies
    assert cal.select_frequencies(frequencies, 20) == frequencies
    assert cal.select_frequencies(frequencies, 4) == [0, 3, 6, 9]
    assert cal.select_frequencies(frequencies, 2) == [0, 9]
    assert cal.select_frequencies([5.0], 1) == [5.0]
    with pytest.raises(ValueError):
        cal.select_frequencies(frequencies, 1)


def test_gain_steps():
    """Highest first, 10 dB apart by default, ends included."""
    assert cal.gain_steps(0, 49.6) == [49.6, 39.7, 29.8, 19.8, 9.9, 0]
    assert cal.gain_steps(0, 40) == [40, 30, 20, 10, 0]
    assert cal.gain_steps(0, 70, 3) == [70, 35, 0]
    assert cal.gain_steps(5, 5) == [5]
    # at most 5 dB apart: 76 dB in 16 steps of 4.75 dB
    gains = cal.gain_steps(-16, 60, step_db=5)
    assert len(gains) == 17 and gains[0] == 60 and gains[-1] == -16 and gains[1] == 55.2
    with pytest.raises(ValueError):
        cal.gain_steps(0, 40, step_db=0)
    with pytest.raises(ValueError):
        cal.gain_steps(0, 40, 1)


def test_generator_amplitude_hard_limit():
    """Level plus attenuation, never above 0 dBm."""
    assert cal.generator_amplitude(-40, 20) == -20
    assert cal.generator_amplitude(-20, 20) == 0
    with pytest.raises(cal.CalibrationError):
        # 50 dB attenuation with a -40 dBm level would be +10 dBm
        cal.generator_amplitude(-40, 50)


def test_starting_level():
    """Neighbouring frequency first, then the previous gain, else the start level."""
    assert cal.starting_level(-20, -120) == -120
    assert cal.starting_level(-20, -120, previous_rx_gain=30) == -53
    assert cal.starting_level(-20, -120, neighbour_rx_gain=40, previous_rx_gain=30) == -63
    # never below the start level
    assert cal.starting_level(-20, -120, neighbour_rx_gain=110) == -120


def test_next_level_only_raises_up_to_the_target():
    """+10 dB while more than 10 dB below the target; done otherwise."""
    assert cal.next_level(-120, -80, -20) == -110
    assert cal.next_level(-60, -30.1, -20) == -50
    assert cal.next_level(-60, -30, -20) is None
    assert cal.next_level(-60, -23, -20) is None


def test_linearity_deviation():
    """Passes at 10.0 and 9.4 dB, fails at 8.9 and 11.1 dB."""
    assert cal.linearity_deviation(-50, -20, -60, -30) == pytest.approx(0)
    assert abs(cal.linearity_deviation(-50, -20, -60, -29.4)) <= cal.LINEARITY_TOLERANCE_DB
    assert abs(cal.linearity_deviation(-50, -20, -60, -28.9)) > cal.LINEARITY_TOLERANCE_DB
    assert abs(cal.linearity_deviation(-50, -20, -60, -31.1)) > cal.LINEARITY_TOLERANCE_DB


def test_overloaded_by_tone():
    """An overload with the tone within 6 dB of the threshold may be the tone's; otherwise another signal's."""
    def measurement(level, peak):
        return cal.ToneMeasurement(level=level, snr=50, frequency=0, peak=peak)
    assert not measurement(-20, 0.1).overloaded()
    assert measurement(-1, 0.9).overloaded_by_tone()
    assert measurement(-9, 0.8).overloaded_by_tone()
    assert not measurement(-20, 0.9).overloaded_by_tone()
    assert not measurement(-12, 1.0).overloaded_by_tone()


def test_compression_possible():
    """Only a tone within 10 dB below the target is checked for compression."""
    assert cal.compression_possible(-23, -20)
    assert cal.compression_possible(-30, -20)
    assert not cal.compression_possible(-49.4, -20)


def test_duration():
    """Estimate and format."""
    assert cal.estimate_duration(300) == 300
    assert cal.format_duration(300) == "5\u202fmin 00\u202fs"
    assert cal.format_duration(42.4) == "42\u202fs"


def sniffer_args(**kwargs):
    """Return arguments as the sniffers parse them."""
    defaults = {"device": None, "regulatory_domain": "EU", "channel_plan": 33, "phy_type": 0, "phy_mode": 3,
                "channel": 0, "channels": "", "mask_channels_only": False, "input_attenuation": 0}
    defaults.update(kwargs)
    return Namespace(**defaults)


def test_calibration_command():
    """The command repeats what selects the SDR settings and channels."""
    placeholder = "--signal-generator '<SIGNAL GENERATOR COMMAND>'"
    assert cal.calibration_command("multi-channel", sniffer_args()) == \
        f"gr-wisun-rssi-calibration multi-channel -r EU -p 33 -t 0 -m 3 {placeholder}"
    assert cal.calibration_command("single-channel", sniffer_args(device="rtl=0,bias=1", channel=7,
                                                                  input_attenuation=20.0)) == \
        ("gr-wisun-rssi-calibration single-channel --device rtl=0,bias=1 -r EU -p 33 -t 0 -m 3 -c 7 "
         f"--input-attenuation 20 {placeholder}")
    assert cal.calibration_command("multi-channel", sniffer_args(channels="3,4", mask_channels_only=True)) == \
        f"gr-wisun-rssi-calibration multi-channel -r EU -p 33 -t 0 -m 3 -c 3,4 --mask-channels-only {placeholder}"
    args = sniffer_args(sample_rate=8e6, frequency=866.1e6, mode=["33,0,3", "32,0,1"], device="bladerf=0")
    assert cal.calibration_command("multi-mode", args) == \
        ("gr-wisun-rssi-calibration multi-mode --device bladerf=0 -r EU -s 8000000 -f 866100000 "
         f"-m 33,0,3 -m 32,0,1 {placeholder}")


def test_look_up_correction(monkeypatch, tmp_path, capsys):
    """Offsets from a matching calibration that covers the channels; zero otherwise, with the command."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    make_calibration().save()
    correction = cal.look_up_correction(LABEL, SETTINGS, 0, [865e6, 868e6], 10, "COMMAND")
    out = capsys.readouterr().out
    assert "Calibration:" in out and "SDR frequency offset -0.40\u202fppm, corrected" in out
    assert correction.offsets({0: 865e6, 15: 868e6}, 10) == pytest.approx({0: 31, 15: 28})
    assert correction.ppm_correction == pytest.approx(-0.4)

    correction = cal.look_up_correction(LABEL, SETTINGS, 0, [869e6], 10, "COMMAND")
    err = capsys.readouterr().err
    assert "none covers all received channels" in err and "COMMAND" in err
    assert correction.offsets({0: 869e6}, 10) == {0: 0.0}
    assert correction.ppm_correction == 0

    cal.look_up_correction("other", SETTINGS, 0, [865e6], 0, "COMMAND")
    assert "no calibration for SDR 'other'" in capsys.readouterr().err

    make_calibration(frequency_offset=None).save()
    correction = cal.look_up_correction(LABEL, SETTINGS, 0, [865e6], 0, "COMMAND")
    assert "frequency offsets are relative to the SDR" in capsys.readouterr().out
    assert correction.ppm_correction == 0
