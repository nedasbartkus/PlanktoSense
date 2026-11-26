# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Accuracy of the whole chain on simulated data:
simulator -> frames -> controller/averager -> processing -> chlorophyll method."""

from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from planktosense_analysis.chlorophyll import (
    AbsorbanceConfig,
    AbsorbanceMultiWavelength,
    ChlorophyllCalibration,
    ChlorophyllResult,
    FluorescenceBandIntegral,
    FluorescenceConfig,
)
from planktosense_analysis.flags import QualityFlag
from planktosense_analysis.processing import process_measurement
from planktosense_analysis.spectrum import PhaseRole, Spectrum
from planktosense_analysis.wavelength import SIMULATOR_DEFAULT
from spectrometer.config import SpectrometerConfig
from spectrometer.fake_redpitaya import FakeRedPitayaServer, FaultConfig
from spectrometer.measurement import (
    AcquisitionOptions,
    MeasurementController,
    MeasurementSequence,
    Phase,
)
from spectrometer.simulator import SimulatorConfig, SpectrumSimulator, scenario_config
from spectrometer.sources.redpitaya import RedPitayaFrameSource
from spectrometer.sources.simulated import SimulatedFrameSource

FLUO = SpectrometerConfig().get_sequence("fluorescence")
ABS = SpectrometerConfig().get_sequence("absorbance")
REF = SpectrometerConfig().get_sequence("reference")


def processed(
    sim: SimulatorConfig, seq: MeasurementSequence, n_average: int = 100
) -> dict[str, Spectrum]:
    src = SimulatedFrameSource(SpectrumSimulator(sim), realtime=False)
    averaged = MeasurementController(src, AcquisitionOptions(n_average=n_average)).run(seq)
    return process_measurement(averaged, SIMULATOR_DEFAULT)


def fluorescence(
    conc: float,
    seed: int = 1,
    integration_time_us: int = 10_000,
    calibration: ChlorophyllCalibration | None = None,
    **sim: Any,
) -> ChlorophyllResult:
    cfg = SimulatorConfig(seed=seed, chlorophyll_ug_per_l=conc, **sim)
    spectra = processed(cfg, FLUO.with_integration_time(integration_time_us))
    return FluorescenceBandIntegral().estimate(spectra, calibration=calibration)


def rfu(conc: float, **kw: Any) -> float:
    value = fluorescence(conc, **kw).value
    assert value is not None
    return value


def test_rfu_is_linear_in_concentration():
    conc = np.array([0.5, 1.0, 2.0, 5.0, 10.0, 20.0])
    values = np.array([rfu(c, seed=i) for i, c in enumerate(conc)])
    assert np.corrcoef(conc, values)[0, 1] > 0.999
    slope, intercept = np.polyfit(conc, values, 1)
    assert abs(intercept) < 0.05 * slope  # ~zero at zero chlorophyll


def test_rfu_does_not_depend_on_integration_time():
    values = [rfu(5.0, seed=s, integration_time_us=t) for s, t in
              [(1, 3000), (2, 10_000), (3, 15_000)]]  # fmt: skip
    assert max(values) / min(values) < 1.02


def test_dilution_series_calibration_recovers_unknown():
    standards = [0.0, 1.0, 2.0, 5.0, 10.0, 20.0]
    measured = [rfu(c, seed=10 + i) for i, c in enumerate(standards)]
    cal = ChlorophyllCalibration.fit(standards, measured, "fluorescence", "RFU", "sim-series")
    assert cal.r2 is not None and cal.r2 > 0.999
    unknown = fluorescence(7.3, seed=99, calibration=cal)
    assert unknown.unit == "ug/L"
    assert unknown.value == pytest.approx(7.3, rel=0.03)
    assert unknown.ok and not unknown.flags
    high = fluorescence(40.0, seed=98, calibration=cal)
    assert QualityFlag.ABOVE_CALIBRATION_RANGE in high.flags


@pytest.mark.parametrize(
    ("flag", "make"),
    [
        (QualityFlag.UNCALIBRATED, lambda: fluorescence(5.0)),
        (QualityFlag.SATURATED, lambda: fluorescence(5.0, light_scale=30.0)),
        (
            QualityFlag.LOW_SNR,
            lambda: FluorescenceBandIntegral().estimate(
                processed(scenario_config("low_signal", seed=1), FLUO, n_average=20)
            ),
        ),
        (QualityFlag.PEAK_SHIFTED, lambda: fluorescence(10.0, fluorescence_center_nm=705.0)),
        (
            QualityFlag.NO_DARK,
            lambda: FluorescenceBandIntegral().estimate(
                processed(SimulatorConfig(seed=1), FLUO.without_roles(["dark"]))
            ),
        ),
        (
            QualityFlag.NEGATIVE,
            lambda: fluorescence(
                0.0,
                calibration=ChlorophyllCalibration(
                    "n", "fluorescence", "RFU", 0.001, -1.0, (0, 1e5)
                ),
            ),
        ),
        (
            QualityFlag.NO_REFERENCE,
            lambda: AbsorbanceMultiWavelength().estimate(processed(SimulatorConfig(seed=1), ABS)),
        ),
        (
            QualityFlag.PLACEHOLDER_COEFFICIENTS,
            lambda: AbsorbanceMultiWavelength().estimate(processed(SimulatorConfig(seed=1), ABS)),
        ),
    ],
)
def test_each_flag_has_a_scenario(flag, make):
    assert flag in make().flags


def test_frames_dropped_flag_from_the_link():
    server = FakeRedPitayaServer(
        simulator=SpectrumSimulator(SimulatorConfig(seed=3)), faults=FaultConfig(drop=0.05), seed=3
    ).start()
    source = RedPitayaFrameSource("127.0.0.1", server.port)
    source.open()
    try:
        assert source.wait_connected(5)
        seq = FLUO.with_integration_time(1000)
        averaged = MeasurementController(source, AcquisitionOptions(n_average=200)).run(seq)
        result = FluorescenceBandIntegral().estimate(
            process_measurement(averaged, SIMULATOR_DEFAULT)
        )
        assert QualityFlag.FRAMES_DROPPED in result.flags and not result.ok
    finally:
        source.close()
        server.stop()


def absorbance_at(
    conc: float, path_cm: float, seed: int
) -> tuple[ChlorophyllResult, SpectrumSimulator]:
    sim_cfg = SimulatorConfig(seed=seed, chlorophyll_ug_per_l=conc, path_length_cm=path_cm)
    clean = replace(sim_cfg, chlorophyll_ug_per_l=0.0, seed=seed + 1000)
    spectra = {**processed(clean, REF, 200), **processed(sim_cfg, ABS, 200)}
    cfg = AbsorbanceConfig(path_length_cm=path_cm)
    return AbsorbanceMultiWavelength().estimate(spectra, cfg), SpectrumSimulator(sim_cfg)


def test_absorbance_matches_simulated_attenuation():
    result, sim = absorbance_at(200.0, 10.0, seed=5)
    assert QualityFlag.NO_REFERENCE not in result.flags
    for name, wl in [("620", 620.0), ("645", 645.0), ("660", 660.0)]:
        mask = np.abs(sim.wavelengths - wl) <= 5.0
        truth = float(sim.absorbance()[mask].mean())
        assert result.diagnostics[f"absorbance_{name}"] == pytest.approx(truth, rel=0.05, abs=2e-4)


def test_absorbance_estimate_is_linear_in_concentration():
    conc = np.array([50.0, 100.0, 200.0, 400.0])
    values = [absorbance_at(c, 10.0, seed=20 + i)[0].value for i, c in enumerate(conc)]
    assert all(v is not None for v in values)
    assert np.corrcoef(conc, np.array(values, dtype=float))[0, 1] > 0.99


def test_absorbance_is_lost_in_noise_at_natural_concentrations():
    """Documented limitation: ~2 µg/L in a 1 cm cell is far below the absorbance noise."""
    result, _ = absorbance_at(2.0, 1.0, seed=40)
    assert QualityFlag.LOW_SNR in result.flags


def test_fluorescence_blank_subtraction_with_reference():
    cfg = SimulatorConfig(seed=4, chlorophyll_ug_per_l=5.0)
    clean = replace(cfg, chlorophyll_ug_per_l=0.0, seed=1004)
    spectra = {**processed(clean, REF), **processed(cfg, FLUO)}
    with_blank = FluorescenceBandIntegral().estimate(
        spectra, FluorescenceConfig(blank_phase="blank")
    )
    without = FluorescenceBandIntegral().estimate(spectra)
    assert with_blank.ok and with_blank.value == pytest.approx(without.value, rel=0.05)
    assert spectra["blank"].role is PhaseRole.REFERENCE


def test_fluorescence_unaffected_by_phase_order_and_seed():
    a = fluorescence(5.0, seed=1).value
    b = fluorescence(5.0, seed=2).value
    assert a == pytest.approx(b, rel=0.01)
    seq = MeasurementSequence("rev", (FLUO.phases[1], FLUO.phases[0]))
    spectra = processed(SimulatorConfig(seed=3, chlorophyll_ug_per_l=5.0), seq)
    assert FluorescenceBandIntegral().estimate(spectra).value == pytest.approx(a, rel=0.01)
    assert isinstance(FLUO.phases[0], Phase)
