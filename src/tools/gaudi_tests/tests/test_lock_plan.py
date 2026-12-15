import pytest

from gaudi_tests.camera import lock_plan, parse_controls

from .conftest import fixture_text

GAUDI = parse_controls(fixture_text("video0_controls.txt"))


def _lock(**kw):
    return lock_plan(GAUDI, **{"exposure": 100, **kw})


def test_gaudi_lock_values():
    plan = _lock()
    values = {t.name: t.value for t in plan.targets}
    assert values["auto_exposure"] == 1
    assert values["exposure_dynamic_framerate"] == 0
    assert values["white_balance_automatic"] == 0
    assert values["white_balance_temperature"] == 4600  # default
    assert values["exposure_time_absolute"] == 100
    assert values["gamma"] == 100  # lowest
    assert values["sharpness"] == 0
    assert values["backlight_compensation"] == 0
    assert values["power_line_frequency"] == 0
    assert values["zoom_absolute"] == 0
    assert values["pan_absolute"] == 0 and values["tilt_absolute"] == 0
    assert values["contrast"] == 38 and values["saturation"] == 64 and values["hue"] == 0
    assert values["brightness"] == 0


def test_auto_switches_before_their_values():
    names = [t.name for t in _lock().targets]
    assert names.index("auto_exposure") < names.index("exposure_time_absolute")
    assert names.index("white_balance_automatic") < names.index("white_balance_temperature")
    assert names.index("exposure_dynamic_framerate") < names.index("exposure_time_absolute")


def test_missing_gain_is_a_warning_not_a_failure():
    plan = _lock()
    assert plan.missing == {"gain": "warn"}
    assert plan.unmanaged == ()


def test_overrides():
    plan = _lock(exposure=400, wb_temperature=6500, gamma=250, brightness=-10)
    values = {t.name: t.value for t in plan.targets}
    assert values["exposure_time_absolute"] == 400
    assert values["white_balance_temperature"] == 6500
    assert values["gamma"] == 250
    assert values["brightness"] == -10


@pytest.mark.parametrize("kw", [{"exposure": 20000}, {"gamma": 50}, {"brightness": 100}])
def test_out_of_range_rejected(kw):
    with pytest.raises(ValueError, match="outside"):
        _lock(**kw)


def test_no_manual_exposure_is_a_failure():
    controls = {k: v for k, v in GAUDI.items() if k not in ("auto_exposure",)}
    plan = lock_plan(controls, exposure=100)
    assert plan.missing["auto_exposure"] == "fail"


def test_webcam_unmanaged_controls_listed():
    plan = lock_plan(parse_controls(fixture_text("video2_controls.txt")), exposure=100)
    assert "region_of_interest_rectangle" in plan.unmanaged
    values = {t.name: t.value for t in plan.targets}
    assert values["gamma"] == 0  # webcam range 0..100


def test_overrides_replace_or_add_and_are_checked():
    plan = lock_plan(GAUDI, exposure=100, overrides={"saturation": 0, "contrast": 50})
    values = {t.name: (t.value, t.reason) for t in plan.targets}
    assert values["saturation"] == (0, "--set")
    assert values["contrast"] == (50, "--set")
    assert sum(t.name == "saturation" for t in plan.targets) == 1
    with pytest.raises(ValueError, match="outside"):
        lock_plan(GAUDI, exposure=100, overrides={"saturation": 500})
    with pytest.raises(ValueError, match="no such control"):
        lock_plan(GAUDI, exposure=100, overrides={"gain": 3})
