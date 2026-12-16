"""Seed plankto.db with test images so the segmentation page has something to select.

Run from anywhere:  python src/db/seed.py [image-or-directory]
Defaults to every image in ML-training/test_images. Applies pending migrations, copies the
images under <data>/img/sample_<id>/ and inserts a preset, a sample and one image row per
file (path_on_disk is relative to the data directory).
Idempotent: running it twice does not add the same image again.
"""

import datetime
import os
import shutil
import sqlite3
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
REPO = SRC.parent
DATA = Path(os.environ.get("PLANKTO_DATA", SRC / "data"))
DB_PATH = DATA / "plankto.db"
DEFAULT_SOURCE = REPO / "ML-training" / "test_images"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}


def migrate(con):
    current = con.execute("PRAGMA user_version").fetchone()[0]
    for path in sorted((SRC / "db" / "migrations").glob("*.sql")):
        number = int(path.name.split("_")[0])
        if number <= current:
            continue
        print(f"applying {path.name}")
        con.executescript(path.read_text(encoding="utf-8"))
        con.execute(f"PRAGMA user_version = {number}")
        con.commit()


def seed(source):
    if source.is_dir():
        images = sorted(p for p in source.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    elif source.is_file():
        images = [source]
    else:
        sys.exit(f"not found: {source}")
    if not images:
        sys.exit(f"no images in {source}")

    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys = ON")
    migrate(con)

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    preset = con.execute("SELECT preset_id, preset_name FROM settings_preset WHERE is_default=1").fetchone()
    if preset is None:
        cur = con.execute(
            "INSERT INTO settings_preset (preset_name, is_default, pump_flow_rate_ml_min,"
            " camera_focus_distance, camera_zoom_level, bubbler_intensity)"
            " VALUES ('default', 1, 1.0, 0, 1.0, 0.0)"
        )
        preset = (cur.lastrowid, "default")

    sample = con.execute("SELECT sample_id FROM sample WHERE notes = 'seed'").fetchone()
    if sample is None:
        cur = con.execute(
            "INSERT INTO sample (timestamp, location, depth, device_id, notes, volume, preset_id,"
            " preset_name, is_default, pump_flow_rate_ml_min, camera_focus_distance,"
            " camera_zoom_level, bubbler_intensity)"
            " VALUES (?, 'test', 0.0, 'seed', 'seed', 1.0, ?, ?, 1, 1.0, 0, 1.0, 0.0)",
            (now, preset[0], preset[1]),
        )
        sample_id = cur.lastrowid
    else:
        sample_id = sample[0]

    added = 0
    for image_path in images:
        relative = f"img/sample_{sample_id}/{image_path.name}"
        target = DATA / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(image_path, target)

        if con.execute("SELECT 1 FROM image WHERE path_on_disk = ?", (relative,)).fetchone():
            continue
        con.execute(
            "INSERT INTO image (sample_id, timestamp, path_on_disk, camera_gain,"
            " camera_exposure_time_us, file_type) VALUES (?, ?, ?, 1.0, 10000.0, ?)",
            (sample_id, now, relative, image_path.suffix.lstrip(".").lower()),
        )
        added += 1
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM image").fetchone()[0]
    con.close()
    print(f"added {added} images to sample_id={sample_id} ({total} images in the database)")


if __name__ == "__main__":
    seed(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_SOURCE)
