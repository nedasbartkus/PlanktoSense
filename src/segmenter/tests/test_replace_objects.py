"""Tests for writing segmented objects to the database (no cv2/numpy needed)."""

import importlib.util
import sqlite3
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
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
        "INSERT INTO settings_preset VALUES (1, 'p', 1, 1.0, 1, 1.0, 0.0)"
    )
    con.execute(
        "INSERT INTO sample VALUES (1, '2026-01-01T12:00:00Z', 'lab', 1.0, 'dev', NULL, 2.0,"
        " 1, 'p', 1, 1.0, 1, 1.0, 0.0)"
    )
    con.execute("INSERT INTO image VALUES (1, 1, '2026-01-01T12:00:01Z', 'img/a.jpg', 1.0, 1.0, 'jpg')")
    con.commit()
    con.close()
    return path


def _rows(path, table):
    con = sqlite3.connect(path)
    try:
        return con.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        con.close()


def test_inserts_objects(db):
    n = database.replace_objects(str(db), 1, [(1, 2, 3, 4, "objects/s/a_ml0.jpg")])
    assert n == 1
    rows = _rows(db, "object")
    assert rows[0][1:] == (1, 1, 2, 3, 4, "objects/s/a_ml0.jpg")


def test_rerun_replaces_objects_and_predictions(db):
    database.replace_objects(str(db), 1, [(1, 2, 3, 4, "a.jpg"), (5, 6, 7, 8, "b.jpg")])
    con = sqlite3.connect(db)
    con.execute("INSERT INTO prediction (object_id, predicted_plankton_species,"
                " prediction_confidence, model_name, model_version) VALUES (1, 'x', 0.9, 'm', '1')")
    con.commit()
    con.close()

    database.replace_objects(str(db), 1, [(9, 9, 9, 9, "c.jpg")])
    assert [r[-1] for r in _rows(db, "object")] == ["c.jpg"]
    assert _rows(db, "prediction") == []


def test_invalid_box_rejected(db):
    with pytest.raises(sqlite3.IntegrityError):
        database.replace_objects(str(db), 1, [(0, 0, 0, 5, "bad.jpg")])
