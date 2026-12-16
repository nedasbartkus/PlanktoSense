"""Tests for the segmenter's SQLite image access (no cv2/numpy needed)."""

import importlib.util
import sqlite3
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
# Load the module by path: importing the package would pull in cv2/skimage.
_spec = importlib.util.spec_from_file_location(
    "segmenter_database", HERE.parents[1] / "planktoscope" / "segmenter" / "database.py"
)
database = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(database)

MIGRATIONS = HERE.parents[2] / "db" / "migrations"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "plankto.db"
    con = sqlite3.connect(path)
    for migration in sorted(MIGRATIONS.glob("*.sql")):
        con.executescript(migration.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO sample (sample_id, timestamp, location, depth, device_id, notes, volume,"
        " preset_id, preset_name, is_default, pump_flow_rate_ml_min, camera_focus_distance,"
        " camera_zoom_level, bubbler_intensity)"
        " VALUES (1, '2026-01-01T12:00:00Z', 'lab', 1.5, 'dev', NULL, 2.0, 1, 'p', 1, 1.0, 1,"
        " 1.0, 0.0)"
    )
    absolute = str(tmp_path / "abs.jpg")
    rows = [
        (1, 1, "2026-01-01T12:00:02Z", "img/b.jpg"),
        (2, 1, "2026-01-01T12:00:01Z", absolute),
        (3, 1, "2026-01-01T12:00:03Z", "img/c.jpg"),
    ]
    for image_id, sample_id, ts, path in rows:
        con.execute(
            "INSERT INTO image VALUES (?, ?, ?, ?, 1.0, 100.0, 'jpg')",
            (image_id, sample_id, ts, path),
        )
    con.commit()
    con.close()
    return path, absolute


def test_list_images_ordering(db):
    path, _ = db
    images = database.list_images(str(path))
    assert [i["image_id"] for i in images] == [2, 1, 3]
    assert set(images[0]) == {"image_id", "sample_id", "timestamp", "path_on_disk", "file_type"}


def test_get_images_resolves_paths(db, tmp_path):
    path, absolute = db
    images = database.get_images(str(path), [3, 1, 2], str(tmp_path))
    assert [i["image_id"] for i in images] == [2, 1, 3]
    assert images[0]["path"] == absolute
    assert images[1]["path"] == str(tmp_path / "img" / "b.jpg")
    assert images[0]["location"] == "lab"


def test_get_images_missing_id(db, tmp_path):
    path, _ = db
    with pytest.raises(LookupError):
        database.get_images(str(path), [1, 99], str(tmp_path))


def test_get_images_empty(db, tmp_path):
    path, _ = db
    assert database.get_images(str(path), [], str(tmp_path)) == []
