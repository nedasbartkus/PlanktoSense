"""Device scan, Gaudi detection, camera confirmation and the ``devices`` command (fake /dev)."""

import argparse
import json
from pathlib import Path

import pytest

from gaudi_tests import prompts
from gaudi_tests.camera import CameraError, V4L2Ctl
from gaudi_tests.commands import devices as devices_cmd
from gaudi_tests.devices import VideoDevice, by_id_links, pick_gaudi, scan, usb_info
from gaudi_tests.run import Run, Status
from gaudi_tests.session import choose_device

from .conftest import FakeV4L2

SUYIN = "usb-Suyin_HD_Camera_200910120001-video-index"
AZUREWAVE = "usb-Azurewave_USB2.0_HD_UVC_WebCam_0x0001-video-index"


def build_tree(root: Path) -> tuple[Path, Path]:
    """This laptop: video0/1 = Suyin (removable), video2/3 = Azurewave webcam (fixed)."""
    dev, sys = root / "dev", root / "sys"
    by_id = dev / "v4l" / "by-id"
    by_id.mkdir(parents=True)
    for n in range(4):
        (dev / f"video{n}").touch()
    for i, n in enumerate((0, 1)):
        (by_id / f"{SUYIN}{i}").symlink_to(f"../../video{n}")
    for i, n in enumerate((2, 3)):
        (by_id / f"{AZUREWAVE}{i}").symlink_to(f"../../video{n}")
    usb = {
        0: ("1-2", "removable", "1e45", "8022", "HD Camera: HD Camera"),
        2: ("1-4", "fixed", "13d3", "56ff", "USB2.0 HD UVC WebCam: USB2.0 HD"),
    }
    for base, (port, removable, vid, pid, name) in usb.items():
        usb_dir = sys / "devices" / "usb1" / port
        for k in (0, 1):
            iface = usb_dir / f"{port}:1.{k}"
            iface.mkdir(parents=True, exist_ok=True)
            cls = sys / "class" / "video4linux" / f"video{base + k}"
            cls.mkdir(parents=True)
            (cls / "device").symlink_to(iface)
            (cls / "name").write_text(name + "\n")
        (usb_dir / "removable").write_text(removable + "\n")
        (usb_dir / "idVendor").write_text(vid + "\n")
        (usb_dir / "idProduct").write_text(pid + "\n")
    return dev, sys


def fake_factory(node: Path) -> V4L2Ctl:
    n = int(node.name.removeprefix("video"))
    if n >= 2:
        raise AssertionError(f"built-in webcam {node} must never be opened")
    fake = FakeV4L2("video0")
    if n % 2 == 1:  # metadata node
        fake.info = (Path(__file__).parent / "fixtures" / "video1_info.txt").read_text()
    return V4L2Ctl(node, runner=fake)


@pytest.fixture
def laptop(tmp_path):
    dev, sys = build_tree(tmp_path)
    return scan(dev, sys, fake_factory), dev


def test_by_id_links_index0_first(tmp_path):
    dev, _ = build_tree(tmp_path)
    links = by_id_links(dev)
    assert [p.name for p in links[dev / "video0"]] == [f"{SUYIN}0"]
    assert [p.name for p in links[dev / "video3"]] == [f"{AZUREWAVE}1"]


def test_usb_info(tmp_path):
    _, sys = build_tree(tmp_path)
    assert usb_info(Path("/dev/video0"), sys) == ("removable", "1e45:8022")
    assert usb_info(Path("/dev/video2"), sys) == ("fixed", "13d3:56ff")
    assert usb_info(Path("/dev/video9"), sys)[0] == "unknown"


def test_scan_finds_gaudi_not_webcam(laptop):
    found, dev = laptop
    assert [d.node.name for d in found] == ["video0", "video1", "video2", "video3"]
    by_node = {d.node.name: d for d in found}
    assert by_node["video0"].identity.is_capture
    assert not by_node["video1"].identity.is_capture
    assert by_node["video1"].formats == []  # metadata nodes are not queried further
    assert by_node["video0"].score > 0 > by_node["video2"].score
    webcam = by_node["video2"]
    assert webcam.builtin and webcam.raw == {} and webcam.controls == {}
    assert webcam.name == "USB2.0 HD UVC WebCam: USB2.0 HD"  # from sysfs
    assert any("not opened" in r for r in webcam.reasons)
    gaudi = pick_gaudi(found)
    assert gaudi is by_node["video0"]
    assert gaudi.path == dev / "v4l" / "by-id" / f"{SUYIN}0"


