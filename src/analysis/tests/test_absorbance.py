# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import math

import numpy as np
import pytest
from helpers import WL, gaussian, spectrum

from planktosense_analysis.chlorophyll import AbsorbanceConfig, AbsorbanceMultiWavelength
from planktosense_analysis.chlorophyll.absorbance import AbsorbanceChannel
from planktosense_analysis.flags import QualityFlag
from planktosense_analysis.spectrum import PhaseRole

METHOD = AbsorbanceMultiWavelength()
LEDS = {"620": 620.0, "645": 645.0, "660": 660.0, "750": 750.0}


def spectra_for(absorbance: dict[str, float], noise: float = 1e-3, refs: bool = True):
    """Each LED phase sees its LED spectrum attenuated by 10^-A (A given per LED)."""
    out = {}
    for name, a in absorbance.items():
        led = gaussian(LEDS[name], 10.0, 1000.0)
        out[f"sample_{name}"] = spectrum(
            f"sample_{name}", PhaseRole.SAMPLE, led * 10 ** (-a), noise=noise
        )
        if refs:
            out[f"reference_{name}"] = spectrum(
                f"reference_{name}", PhaseRole.REFERENCE, led, noise=noise
            )
    return out


def test_beer_lambert_and_linear_combination():
    a = {"620": 0.01, "645": 0.02, "660": 0.05}
    r = METHOD.estimate(spectra_for(a))
    for name, value in a.items():
        assert r.diagnostics[f"absorbance_{name}"] == pytest.approx(value, abs=1e-9)
    expected = -0.08 * 0.01 - 1.54 * 0.02 + 11.85 * 0.05
    assert r.value == pytest.approx(expected, rel=1e-6)
    assert r.unit == "AU"
    assert r.placeholder_coefficients
    assert {QualityFlag.PLACEHOLDER_COEFFICIENTS, QualityFlag.UNCALIBRATED} <= r.flags
    assert r.ok  # placeholder is visible but not fatal by default


def test_path_length_and_turbidity_correction():
    a = {"620": 0.03, "645": 0.03, "660": 0.03, "750": 0.03}  # pure scattering, flat
    cfg = AbsorbanceConfig(
        turbidity=AbsorbanceChannel("750", 750.0, "sample_750", "reference_750"),
        path_length_cm=5.0,
    )
    r = METHOD.estimate(spectra_for(a), cfg)
    assert r.value == pytest.approx(0.0, abs=1e-9)
    assert r.diagnostics["absorbance_660"] == pytest.approx(0.0, abs=1e-9)


def test_missing_turbidity_phase_makes_value_unavailable():
    cfg = AbsorbanceConfig(
        turbidity=AbsorbanceChannel("750", 750.0, "sample_750", "reference_750"),
    )
    spectra = spectra_for({"620": 0.0, "645": 0.0, "660": 0.1})
    spectra["sample_750"] = spectra["sample_660"]  # sample present, reference missing
    r = METHOD.estimate(spectra, cfg)
    assert r.value is None and not r.ok
    assert QualityFlag.NO_REFERENCE in r.flags


def test_no_reference():
    r = METHOD.estimate(spectra_for({"620": 0.0, "645": 0.0, "660": 0.1}, refs=False))
    assert r.value is None
    assert QualityFlag.NO_REFERENCE in r.flags
    assert not r.ok


def test_low_snr_for_tiny_absorbance():
    # In vivo chlorophyll at 1 µg/L in a 1 cm cell: A(660) ~ 1e-4, below a 1 % noise floor.
    r = METHOD.estimate(spectra_for({"620": 0.0, "645": 0.0, "660": 1e-4}, noise=10.0))
    assert QualityFlag.LOW_SNR in r.flags
    assert r.diagnostics["sigma"] > abs(r.value)


def test_non_positive_intensity():
    spectra = spectra_for({"620": 0.0, "645": 0.0, "660": 0.1})
    spectra["sample_660"].values[:] = -1.0
    r = METHOD.estimate(spectra)
    assert r.value is None
    assert QualityFlag.LOW_SNR in r.flags


def test_negative_flag():
    r = METHOD.estimate(spectra_for({"620": 0.0, "645": 0.1, "660": 0.0}))
    assert r.value is not None and r.value < 0
    assert QualityFlag.NEGATIVE in r.flags


def test_sigma_propagation():
    noise = 0.5
    r = METHOD.estimate(spectra_for({"620": 0.0, "645": 0.0, "660": 0.2}, noise=noise))
    assert math.isfinite(r.diagnostics["sigma"]) and r.diagnostics["sigma"] > 0


def test_config_round_trip():
    cfg = AbsorbanceConfig(
        turbidity=AbsorbanceChannel("750", 750.0, "sample_750", "reference_750"),
        placeholder=False,
        half_width_nm=3.0,
    )
    assert AbsorbanceConfig.from_dict(cfg.to_dict()) == cfg
    ch = AbsorbanceChannel.from_dict({"name": "700", "wavelength_nm": 700})
    assert ch.sample_phase == "sample_700" and ch.reference_phase == "reference_700"
    with pytest.raises(ValueError):
        AbsorbanceConfig(path_length_cm=0)
    with pytest.raises(ValueError, match="unknown"):
        AbsorbanceConfig.from_dict({"coefficients": []})
    assert np.all(np.isfinite(WL))
