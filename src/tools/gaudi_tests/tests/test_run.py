import json
from datetime import UTC, datetime

import numpy as np

from gaudi_tests.run import Run, Status, md_table, to_jsonable, utc_stamp

T0 = datetime(2026, 12, 15, 14, 24, 0, tzinfo=UTC)


def test_utc_stamp_is_filesystem_friendly():
    assert utc_stamp(T0) == "2026-12-15T14-24-00Z"


def test_run_folder_unique(tmp_path):
    a = Run(tmp_path, now=T0)
    b = Run(tmp_path, now=T0)
    assert a.dir != b.dir
    assert a.dir.name == "2026-12-15T14-24-00Z"
    assert b.dir.name == "2026-12-15T14-24-00Z-2"


def test_status_worst():
    assert Status.worst([Status.PASS, Status.WARN, Status.INFO]) is Status.WARN
    assert Status.worst([Status.PASS, Status.FAIL, Status.WARN]) is Status.FAIL
    assert Status.worst([]) is Status.INFO


def test_to_jsonable_numpy_and_nan():
    out = to_jsonable({"a": np.float32(1.5), "b": np.arange(3), "c": float("nan"), 1: (1, 2)})
    assert out == {"a": 1.5, "b": [0, 1, 2], "c": None, "1": [1, 2]}
    json.dumps(out)


def test_section_and_recommend_write_summary_and_report(tmp_path):
    run = Run(tmp_path, now=T0)
    run.section(
        "locate",
        "Locate spectrum",
        Status.PASS,
        ["band rows 100:120"],
        {"rows": (100, 120), "peak": np.float64(201.0)},
    )
    run.recommend("GAUDI_ROWS", "100:120", "locate", "threshold 0.5")
    run.section("dark", "Dark level", Status.WARN, "many zeros")

    summary = json.loads(run.path("summary.json").read_text())
    assert summary["commands"]["locate"] == {"status": "PASS", "rows": [100, 120], "peak": 201.0}
    assert summary["recommended"]["GAUDI_ROWS"]["value"] == "100:120"
    assert summary["status"] == "WARN"

    report = run.path("report.md").read_text()
    assert "## Locate spectrum: PASS" in report
    assert "## Dark level: WARN" in report
    assert "`100:120`" in report
    # Recommended table comes before the sections.
    assert report.index("Recommended GaudiLabsFrameSource") < report.index("## Locate")


def test_section_replaced_not_duplicated(tmp_path):
    run = Run(tmp_path, now=T0)
    run.section("dark", "Dark", Status.FAIL, "x")
    run.section("dark", "Dark", Status.PASS, "y")
    assert len(run.summary["sections"]) == 1
    assert run.status() is Status.PASS


def test_lookup_prefers_this_run_then_newest_earlier(tmp_path):
    old = Run(tmp_path, now=datetime(2026, 12, 14, tzinfo=UTC))
    old.recommend("GAUDI_ROWS", "1:5", "locate")
    old.recommend("exposure", 100, "linearity")
    old.write_json("camera_settings.json", {"x": 1})
    newer = Run(tmp_path, now=datetime(2026, 12, 15, tzinfo=UTC))
    newer.recommend("GAUDI_ROWS", "10:20", "locate")

    run = Run(tmp_path, now=datetime(2026, 12, 16, tzinfo=UTC))
    assert run.lookup("GAUDI_ROWS") == ("10:20", f"{newer.dir.name} (locate)")
    assert run.lookup("exposure") == (100, f"{old.dir.name} (linearity)")
    assert run.lookup("missing") is None
    assert run.lookup_file("camera_settings.json") == old.path("camera_settings.json")

    run.recommend("GAUDI_ROWS", "30:40", "locate")
    assert run.lookup("GAUDI_ROWS") == ("30:40", "this run (locate)")


def test_lookup_from_explicit_run_only(tmp_path):
    a = Run(tmp_path, now=datetime(2026, 12, 14, tzinfo=UTC))
    a.recommend("GAUDI_ROWS", "1:5", "locate")
    b = Run(tmp_path, now=datetime(2026, 12, 15, tzinfo=UTC))
    b.recommend("GAUDI_ROWS", "10:20", "locate")
    run = Run(tmp_path, previous=a.dir, now=datetime(2026, 12, 16, tzinfo=UTC))
    assert run.lookup("GAUDI_ROWS")[0] == "1:5"


def test_write_csv_and_npz(tmp_path):
    run = Run(tmp_path, now=T0)
    p = run.write_csv("x.csv", ["pixel", "value"], [(0, 1.23456789), (1, 2)])
    assert p.read_text().splitlines() == ["pixel,value", "0,1.23457", "1,2"]
    n = run.save_npz("f.npz", frames=np.zeros((2, 3, 4, 3), np.uint8))
    assert np.load(n)["frames"].shape == (2, 3, 4, 3)


def test_md_table():
    lines = md_table(["a", "b"], [(1, 0.123456), ("x", [1, 2])])
    assert lines == ["| a | b |", "|---|---|", "| 1 | 0.1235 |", "| x | [1, 2] |"]
