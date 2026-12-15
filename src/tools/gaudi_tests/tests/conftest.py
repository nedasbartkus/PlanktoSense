"""Shared fakes: a ``v4l2-ctl`` runner backed by captured output, a fake OpenCV capture."""

from pathlib import Path

import numpy as np
import pytest

from gaudi_tests.camera import parse_controls

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text()


FMT_TEMPLATE = """Format Video Capture:
\tWidth/Height      : {w}/{h}
\tPixel Format      : '{fourcc}' (whatever)
\tField             : None
"""


class FakeV4L2:
    """Stands in for ``subprocess.run(["v4l2-ctl", ...])`` on one camera.

    ``prefix`` picks the fixture files (``video0`` = Suyin/Gaudi, ``video2`` = webcam).
    ``fail`` = controls whose set returns an error, ``ignore`` = controls whose set is silently
    ignored (does not stick).
    """

    def __init__(self, prefix: str = "video0") -> None:
        self.prefix = prefix
        self.info = fixture_text(f"{prefix}_info.txt")
        self.controls = parse_controls(fixture_text(f"{prefix}_controls.txt"))
        self.values = {n: c.value for n, c in self.controls.items() if isinstance(c.value, int)}
        self.fail: set[str] = set()
        self.ignore: set[str] = set()
        self.fmt = ("YUYV", 640, 480)
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(argv)
        assert argv[:2] == ["v4l2-ctl", "-d"]
        args = argv[3:]
        if args == ["--info"]:
            return 0, self.info, ""
        if args == ["-L"]:
            return 0, fixture_text(f"{self.prefix}_controls.txt"), ""
        if args == ["--list-formats-ext"]:
            return 0, fixture_text(f"{self.prefix}_formats.txt"), ""
        if args == ["--get-fmt-video"]:
            f, w, h = self.fmt
            return 0, FMT_TEMPLATE.format(fourcc=f, w=w, h=h), ""
        if args[0] == "-C":
            lines = []
            for n in args[1].split(","):
                if n not in self.values:
                    return 255, "", f"unknown control '{n}'\n"
                lines.append(f"{n}: {self.values[n]}")
            return 0, "\n".join(lines) + "\n", ""
        if args[0] == "-c":
            name, _, val = args[1].partition("=")
            if name in self.fail or name not in self.controls:
                return 0, "", f"VIDIOC_S_EXT_CTRLS: failed: Input/output error ({name})\n"
            info = self.controls[name]
            v = int(val)
            if info.min is not None and info.max is not None and not info.min <= v <= info.max:
                return 0, "", "VIDIOC_S_EXT_CTRLS: failed: Numerical result out of range\n"
            if name not in self.ignore:
                self.values[name] = v
            return 0, "", ""
        raise AssertionError(f"unexpected v4l2-ctl call {argv}")


class FakeCapture:
    """Minimal ``cv2.VideoCapture`` (V4L2 backend) delivering synthetic frames."""

    def __init__(self, frames_fn=None, accept=("YUYV", 1280, 800), fps=10.0) -> None:
        import cv2

        self.cv2 = cv2
        self.props: dict[int, float] = {}
        self.accept = accept
        self.max_fps = fps
        self.frames_fn = frames_fn
        self.released = False
        self.reads = 0
        self.grabs = 0

    def isOpened(self) -> bool:  # noqa: N802 (OpenCV API)
        return True

    def set(self, prop: int, value: float) -> bool:
        self.props[prop] = value
        return True

    def get(self, prop: int) -> float:
        cv2 = self.cv2
        if prop == cv2.CAP_PROP_FOURCC:
            return float(cv2.VideoWriter_fourcc(*self.accept[0]))
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return float(self.accept[1])
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return float(self.accept[2])
        if prop == cv2.CAP_PROP_FPS:
            return float(min(self.props.get(prop, self.max_fps), self.max_fps))
        return self.props.get(prop, 0.0)

    def _frame(self) -> np.ndarray:
        w, h = self.accept[1], self.accept[2]
        if self.frames_fn is not None:
            return self.frames_fn(self.reads)
        if self.accept[0] == "YUYV" and not self.props.get(self.cv2.CAP_PROP_CONVERT_RGB, 1):
            f = np.full((h, w, 2), 128, np.uint8)
            return f
        return np.zeros((h, w, 3), np.uint8)

    def read(self):
        self.reads += 1
        return True, self._frame()

    def grab(self) -> bool:
        self.grabs += 1
        return True

    def release(self) -> None:
        self.released = True


@pytest.fixture
def fake_v4l2() -> FakeV4L2:
    return FakeV4L2("video0")


@pytest.fixture
def camera_node(tmp_path: Path) -> Path:
    """A fake /dev tree: dev/video0 plus a by-id link to it."""
    dev = tmp_path / "dev"
    (dev / "v4l" / "by-id").mkdir(parents=True)
    node = dev / "video0"
    node.touch()
    link = dev / "v4l" / "by-id" / "usb-Suyin_HD_Camera_200910120001-video-index0"
    link.symlink_to("../../video0")
    return link
