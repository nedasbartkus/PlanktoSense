"""Access to the PlanktoSense SQLite database for the segmenter.

Reads are read-only; the only write is `replace_objects` (segmented objects of an image).

Kept free of cv2/numpy so it can be tested without the image-processing stack.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path


def resolve_db_path(data_path):
    return os.environ.get("PLANKTOSENSE_DB") or os.path.join(data_path, "plankto.db")


def resolve_image_path(path_on_disk, data_path):
    """`path_on_disk` may be absolute or relative to the data directory."""
    if os.path.isabs(path_on_disk):
        return path_on_disk
    return os.path.normpath(os.path.join(data_path, path_on_disk))


def _connect(db_path):
    con = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def list_images(db_path):
    with closing(_connect(db_path)) as con:
        rows = con.execute(
            "SELECT image_id, sample_id, timestamp, path_on_disk, file_type FROM image "
            "ORDER BY sample_id, timestamp, image_id"
        ).fetchall()
    return [dict(row) for row in rows]


def get_images(db_path, image_ids, data_path):
    """Images (plus their sample's fields) for the given ids, ordered by sample then time."""
    ids = sorted({int(i) for i in image_ids})
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    query = f"""
        SELECT i.image_id, i.sample_id, i.timestamp, i.path_on_disk, i.camera_gain,
               i.camera_exposure_time_us, i.file_type,
               s.timestamp AS sample_timestamp, s.location, s.depth, s.device_id, s.volume
        FROM image i JOIN sample s ON s.sample_id = i.sample_id
        WHERE i.image_id IN ({marks})
        ORDER BY i.sample_id, i.timestamp, i.image_id"""
    with closing(_connect(db_path)) as con:
        rows = [dict(row) for row in con.execute(query, ids)]
    missing = set(ids) - {row["image_id"] for row in rows}
    if missing:
        raise LookupError(f"Image ids not found in the database: {sorted(missing)}")
    for row in rows:
        row["path"] = resolve_image_path(row["path_on_disk"], data_path)
    return rows


def replace_objects(db_path, image_id, objects):
    """Replace the `object` rows of one image.

    objects: list of (bbox_x, bbox_y, bbox_w, bbox_h, path_on_disk). Re-running a segmentation
    replaces the previous rows (and their predictions) instead of duplicating them.
    """
    with closing(sqlite3.connect(db_path, timeout=10)) as con, con:  # `con` = transaction
        con.execute("PRAGMA foreign_keys = ON")
        old = [
            r[0] for r in con.execute("SELECT object_id FROM object WHERE image_id = ?", (image_id,))
        ]
        if old:
            marks = ",".join("?" * len(old))
            con.execute(f"DELETE FROM prediction WHERE object_id IN ({marks})", old)
            con.execute("DELETE FROM object WHERE image_id = ?", (image_id,))
        con.executemany(
            "INSERT INTO object (image_id, bbox_x, bbox_y, bbox_w, bbox_h, path_on_disk)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(image_id, *o) for o in objects],
        )
    return len(objects)
