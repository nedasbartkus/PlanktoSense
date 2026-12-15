import time
from datetime import UTC, datetime

from metrics.main import MetricsService
from metrics.registry import MetricRegistry
from planktosense_common import ServiceState
from planktosense_common.testing import attach_fake_client, contract_violations

SAMPLE_TIME = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)
NOW = SAMPLE_TIME.timestamp()
T = SAMPLE_TIME.isoformat().replace("+00:00", "Z")


def envelope(values: dict, units: dict | None = None, t: str = T):
    return {"t": t, "values": values, "unit": units or {}, "seq": 0}


def test_numeric_values_become_labelled_gauges():
    registry = MetricRegistry()
    registry.observe(
        "data/oxygen",
        envelope({"o2": 97.25, "temperature": 15.0}, {"o2": "%air_sat", "temperature": "degC"}),
        NOW,
    )
    text = registry.render(NOW)
    assert 'planktosense_value{metric="o2",service="oxygen",unit="%air_sat"} 97.25' in text
    assert 'planktosense_value{metric="temperature",service="oxygen",unit="degC"} 15' in text
    assert "# TYPE planktosense_value gauge" in text


def test_string_values_become_labels_and_booleans_become_zero_or_one():
    registry = MetricRegistry()
    registry.observe("data/classifier", envelope({"label": "copepod", "confidence": 0.9}), NOW)
    registry.observe("data/optical", envelope({"pd1": 3.5, "led_on": True}), NOW)
    text = registry.render(NOW)
    assert (
        'planktosense_value{label="copepod",metric="confidence",service="classifier",unit=""} 0.9'
        in text
    )
    assert 'planktosense_value{metric="led_on",service="optical",unit=""} 1' in text


def test_spectrometer_arrays_are_reduced_to_scalars():
    registry = MetricRegistry()
    registry.observe(
        "data/spectrometer/preview",
        envelope(
            {"wavelength_nm": [400.0, 500.0, 600.0], "counts": [1.0, 5.0, 2.0]},
            {"wavelength_nm": "nm", "counts": "counts"},
        ),
        NOW,
    )
    text = registry.render(NOW)
    assert 'planktosense_spectrum_peak_wavelength{service="spectrometer"} 500' in text
    assert 'planktosense_spectrum_peak_counts{service="spectrometer"} 5' in text
    assert 'planktosense_spectrum_total_counts{service="spectrometer"} 8' in text
    assert 'planktosense_array_max{metric="counts",service="spectrometer"} 5' in text
    # Raw arrays never become planktosense_value series, only derived scalars.
    assert 'planktosense_value{metric="wavelength_nm"' not in text
    assert 'planktosense_value{metric="counts"' not in text


def test_stale_measurements_expire_but_retained_state_does_not():
    registry = MetricRegistry(ttl=10)
    registry.observe("data/ph", envelope({"ph": 8.0}), NOW)
    registry.observe("health/ph", "online", NOW)
    assert "planktosense_value" in registry.render(NOW + 5)
    assert "planktosense_value" not in registry.render(NOW + 20)
    assert 'planktosense_service_up{service="ph"} 1' in registry.render(NOW + 20)
    registry.observe("health/ph", "offline", NOW + 21)
    assert 'planktosense_service_up{service="ph"} 0' in registry.render(NOW + 21)


def test_status_errors_are_exposed():
    registry = MetricRegistry()
    registry.observe("status/oxygen", {"status": "error", "detail": "not implemented"}, NOW)
    assert 'planktosense_service_error{service="oxygen"} 1' in registry.render(NOW)
    registry.observe("status/oxygen", {"status": "running"}, NOW)
    assert 'planktosense_service_error{service="oxygen"} 0' in registry.render(NOW)


async def test_service_routes_messages_without_contract_violations():
    service = MetricsService()
    client = attach_fake_client(service)
    await service.publish_status(ServiceState.RUNNING)
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    await service.handle_message("data/oxygen", envelope({"o2": 97.0}, t=now))
    await service.handle_message("health/oxygen", "online")
    await service.handle_message("status/oxygen", {"status": "running"})
    reply = await service.dispatch("sensor/metrics", {"action": "get-configuration"})
    assert not contract_violations(service, client)
    assert reply["result"]["port"] == 8000
    assert 'planktosense_value{metric="o2",service="oxygen",unit=""} 97' in service.registry.render(
        time.time()
    )