def test_pick_gaudi_tie_or_none():
    assert pick_gaudi([]) is None
    from gaudi_tests.camera import DeviceIdentity

    ident = DeviceIdentity(device_caps=("Video Capture",))
    a = VideoDevice(Path("/dev/video0"), ident, score=3)
    b = VideoDevice(Path("/dev/video2"), ident, score=3)
    assert pick_gaudi([a, b]) is None
    b.score = 1
    assert pick_gaudi([a, b]) is a


def answers(monkeypatch, *replies):
    it = iter(replies)
    monkeypatch.setattr(prompts, "input_fn", lambda _prompt: next(it))


def ns(**kw):
    return argparse.Namespace(**{"device": None, **kw})


def test_choose_device_confirms_once(laptop, tmp_path, monkeypatch, capsys):
    found, dev = laptop
    run = Run(tmp_path / "results")
    answers(monkeypatch, "y")
    chosen = choose_device(ns(), run, scan_fn=lambda: found)
    assert chosen.node.name == "video0"
    assert "HD Camera" in capsys.readouterr().out
    # Second call in the same run: no prompt (the iterator is exhausted).
    assert choose_device(ns(), run, scan_fn=lambda: found) is chosen
    assert run.summary["recommended"]["GAUDI_DEVICE"]["value"] == str(chosen.path)


def test_choose_device_declined(laptop, tmp_path, monkeypatch):
    found, _ = laptop
    answers(monkeypatch, "n")
    with pytest.raises(prompts.Aborted):
        choose_device(ns(), Run(tmp_path / "results"), scan_fn=lambda: found)


def test_choose_builtin_webcam_refused(laptop, tmp_path):
    found, dev = laptop
    link = dev / "v4l" / "by-id" / f"{AZUREWAVE}0"
    for device in (dev / "video2", link):
        with pytest.raises(CameraError, match="built-in"):
            choose_device(ns(device=str(device)), Run(tmp_path / "r"), lambda: found)


def test_builtin_by_name_even_if_removable_unknown():
    from gaudi_tests.devices import is_builtin

    assert is_builtin("unknown", ["Integrated Camera"])
    assert is_builtin("fixed", ["HD Camera"])
    assert not is_builtin("removable", ["HD Camera: HD Camera"])
    assert not is_builtin("unknown", ["HD Camera: HD Camera"])  # e.g. behind a USB hub


def test_choose_metadata_node_or_bare_index_refused(laptop, tmp_path):
    found, dev = laptop
    with pytest.raises(CameraError, match="not a video capture"):
        choose_device(ns(device=str(dev / "video1")), Run(tmp_path / "r"), lambda: found)
    with pytest.raises(CameraError, match="bare camera index"):
        choose_device(ns(device="0"), Run(tmp_path / "r"), lambda: found)


def test_choose_without_candidate(tmp_path):
    with pytest.raises(CameraError, match="cannot tell"):
        choose_device(ns(), Run(tmp_path / "r"), scan_fn=lambda: [])


def test_devices_command(laptop, tmp_path, monkeypatch):
    found, dev = laptop
    monkeypatch.setattr(devices_cmd.shutil, "which", lambda _: "/usr/bin/v4l2-ctl")
    run = Run(tmp_path / "results")
    status = devices_cmd.run(ns(), run, scan_fn=lambda: found)
    assert status is Status.PASS
    assert run.summary["commands"]["devices"]["gaudi"].endswith(f"{SUYIN}0")
    assert json.loads(run.path("devices.json").read_text())[0]["usb_id"] == "1e45:8022"
    assert run.path("devices/video0_controls.txt").read_text().startswith("\nUser Controls")
    report = run.path("report.md").read_text()
    assert "**probably**" in report
    assert "YUYV: 1280x720 @ 10" in report
    assert "exposure_time_absolute" in report


def test_devices_command_without_v4l2ctl(tmp_path, monkeypatch):
    monkeypatch.setattr(devices_cmd.shutil, "which", lambda _: None)
    run = Run(tmp_path / "results")
    assert devices_cmd.run(ns(), run, scan_fn=lambda: []) is Status.FAIL
    assert "v4l-utils" in run.path("report.md").read_text()
