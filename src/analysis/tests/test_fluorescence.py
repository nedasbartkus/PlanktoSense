# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from dataclasses import replace

import numpy as np
import pytest
from helpers import WL, gaussian, spectrum

from planktosense_analysis.chlorophyll import (
    ChlorophyllCalibration,
    FluorescenceBandIntegral,
    FluorescenceConfig,
    get_method,
)
from planktosense_analysis.flags import QualityFlag
from planktosense_analysis.spectrum import PhaseRole

METHOD = FluorescenceBandIntegral()
RNG = np.random.default_rng(1)


def sample(amplitude: float, peak: float = 685.0, noise: float = 0.05, slope: float = 0.002):
    values = 3.0 + slope * (WL - 600) + gaussian(peak, 9.0, amplitude)
    values = values + RNG.normal(0, noise, WL.shape)
    return {"sample": spectrum("sample", PhaseRole.SAMPLE, values, noise=noise, light_channel=1)}


def test_linear_in_amplitude():
    amps = np.array([2.0, 5.0, 10.0, 20.0, 50.0])
    rfu = [METHOD.estimate(sample(a)).value for a in amps]
    assert np.corrcoef(amps, rfu)[0, 1] > 0.9999
    # The band 670-700 nm covers about ±1.67 sigma of the peak.
    expected = 50.0 * 9.0 * np.sqrt(2 * np.pi) * 0.904
    assert rfu[-1] == pytest.approx(expected, rel=0.02)


def test_baseline_slope_is_removed():
    flat = METHOD.estimate(sample(10.0, slope=0.0, noise=0.0)).value
    sloped = METHOD.estimate(sample(10.0, slope=0.05, noise=0.0)).value
    assert sloped == pytest.approx(flat, rel=1e-3)


def test_uncalibrated_result_shape():
    r = METHOD.estimate(sample(10.0))
    assert r.unit == "RFU" and r.relative_unit == "RFU"
    assert r.flags == {QualityFlag.UNCALIBRATED}
    assert r.ok
    assert r.diagnostics["peak_nm"] == pytest.approx(685.0, abs=2.0)
    assert r.diagnostics["snr"] > 100
    d = r.to_dict()
    assert d["flags"] == ["UNCALIBRATED"] and d["method"] == "fluorescence"


def test_low_snr():
    r = METHOD.estimate(sample(0.0, noise=0.2))
    assert QualityFlag.LOW_SNR in r.flags
    assert QualityFlag.PEAK_SHIFTED not in r.flags  # no peak check on noise


def test_peak_shifted():
    r = METHOD.estimate(sample(20.0, peak=703.0))
    assert QualityFlag.PEAK_SHIFTED in r.flags


def test_blank_subtraction_and_missing_blank():
    cfg = FluorescenceConfig(blank_phase="blank")
    spectra = sample(10.0, noise=0.0)
    raman = gaussian(650, 5.0, 4.0)  # something that is in the blank too
    spectra["sample"].values += raman
    r_missing = METHOD.estimate(spectra, cfg)
    assert QualityFlag.NO_REFERENCE in r_missing.flags
    assert not r_missing.ok

    spectra["blank"] = spectrum("blank", PhaseRole.REFERENCE, 3.0 + 0.002 * (WL - 600) + raman)
    r = METHOD.estimate(spectra, cfg)
    clean = METHOD.estimate(sample(10.0, noise=0.0, slope=0.0)).value
    assert r.value == pytest.approx(clean, rel=0.01)
    assert QualityFlag.NO_REFERENCE not in r.flags


def test_acquisition_flags_are_inherited_and_fatal():
    spectra = sample(10.0)
    spectra["sample"].flags.add(QualityFlag.SATURATED)
    r = METHOD.estimate(spectra)
    assert QualityFlag.SATURATED in r.flags
    assert not r.ok
    lenient = FluorescenceConfig(fatal_flags=frozenset())
    assert METHOD.estimate(spectra, lenient).ok


def test_calibration_applied_with_range_flags():
    cal = ChlorophyllCalibration(
        version="t1", method="fluorescence", input_unit="RFU",
        slope=0.1, intercept=-0.5, valid_range=(5.0, 200.0),
    )  # fmt: skip
    r = METHOD.estimate(sample(10.0), calibration=cal)
    assert r.unit == "ug/L"
    assert r.value == pytest.approx(0.1 * r.relative_value - 0.5)
    assert r.calibration_version == "t1"
    assert QualityFlag.UNCALIBRATED not in r.flags
    high = METHOD.estimate(sample(50.0), calibration=cal)
    assert QualityFlag.ABOVE_CALIBRATION_RANGE in high.flags
    low = METHOD.estimate(sample(0.0, noise=0.0), calibration=cal)
    assert QualityFlag.BELOW_CALIBRATION_RANGE in low.flags
    assert QualityFlag.NEGATIVE in low.flags


def test_incompatible_calibration_raises():
    cal = ChlorophyllCalibration("a1", "absorbance", "AU", 1.0, 0.0, (0.0, 1.0))
    with pytest.raises(ValueError, match="absorbance"):
        METHOD.estimate(sample(10.0), calibration=cal)


def test_excitation_normalisation():
    spectra = sample(10.0, noise=0.0)
    base = METHOD.estimate(spectra).value
    spectra["sample"] = replace(spectra["sample"], excitation_intensity=2000.0)
    cfg = FluorescenceConfig(excitation_reference=1000.0)
    r = METHOD.estimate(spectra, cfg)
    assert r.value == pytest.approx(base / 2)
    assert r.diagnostics["excitation_factor"] == 2.0


def test_missing_sample_phase_raises():
    with pytest.raises(ValueError, match="sample"):
        METHOD.estimate({})


def test_config_round_trip_and_validation():
    cfg = FluorescenceConfig(band_nm=(672.0, 698.0), blank_phase="blank")
    assert FluorescenceConfig.from_dict(cfg.to_dict()) == cfg
    assert (
        FluorescenceConfig.from_dict({"excitation_reference": False}).excitation_reference is None
    )
    with pytest.raises(ValueError, match="unknown"):
        FluorescenceConfig.from_dict({"bandd_nm": [1, 2]})
    with pytest.raises(ValueError, match="lo must be < hi"):
        FluorescenceConfig.from_dict({"band_nm": [700, 670]})
    with pytest.raises(ValueError, match="unknown quality flag"):
        FluorescenceConfig.from_dict({"fatal_flags": ["NOPE"]})
    assert get_method("fluorescence").name == "fluorescence"
    with pytest.raises(ValueError, match="unknown chlorophyll method"):
        get_method("magic")
