import json

import numpy as np
import pytest

from gaudi_tests.camera import (
    Camera,
    CameraError,
    CameraSettings,
    ControlError,
    ControlTarget,
    Frames,
    V4L2Ctl,
    resolve_device,
)

from .conftest import FakeCapture


def make_camera(link, fake, capture=None):
    cap = capture or FakeCapture()
    cam = Camera(link, ctl=V4L2Ctl("/dev/video0", runner=fake), capture_factory=lambda p: cap)
    return cam, cap


@pytest.mark.parametrize("bad", ["0", "2", 0, " 1 "])
def test_bare_index_refused(bad):
    with pytest.raises(CameraError, match="bare camera index"):
        resolve_device(bad)


def test_resolve_by_id(camera_node):
    path, node = resolve_device(camera_node)
    assert path == camera_node
    assert node.name == "video0"


def test_resolve_missing_or_not_video(tmp_path):
    with pytest.raises(CameraError, match="does not exist"):
        resolve_device(tmp_path / "nope")
    other = tmp_path / "media0"
    other.touch()
    with pytest.raises(CameraError, match="not a /dev/videoN"):
        resolve_device(other)


def test_set_controls_reads_back(camera_node, fake_v4l2):
    cam, _ = make_camera(camera_node, fake_v4l2)
    results = cam.set_controls(
        [ControlTarget("auto_exposure", 1, ""), ControlTarget("exposure_time_absolute", 200, "")]
    )
    assert all(r.ok for r in results)
    assert fake_v4l2.values["exposure_time_absolute"] == 200
    assert cam.verify_controls({"exposure_time_absolute": 200}) == {}


def test_control_that_does_not_stick_fails(camera_node, fake_v4l2):
    fake_v4l2.ignore.add("gamma")
    cam, _ = make_camera(camera_node, fake_v4l2)
    with pytest.raises(ControlError, match="gamma=100: reads back 400") as e:
        cam.set_controls({"gamma": 100, "sharpness": 0})
    by_name = {r.name: r for r in e.value.results}
    assert not by_name["gamma"].ok and by_name["gamma"].readback == 400
    assert by_name["sharpness"].ok  # the others were still tried


def test_control_set_error_fails(camera_node, fake_v4l2):
    fake_v4l2.fail.add("hue")
    cam, _ = make_camera(camera_node, fake_v4l2)
    with pytest.raises(ControlError, match="Input/output error"):
        cam.set_controls({"hue": 5})
    results = cam.set_controls({"hue": 5}, check=False)
    assert not results[0].ok


def test_out_of_range_control_fails(camera_node, fake_v4l2):
    cam, _ = make_camera(camera_node, fake_v4l2)
    with pytest.raises(ControlError, match="out of range"):
        cam.set_controls({"exposure_time_absolute": 1})


def test_verify_controls_reports_drift(camera_node, fake_v4l2):
    cam, _ = make_camera(camera_node, fake_v4l2)
    cam.set_controls({"gamma": 100})
    fake_v4l2.values["gamma"] = 400  # something reset it
    assert cam.verify_controls({"gamma": 100}) == {"gamma": (100, 400)}


def test_open_and_grab_yuyv(camera_node, fake_v4l2):
    fake_v4l2.fmt = ("YUYV", 1280, 800)
    cam, cap = make_camera(camera_node, fake_v4l2)
    cam.open("YUYV", 1280, 800, 10)
    import cv2

    assert cap.props[cv2.CAP_PROP_CONVERT_RGB] == 0  # raw YUYV, converted by us
    frames = cam.grab(3)
    assert frames.bgr.shape == (3, 800, 1280, 3) and frames.bgr.dtype == np.uint8
    assert frames.y is not None and frames.y.shape == (3, 800, 1280)
    assert frames.y.min() >= 60 and frames.y.max() <= 62
    # Neutral chroma -> gray BGR, identical in all channels.
    assert np.all(frames.bgr[..., 0] == frames.bgr[..., 2])
    cam.flush(4)
    assert cap.grabs == 4
    cam.close()
    assert cap.released


