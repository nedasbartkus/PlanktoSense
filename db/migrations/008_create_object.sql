CREATE TABLE object (
    object_id INTEGER PRIMARY KEY,
    image_id INTEGER NOT NULL,
    bbox_x INTEGER NOT NULL,
    bbox_y INTEGER NOT NULL,
    bbox_w INTEGER NOT NULL,
    bbox_h INTEGER NOT NULL,
    path_on_disk TEXT NOT NULL,
    FOREIGN KEY (image_id) REFERENCES image(image_id),
    CHECK (bbox_x >= 0 AND bbox_y >= 0 AND bbox_w > 0 AND bbox_h > 0)
);
