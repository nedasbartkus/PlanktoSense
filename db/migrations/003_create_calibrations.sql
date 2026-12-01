CREATE TABLE calibrations (
    calibration_id INTEGER PRIMARY KEY,
    sensor_id INTEGER NOT NULL,
    calibration_type TEXT NOT NULL,
    parameters TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    FOREIGN KEY (sensor_id) REFERENCES sensors(sensor_id)
);
