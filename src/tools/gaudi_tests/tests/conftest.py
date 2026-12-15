"""Shared fakes: a ``v4l2-ctl`` runner backed by captured output, a fake OpenCV capture."""

from pathlib import Path

import numpy as np
import pytest

from gaudi_tests.camera import parse_controls

FIXTURES = Path(__file__).parent / "fixtures"
RNG = np.random.default_rng(0)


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

    def __init__(self, frames_fn=None, accept=("YUYV", 1280, 800), fps=10.0, v4l2=None) -> None:
        """``accept=None``: take any requested mode (and tell ``v4l2``, a FakeV4L2)."""
        import cv2

        self.cv2 = cv2
        self.props: dict[int, float] = {}
        self.fixed = accept
        self.v4l2 = v4l2
        self.max_fps = fps
        self.frames_fn = frames_fn
        self.released = False
        self.reads = 0
        self.grabs = 0

    def isOpened(self) -> bool:  # noqa: N802 (OpenCV API)
        return True

    @property
    def accept(self) -> tuple[str, int, int]:
        if self.fixed is not None:
            return self.fixed
        cv2, p = self.cv2, self.props
        fourcc = int(p.get(cv2.CAP_PROP_FOURCC, 0)).to_bytes(4, "little").decode()
        return (
            fourcc,
            int(p.get(cv2.CAP_PROP_FRAME_WIDTH, 0)),
            int(p.get(cv2.CAP_PROP_FRAME_HEIGHT, 0)),
        )

    def set(self, prop: int, value: float) -> bool:
        self.props[prop] = value
        if self.v4l2 is not None:
            self.v4l2.fmt = self.accept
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
            f[..., 0] = 60 + RNG.integers(0, 3, (h, w), dtype=np.uint8)  # noisy luma
            return f
        return 100 + RNG.integers(0, 3, (h, w, 3), dtype=np.uint8)

    def read(self):
        self.reads += 1
        return True, self._frame()

    def grab(self) -> bool:
        self.grabs += 1
        return True

    def release(self) -> None:
        self.released = True


@pytest.fixture(autouse=True)
def _no_countdown_sleep(monkeypatch):
    """The capture countdown would sleep 5 s per prompt; tests skip the waiting."""
    from gaudi_tests import prompts

    monkeypatch.setattr(prompts, "sleep_fn", lambda _s: None)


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


class FakeRig:
    """Fake camera behind ``Camera(path)``: one FakeV4L2 + captures that accept any mode."""

    def __init__(self, link: Path, frames_fn=None) -> None:
        from gaudi_tests.camera import V4L2Ctl

        self.link = link
        self.v4l2 = FakeV4L2("video0")
        self.ctl = V4L2Ctl("/dev/video0", runner=self.v4l2)
        self.frames_fn = frames_fn
        self.captures: list[FakeCapture] = []

    def camera(self, path):
        from gaudi_tests.camera import Camera

        def factory(_node):
            cap = FakeCapture(self.frames_fn, accept=None, v4l2=self.v4l2, fps=60.0)
            self.captures.append(cap)
            return cap

        return Camera(path, ctl=self.ctl, capture_factory=factory)

    def device(self):
        from gaudi_tests.camera import parse_formats, parse_info
        from gaudi_tests.devices import VideoDevice

        return VideoDevice(
            node=Path("/dev/video0"),
            identity=parse_info(self.v4l2.info),
            by_id=[self.link],
            removable="removable",
            usb_id="1e45:8022",
            formats=parse_formats(fixture_text("video0_formats.txt")),
            controls=dict(self.v4l2.controls),
            score=6,
        )


@pytest.fixture
def rig(camera_node, monkeypatch, tmp_path):
    """Patch every module that opens cameras to use the fake rig; auto-confirm prompts."""
    import gaudi_tests.session as session
    from gaudi_tests import prompts

    r = FakeRig(camera_node)
    dev = r.device()
    monkeypatch.setattr(session, "scan", lambda: [dev])
    monkeypatch.setattr(session.choose_device, "__defaults__", (lambda: [dev],))
    monkeypatch.setattr(session, "Camera", r.camera)
    monkeypatch.setattr(prompts, "input_fn", lambda _prompt: "y")
    for mod in ("controls", "fmt"):
        module = __import__(f"gaudi_tests.commands.{mod}", fromlist=["Camera"])
        monkeypatch.setattr(module, "Camera", r.camera)
    return r


