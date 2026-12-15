import pytest

from gaudi_tests.camera import (
    CameraError,
    parse_controls,
    parse_fmt_video,
    parse_formats,
    parse_get_controls,
    parse_info,
)

from .conftest import fixture_text


def test_parse_controls_gaudi():
    c = parse_controls(fixture_text("video0_controls.txt"))
    assert "gain" not in c
    assert c["gamma"].min == 100 and c["gamma"].max == 500 and c["gamma"].default == 400
    assert c["brightness"].min == -64 and c["brightness"].max == 64
    exp = c["exposure_time_absolute"]
    assert (exp.min, exp.max, exp.value) == (50, 10000, 166)
    assert exp.inactive and exp.settable
    assert c["auto_exposure"].type == "menu"
    assert c["auto_exposure"].menu == {1: "Manual Mode", 3: "Aperture Priority Mode"}
    assert c["power_line_frequency"].menu == {0: "Disabled", 1: "50 Hz", 2: "60 Hz"}
    assert c["white_balance_automatic"].type == "bool"
    assert (c["white_balance_automatic"].min, c["white_balance_automatic"].max) == (0, 1)
    assert c["white_balance_temperature"].flags == ("inactive", "has-min-max")
    assert c["pan_absolute"].step == 3600
    assert c["brightness"].id == 0x00980900
    assert c["gamma"].range_text() == "100..500"
    assert c["pan_absolute"].range_text() == "-57600..57600 step 3600"


def test_parse_controls_webcam_rect_and_bitmask():
    c = parse_controls(fixture_text("video2_controls.txt"))
    roi = c["region_of_interest_rectangle"]
    assert roi.type == "rect" and not roi.settable
    assert roi.value == "(0,0)/1x1"
    assert "has-payload" in roi.flags
    assert c["region_of_interest_auto_ctrls"].type == "bitmask"
    assert c["power_line_frequency"].default == 2


def test_parse_formats_gaudi():
    modes = parse_formats(fixture_text("video0_formats.txt"))
    yuyv = {m.size: m for m in modes if m.fourcc == "YUYV"}
    mjpg = {m.size: m for m in modes if m.fourcc == "MJPG"}
    assert len(yuyv) == 8 and len(mjpg) == 8
    assert yuyv["1280x800"].fps == (10.0, 5.0)
    assert yuyv["640x480"].max_fps == 30.0
    assert yuyv["848x480"].max_fps == 15.0
    assert mjpg["1280x800"].max_fps == 30.0
    assert yuyv["1280x800"].description == "YUYV 4:2:2"


def test_parse_info_capture_vs_metadata():
    gaudi = parse_info(fixture_text("video0_info.txt"))
    assert gaudi.card == "HD Camera: HD Camera"
    assert gaudi.driver == "uvcvideo"
    assert gaudi.bus_info == "usb-0000:08:00.3-2"
    assert gaudi.is_capture
    meta = parse_info(fixture_text("video1_info.txt"))
    # The Capabilities list has "Video Capture" for the whole device, Device Caps does not.
    assert "Video Capture" in meta.capabilities
    assert not meta.is_capture
    assert meta.card == "HD Camera: HD Camera"  # not overwritten by "Media Driver Info"


def test_parse_get_controls_with_menu_label():
    got = parse_get_controls(fixture_text("video0_get.txt"))
    assert got == {
        "brightness": 0,
        "gamma": 400,
        "white_balance_automatic": 1,
        "auto_exposure": 3,
        "exposure_time_absolute": 166,
    }


def test_parse_fmt_video():
    assert parse_fmt_video(fixture_text("video0_fmt.txt")) == ("YUYV", 640, 480)
    with pytest.raises(CameraError):
        parse_fmt_video("nonsense")
