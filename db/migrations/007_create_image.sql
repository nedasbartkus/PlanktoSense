CREATE TABLE image (
    image_id INTEGER PRIMARY KEY,
    sample_id INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    path_on_disk TEXT NOT NULL,
    camera_gain REAL NOT NULL,
    camera_exposure_time_us REAL NOT NULL,
    file_type TEXT NOT NULL,
    FOREIGN KEY (sample_id) REFERENCES sample(sample_id),
);