class Scene:
    """Synthetic spectrometer image that reacts to the fake camera's controls.

    A white-LED-like spectrum: B peak at 25 %, G at 50 %, R at 75 % of the width (mirrored if
    ``blue_left`` is False), in rows ``rows``. Signal scales with exposure (linear, optional
    gamma); the dark offset follows ``brightness`` (1 + brightness / 4 DN, clipped at 0) plus
    Gaussian noise. ``covered=True`` = fiber covered (dark frame).
    """

    def __init__(
        self,
        rig,
        h=120,
        w=320,
        rows=(50, 60),
        blue_left=True,
        level=120.0,
        noise=1.0,
        gamma=1.0,
        seed=0,
        gamma_from_control=False,
        yuyv=False,
        chroma_gain=1.0,
    ):
        self.rig, self.h, self.w, self.rows = rig, h, w, rows
        self.level, self.noise, self.gamma = level, noise, gamma
        self.covered = False
        self.gamma_from_control = gamma_from_control  # gamma = control value / 100
        self.yuyv = yuyv  # deliver raw YUYV (for Y channel tests)
        self.chroma_gain = chroma_gain  # colour saturation boost in the YUYV encoding
        self.rng = np.random.default_rng(seed)
        x = np.arange(w) / w
        centres = (0.25, 0.5, 0.75) if blue_left else (0.75, 0.5, 0.25)
        self.cols = np.stack([np.exp(-0.5 * ((x - c) / 0.08) ** 2) for c in centres], axis=-1)
        self.row_w = np.zeros(h)
        self.row_w[rows[0] : rows[1]] = 1.0

    def clean(self, exposure=None) -> np.ndarray:
        """Expected (noise-free, unclipped) BGR float image."""
        v = self.rig.v4l2.values
        exposure = v["exposure_time_absolute"] if exposure is None else exposure
        offset = 1.0 + v.get("brightness", 0) / 4.0
        img = np.full((self.h, self.w, 3), offset)
        if not self.covered:
            sig = self.level * exposure / 100.0 * self.row_w[:, None, None] * self.cols[None]
            gamma = v.get("gamma", 100) / 100.0 if self.gamma_from_control else self.gamma
            img = img + 255.0 * (sig / 255.0) ** (1 / gamma)
        return img

    def __call__(self, _i) -> np.ndarray:
        img = self.clean() + self.rng.normal(0, self.noise, (self.h, self.w, 3))
        bgr = np.clip(np.rint(img), 0, 255).astype(np.uint8)
        return to_yuyv(bgr, self.chroma_gain) if self.yuyv else bgr


def to_yuyv(bgr: np.ndarray, chroma_gain: float = 1.0) -> np.ndarray:
    """BGR -> packed YUYV (H, W, 2), limited range like the camera (Y 16-235, chroma 16-240;
    OpenCV decodes it that way): Y per pixel, U/V shared by pixel pairs. ``chroma_gain`` > 1
    mimics the camera's colour saturation boost (weaker channels then clip at 0 on decode)."""
    import cv2

    ycc = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb).astype(np.float64)  # BT.601, full range
    y = 16 + ycc[..., 0] * 219 / 255
    c = 128 + (ycc[..., [2, 1]] - 128) * 224 / 255 * chroma_gain  # (Cb, Cr) = (U, V)
    out = np.empty(bgr.shape[:2] + (2,), np.uint8)
    out[..., 0] = np.clip(np.rint(y), 16, 235)
    u = (c[:, 0::2, 0] + c[:, 1::2, 0]) / 2
    v = (c[:, 0::2, 1] + c[:, 1::2, 1]) / 2
    out[:, 0::2, 1] = np.clip(np.rint(u), 16, 240)
    out[:, 1::2, 1] = np.clip(np.rint(v), 16, 240)
    return out


def save_settings(run, rig, fourcc="MJPG", w=320, h=120, fps=30.0, **overrides):
    from gaudi_tests.camera import CameraSettings

    controls = {n: v for n, v in rig.v4l2.values.items() if rig.v4l2.controls[n].settable}
    controls |= {
        "auto_exposure": 1,
        "white_balance_automatic": 0,
        "gamma": 100,
        "exposure_time_absolute": 100,
        **overrides,
    }
    CameraSettings(str(rig.link), "/dev/video0", "HD Camera", fourcc, w, h, fps, controls).save(
        run.path("camera_settings.json")
    )


def parse(*argv):
    from gaudi_tests.cli import build_parser

    return build_parser().parse_args(list(argv))


@pytest.fixture
def scene(rig):
    s = Scene(rig)
    rig.frames_fn = s
    return s
