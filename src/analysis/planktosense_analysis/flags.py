# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Quality flags attached to processed spectra and chlorophyll results."""

from enum import StrEnum


class QualityFlag(StrEnum):
    #: At least one raw frame reached the saturation threshold.
    SATURATED = "SATURATED"
    #: Signal-to-noise ratio below the configured minimum.
    LOW_SNR = "LOW_SNR"
    #: The estimate is below zero.
    NEGATIVE = "NEGATIVE"
    #: No dark spectrum with a matching integration time; values are not dark-subtracted.
    NO_DARK = "NO_DARK"
    #: A reference / blank phase the method needs is missing.
    NO_REFERENCE = "NO_REFERENCE"
    #: The reference / blank is older than the configured maximum age.
    STALE_REFERENCE = "STALE_REFERENCE"
    #: No chlorophyll calibration loaded: the value is in relative units (RFU / AU).
    UNCALIBRATED = "UNCALIBRATED"
    #: The fluorescence peak is outside the expected window.
    PEAK_SHIFTED = "PEAK_SHIFTED"
    #: The measured value is above the range covered by the calibration standards.
    ABOVE_CALIBRATION_RANGE = "ABOVE_CALIBRATION_RANGE"
    #: The measured value is below the range covered by the calibration standards.
    BELOW_CALIBRATION_RANGE = "BELOW_CALIBRATION_RANGE"
    #: Frames were lost (counter gaps, queue overflow, reconnect) during the measurement.
    FRAMES_DROPPED = "FRAMES_DROPPED"
    #: The coefficients used are unvalidated placeholders (absorbance method defaults).
    PLACEHOLDER_COEFFICIENTS = "PLACEHOLDER_COEFFICIENTS"


#: Flags that make ``ok`` false unless the configuration says otherwise.
DEFAULT_FATAL_FLAGS: frozenset[QualityFlag] = frozenset(
    {
        QualityFlag.SATURATED,
        QualityFlag.NO_DARK,
        QualityFlag.NO_REFERENCE,
        QualityFlag.FRAMES_DROPPED,
    }
)


def parse_flags(names: object) -> frozenset[QualityFlag]:
    """Parse a list of flag names (from TOML / MQTT); raises ``ValueError`` on unknown names."""
    if not isinstance(names, (list, tuple, set, frozenset)):
        raise ValueError(f"expected a list of quality flag names, got {names!r}")
    try:
        return frozenset(QualityFlag(str(n)) for n in names)
    except ValueError as e:
        raise ValueError(f"unknown quality flag: {e}") from None