def test_yuyv_conversion_matches_opencv(camera_node, fake_v4l2):
    import cv2

    rng = np.random.default_rng(1)
    raw = rng.integers(0, 256, (800, 1280, 2), dtype=np.uint8)
    fake_v4l2.fmt = ("YUYV", 1280, 800)
    cam, _ = make_camera(camera_node, fake_v4l2, FakeCapture(frames_fn=lambda i: raw))
    cam.open("YUYV", 1280, 800, 10)
    f = cam.grab(1)
    assert np.array_equal(f.bgr[0], cv2.cvtColor(raw, cv2.COLOR_YUV2BGR_YUYV))
    assert np.array_equal(f.y[0], raw[..., 0])


def test_open_mjpg_returns_bgr_without_y(camera_node, fake_v4l2):
    fake_v4l2.fmt = ("MJPG", 1280, 800)
    cam, _ = make_camera(camera_node, fake_v4l2, FakeCapture(accept=("MJPG", 1280, 800)))
    cam.open("MJPG", 1280, 800, 10)
    f = cam.grab(2)
    assert f.y is None and f.bgr.shape == (2, 800, 1280, 3)


def test_open_rejects_wrong_size(camera_node, fake_v4l2):
    cam, cap = make_camera(camera_node, fake_v4l2, FakeCapture(accept=("YUYV", 640, 480)))
    with pytest.raises(CameraError, match="camera gives"):
        cam.open("YUYV", 1280, 800, 10)
    assert cap.released and not cam.is_open


def test_open_rejects_wrong_driver_format(camera_node, fake_v4l2):
    fake_v4l2.fmt = ("MJPG", 1280, 800)
    cam, _ = make_camera(camera_node, fake_v4l2)
    with pytest.raises(CameraError, match="driver reports"):
        cam.open("YUYV", 1280, 800, 10)


def test_open_rejects_wrong_fps(camera_node, fake_v4l2):
    fake_v4l2.fmt = ("YUYV", 1280, 800)
    cam, _ = make_camera(camera_node, fake_v4l2, FakeCapture(fps=5.0))
    with pytest.raises(CameraError, match="fps"):
        cam.open("YUYV", 1280, 800, 10)


def test_grab_requires_open(camera_node, fake_v4l2):
    cam, _ = make_camera(camera_node, fake_v4l2)
    with pytest.raises(CameraError, match="not open"):
        cam.grab(1)


def test_frames_fps():
    f = Frames(np.zeros((5, 1, 1, 3), np.uint8), np.array([0.0, 0.1, 0.2, 0.3, 0.4]))
    assert f.fps == pytest.approx(10.0)
    assert len(f) == 5


def test_camera_settings_roundtrip(tmp_path):
    s = CameraSettings(
        "/dev/v4l/by-id/x",
        "/dev/video0",
        "HD Camera",
        "YUYV",
        1280,
        800,
        10.0,
        {"exposure_time_absolute": 250, "gamma": 100},
    )
    assert s.integration_time_us == 25000
    p = tmp_path / "camera_settings.json"
    s.save(p)
    assert json.loads(p.read_text())["integration_time_us"] == 25000
    assert CameraSettings.load(p) == s


def test_settings_from_camera(camera_node, fake_v4l2):
    fake_v4l2.fmt = ("YUYV", 1280, 800)
    cam, _ = make_camera(camera_node, fake_v4l2)
    cam.open("YUYV", 1280, 800, 10)
    s = cam.settings()
    assert s.card == "HD Camera: HD Camera"
    assert s.device == str(camera_node)
    assert s.controls["gamma"] == 400
    assert "region_of_interest_rectangle" not in s.controls


def test_grab_rows_crops_each_frame(camera_node, fake_v4l2):
    fake_v4l2.fmt = ("YUYV", 1280, 800)
    cam, _ = make_camera(camera_node, fake_v4l2)
    cam.open("YUYV", 1280, 800, 10)
    f = cam.grab(2, rows=(349, 375))
    assert f.bgr.shape == (2, 26, 1280, 3) and f.y.shape == (2, 26, 1280)
    with pytest.raises(ValueError, match="outside"):
        cam.grab(1, rows=(790, 810))
