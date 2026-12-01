CREATE TABLE measurement (
    measurement_id INTEGER PRIMARY KEY,
    sample_id INTEGER NOT NULL,
    calibration_id INTEGER NOT NULL,
    sensor_id INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    raw_value REAL NOT NULL,
    calibrated_value REAL NOT NULL,
    FOREIGN KEY (sample_id) REFERENCES sample(sample_id),
    FOREIGN KEY (calibration_id) REFERENCES calibrations(calibration_id),
    FOREIGN KEY (sensor_id) REFERENCES sensors(sensor_id)
);
