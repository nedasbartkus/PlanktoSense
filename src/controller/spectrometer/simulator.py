# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Physics-flavoured simulator of the S11639-01 + Red Pitaya readout.

Shared by ``SimulatedFrameSource`` (in-process) and ``FakeRedPitayaServer`` (over TCP), so both
produce the same spectra. Seedable and deterministic.

A frame (raw ADC counts, ``uint16``) is::

    dark_offset + fixed_pattern[px] + dark_current * t_ms + light(λ) * t_ms
    + read noise + shot noise, clipped to [0, full_scale]

``light(λ)`` depends on the light channel:

* channel 0: nothing (dark),
* an *excitation* LED (450 nm, 90° geometry): LED leak + water Raman (≈3400 cm⁻¹ shift) +
  chlorophyll-a fluorescence (685 nm, + a weak 735 nm band), proportional to concentration,
* a *transmission* LED (620 / 645 / 660 nm, in line): LED spectrum attenuated by
  ``10^(-A(λ)·L)`` with chlorophyll-like absorption bands (676, 625, 440 nm).

The levels are plausible, not measured. TODO(spectrometer-hw): tune them to real frames.
"""

import math
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from planktosense_analysis.spectrum import AcquisitionSettings

FWHM_TO_SIGMA = 1.0 / (2.0 * math.sqrt(2.0 * math.log(2.0)))
WATER_RAMAN_SHIFT_CM = 3400.0


@dataclass(frozen=True)
class SimLed:
    name: str
    wavelength_nm: float
    fwhm_nm: float
    geometry: Literal["excitation", "transmission"]
    #: Peak counts per ms reaching the detector (leak for excitation LEDs).
    peak_counts_per_ms: float


DEFAULT_LEDS: dict[int, SimLed] = {
    1: SimLed("excitation_450", 450.0, 20.0, "excitation", 900.0),
    2: SimLed("led_620", 620.0, 18.0, "transmission", 1200.0),
    3: SimLed("led_645", 645.0, 18.0, "transmission", 1200.0),
    4: SimLed("led_660", 660.0, 18.0, "transmission", 1200.0),
}

#: Chlorophyll-like absorption bands: (center nm, sigma nm, relative height).
ABSORPTION_BANDS: tuple[tuple[float, float, float], ...] = (
    (676.0, 13.0, 1.0),
    (625.0, 15.0, 0.2),
    (440.0, 20.0, 2.3),
)


@dataclass(frozen=True)
class SimulatorConfig:
    n_pixels: int = 2048
    wavelength_start_nm: float = 200.0
    wavelength_end_nm: float = 1000.0
    #: S11639: max 10 MHz pixel clock; 2048 + overhead clocks per line -> max 4672 lines/s.
    pixel_clock_hz: float = 10e6
    line_overhead_clocks: int = 92
    min_integration_time_us: int = 10
    max_integration_time_us: int = 1_000_000
    #: ADC full scale after the FPGA combines the samples of a pixel (14-bit).
    full_scale: int = 16383
    dark_offset: float = 600.0
    fixed_pattern_sigma: float = 12.0
    dark_current_per_ms: float = 0.5
    read_noise: float = 3.0
    electrons_per_count: float = 4.0
    leds: dict[int, SimLed] = field(default_factory=lambda: dict(DEFAULT_LEDS))
    raman_counts_per_ms: float = 25.0
    raman_sigma_cm: float = 200.0
    chlorophyll_ug_per_l: float = 5.0
    fluorescence_counts_per_ms_per_ug: float = 30.0
    fluorescence_center_nm: float = 685.0
    fluorescence_sigma_nm: float = 10.0
    fluorescence_secondary: tuple[float, float, float] = (735.0, 15.0, 0.15)
    #: Decadic absorbance per µg/L per cm at the 676 nm peak (in vivo ~7e-5).
    specific_absorbance: float = 7e-5
    path_length_cm: float = 1.0
    #: Multiplies every LED (saturated / low-signal scenarios).
    light_scale: float = 1.0
    #: Relative LED intensity change per second (drifting-LED scenario).
    led_drift_per_s: float = 0.0
    seed: int | None = None

    @property
    def max_lines_per_s(self) -> float:
        return self.pixel_clock_hz / (self.n_pixels + self.line_overhead_clocks)


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    overrides: dict[str, Any] = field(default_factory=dict)
    #: Phase roles a measurement sequence should skip in this scenario.
    drop_roles: frozenset[str] = frozenset()


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in (
        Scenario("normal", "plausible levels, 5 µg/L"),
        Scenario("saturated", "LEDs 30x too bright: frames clip", {"light_scale": 30.0}),
        Scenario(
            "low_signal",
            "LEDs at 2 %, 0.05 µg/L: fluorescence lost in noise",
            {"light_scale": 0.02, "chlorophyll_ug_per_l": 0.05},
        ),
        Scenario("drifting_led", "LED intensity +0.2 %/s", {"led_drift_per_s": 0.002}),
        Scenario(
            "missing_dark",
            "the measurement sequence runs without its dark phase",
            drop_roles=frozenset({"dark"}),
        ),
    )
}


def scenario_config(name: str, **overrides: Any) -> SimulatorConfig:
    try:
        scenario = SCENARIOS[name]
    except KeyError:
        raise ValueError(f"unknown scenario {name!r}; known: {sorted(SCENARIOS)}") from None
    return replace(SimulatorConfig(), **{**scenario.overrides, **overrides})


def raman_wavelength_nm(excitation_nm: float, shift_cm: float = WATER_RAMAN_SHIFT_CM) -> float:
    return 1e7 / (1e7 / excitation_nm - shift_cm)


class SpectrumSimulator:
    def __init__(self, config: SimulatorConfig | None = None) -> None:
        self.config = config or SimulatorConfig()
        c = self.config
        self.rng = np.random.default_rng(c.seed)
        self.wavelengths = np.linspace(c.wavelength_start_nm, c.wavelength_end_nm, c.n_pixels)
        # Fixed-pattern noise is a property of the sensor: same in every frame (own seed).
        fpn_rng = np.random.default_rng(None if c.seed is None else c.seed + 1)
        self.fixed_pattern = fpn_rng.normal(0.0, c.fixed_pattern_sigma, c.n_pixels)
        self._light_cache: dict[int, NDArray[np.float64]] = {}

    # --------------------------------------------------------------- timing

    def frame_period_s(self, integration_time_us: int) -> float:
        """Line period: integration time, but never faster than the readout allows."""
        return max(integration_time_us * 1e-6, 1.0 / self.config.max_lines_per_s)

    def validate(self, settings: AcquisitionSettings) -> None:
        c = self.config
        if (
            not c.min_integration_time_us
            <= settings.integration_time_us
            <= (c.max_integration_time_us)
        ):
            raise ValueError(
                f"integration_time_us must be {c.min_integration_time_us}.."
                f"{c.max_integration_time_us}"
            )
        if settings.light_channel and settings.light_channel not in c.leds:
            raise ValueError(f"no light channel {settings.light_channel}")

    # ----------------------------------------------------------------- light

    def _gauss(self, center: float, sigma: float) -> NDArray[np.float64]:
        return np.exp(-0.5 * ((self.wavelengths - center) / sigma) ** 2)

    def absorbance(self) -> NDArray[np.float64]:
        """Decadic sample absorbance over the path length, per pixel."""
        c = self.config
        bands = sum(h * self._gauss(mu, s) for mu, s, h in ABSORPTION_BANDS)
        return np.asarray(
            c.chlorophyll_ug_per_l * c.specific_absorbance * c.path_length_cm * bands,
            dtype=np.float64,
        )

    def fluorescence(self) -> NDArray[np.float64]:
        c = self.config
        mu2, s2, h2 = c.fluorescence_secondary
        shape = self._gauss(c.fluorescence_center_nm, c.fluorescence_sigma_nm) + h2 * self._gauss(
            mu2, s2
        )
        return np.asarray(
            c.chlorophyll_ug_per_l * c.fluorescence_counts_per_ms_per_ug * shape, dtype=np.float64
        )

    def light_counts_per_ms(self, light_channel: int, t: float = 0.0) -> NDArray[np.float64]:
        """Light reaching the detector (counts/ms, before noise) for a channel at time ``t``."""
        c = self.config
        if light_channel == 0:
            return np.zeros(c.n_pixels)
        if light_channel not in self._light_cache:
            led = c.leds[light_channel]
            spectrum = led.peak_counts_per_ms * self._gauss(
                led.wavelength_nm, led.fwhm_nm * FWHM_TO_SIGMA
            )
            if led.geometry == "excitation":
                raman_nm = raman_wavelength_nm(led.wavelength_nm)
                raman_sigma_nm = c.raman_sigma_cm * raman_nm**2 / 1e7
                spectrum = (
                    spectrum
                    + c.raman_counts_per_ms * self._gauss(raman_nm, raman_sigma_nm)
                    + self.fluorescence()
                )
            else:
                spectrum = spectrum * 10.0 ** (-self.absorbance())
            self._light_cache[light_channel] = spectrum
        scale = c.light_scale * (1.0 + c.led_drift_per_s * t)
        return self._light_cache[light_channel] * scale

    def expected_counts(self, settings: AcquisitionSettings, t: float = 0.0) -> NDArray[np.float64]:
        c = self.config
        t_ms = settings.integration_time_ms
        return (
            c.dark_offset
            + self.fixed_pattern
            + (c.dark_current_per_ms + self.light_counts_per_ms(settings.light_channel, t)) * t_ms
        )

    # ---------------------------------------------------------------- frames

    def frames(self, settings: AcquisitionSettings, n: int, t: float = 0.0) -> NDArray[np.uint16]:
        """``n`` noisy raw frames, shape ``(n, n_pixels)``, taken at time ``t`` (s)."""
        c = self.config
        mean = self.expected_counts(settings, t)
        signal = np.clip(mean - c.dark_offset - self.fixed_pattern, 0.0, None)
        sigma = np.sqrt(c.read_noise**2 + signal / c.electrons_per_count)
        noisy = mean + self.rng.standard_normal((n, c.n_pixels)) * sigma
        out: NDArray[np.uint16] = np.clip(np.rint(noisy), 0, c.full_scale).astype(np.uint16)
        return out

    def is_saturated(self, frames: NDArray[np.uint16]) -> NDArray[np.bool_]:
        return np.asarray(frames.max(axis=1) >= self.config.full_scale)

    # ------------------------------------------------------------------ INFO

    def info(self, firmware: str = "simulator") -> dict[str, Any]:
        """Device description in the protocol's INFO format."""
        c = self.config
        return {
            "device": "simulated-redpitaya",
            "firmware": firmware,
            "sensor": "S11639-01 (simulated)",
            "n_pixels": c.n_pixels,
            "pixel_format": 0,
            "full_scale": c.full_scale,
            "max_lines_per_s": round(c.max_lines_per_s, 1),
            "integration_time_us": {
                "min": c.min_integration_time_us,
                "max": c.max_integration_time_us,
            },
            "light_channels": {
                str(ch): {"name": led.name, "wavelength_nm": led.wavelength_nm}
                for ch, led in sorted(c.leds.items())
            },
            "wavelength_calibration": None,
        }
