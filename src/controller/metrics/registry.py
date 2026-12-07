""" Expose Prometheus for MQTT sensor envelopes.

Every numeric scalar in a ``data/<name>`` envelope becomes a ``planktosense_value``
gauge labelled by ``service``, ``metric`` and ``unit``. String values (currently
only the classifier's ``label``) become extra labels on those gauges, so e.g. confidence
can be grouped by class. Arrays (spectrometer previews) are reduced to a few
scalar gauges; raw spectra stay on disk.

Metrics are gauges holding the *latest* value seen for a series. Prometheus
pulls them every few seconds; transients between scrapes are lost, which is
fine for the ~1 Hz sensor stream. Measurement samples older than ``ttl`` are
dropped so a stopped sensor does not leave a frozen value. Retained health and
status metrics never expire.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

HELP: dict[str, str] = {
    "planktosense_value": "Latest numeric value from a data/<name> envelope.",
    "planktosense_array_max": "Largest element of a numeric array field.",
    "planktosense_array_sum": "Sum of a numeric array field.",
    "planktosense_array_argmax": "Index of the largest element of a numeric array field.",
    "planktosense_spectrum_peak_wavelength": "Wavelength of the brightest spectrometer pixel.",
    "planktosense_spectrum_peak_counts": "Counts at the brightest spectrometer pixel.",
    "planktosense_spectrum_total_counts": "Sum of all spectrometer preview counts.",
    "planktosense_service_up": "1 if health/<service> is online, 0 if offline.",
    "planktosense_service_error": "1 if status/<service> reports an error, 0 otherwise.",
}

# These mirror retained broker state, so they stay valid indefinitely.
STATE_METRICS = frozenset({"planktosense_service_up", "planktosense_service_error"})


@dataclass(frozen=True)
class Sample:
    value: float
    seen_at: float


def _numbers(values: Any) -> list[float]:
    """Finite numeric elements of an array, ignoring booleans."""
    if not isinstance(values, list):
        return []
    return [
        float(value)
        for value in values
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    ]


def _parse_time(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.timestamp() if parsed.tzinfo is not None else None


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format(value: float) -> str:
    return format(value, ".10g")


class MetricRegistry:
    """In-memory last-value store, shared by the MQTT loop and the HTTP server."""

    def __init__(self, *, ttl: float = 300.0, string_labels: bool = True) -> None:
        self.ttl = ttl
        self.string_labels = string_labels
        self.samples: dict[tuple[str, tuple[tuple[str, str], ...]], Sample] = {}

    def describe(self) -> dict[str, Any]:
        return {"series": len(self.samples), "ttl_seconds": self.ttl}

    def _set(self, name: str, labels: dict[str, str], value: float, now: float) -> None:
        if not math.isfinite(value):
            return
        key = (name, tuple(sorted(labels.items())))
        self.samples[key] = Sample(float(value), now)

    def observe(self, topic: str, payload: Any, now: float) -> None:
        """Fold one MQTT message into the registry."""
        family, _, rest = topic.partition("/")
        if family == "data":
            self._observe_data(rest, payload, now)
        elif family == "health":
            self._observe_health(rest, payload, now)
        elif family == "status":
            self._observe_status(rest, payload, now)

    def _observe_data(self, rest: str, payload: Any, now: float) -> None:
        service = rest.split("/", 1)[0]
        if not isinstance(payload, dict):
            return
        values = payload.get("values")
        units = payload.get("unit")
        if not isinstance(values, dict) or not isinstance(units, dict):
            return
        seen = _parse_time(payload.get("t"))
        if seen is not None and now - seen > self.ttl:
            return

        extra: dict[str, str] = {}
        if self.string_labels:
            for key, value in values.items():
                if isinstance(value, str):
                    extra[key] = value

        for key, value in values.items():
            labels = {
                "metric": key,
                "service": service,
                "unit": str(units.get(key, "")),
                **extra,
            }
            if isinstance(value, bool):
                self._set("planktosense_value", labels, float(value), now)
            elif isinstance(value, (int, float)):
                self._set("planktosense_value", labels, float(value), now)
            elif isinstance(value, list):
                numbers = _numbers(value)
                if not numbers:
                    continue
                array_labels = {"metric": key, "service": service}
                self._set("planktosense_array_max", array_labels, max(numbers), now)
                self._set("planktosense_array_sum", array_labels, math.fsum(numbers), now)
                self._set(
                    "planktosense_array_argmax",
                    array_labels,
                    float(numbers.index(max(numbers))),
                    now,
                )
        self._derive_spectrum(service, values, now)

    def _derive_spectrum(self, service: str, values: dict[str, Any], now: float) -> None:
        """spectrometer's two arrays are not metrics, so reduce them to three scalars."""
        if service != "spectrometer":
            return
        counts = _numbers(values.get("counts"))
        wavelengths = _numbers(values.get("wavelength_nm"))
        if not counts or len(counts) != len(wavelengths):
            return
        peak = counts.index(max(counts))
        labels = {"service": service}
        self._set("planktosense_spectrum_peak_wavelength", labels, wavelengths[peak], now)
        self._set("planktosense_spectrum_peak_counts", labels, counts[peak], now)
        self._set("planktosense_spectrum_total_counts", labels, math.fsum(counts), now)

    def _observe_health(self, rest: str, payload: Any, now: float) -> None:
        if payload not in ("online", "offline"):
            return
        value = 1.0 if payload == "online" else 0.0
        self._set("planktosense_service_up", {"service": rest}, value, now)

    def _observe_status(self, rest: str, payload: Any, now: float) -> None:
        if not isinstance(payload, dict):
            return
        value = 1.0 if payload.get("status") == "error" else 0.0
        self._set("planktosense_service_error", {"service": rest.split("/", 1)[0]}, value, now)

    def render(self, now: float, *, ttl: float | None = None) -> str:
        """Return the Prometheus text exposition format (version 0.0.4)."""
        expiry = self.ttl if ttl is None else ttl
        by_name: dict[str, list[str]] = {}
        for (name, labels), sample in sorted(self.samples.items()):
            if name not in STATE_METRICS and now - sample.seen_at > expiry:
                continue
            label_text = ",".join(f'{key}="{_escape(value)}"' for key, value in labels)
            by_name.setdefault(name, []).append(f"{name}{{{label_text}}} {_format(sample.value)}")
        lines: list[str] = []
        for name, rows in by_name.items():
            lines.append(f"# HELP {name} {HELP[name]}")
            lines.append(f"# TYPE {name} gauge")
            lines.extend(rows)
        return "\n".join(lines) + ("\n" if lines else "")
