CREATE TABLE spectrum (
    spectrum_id INTEGER PRIMARY KEY,
    sample_id INTEGER NOT NULL,
    calibration_id INTEGER NOT NULL,
    sensor_id INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    gain_adjustment_volts REAL NOT NULL,
    offset_adjustment_volts REAL NOT NULL,
    n_points INTEGER NOT NULL,
    intensities BLOB NOT NULL,
    FOREIGN KEY (sample_id) REFERENCES sample(sample_id),
    FOREIGN KEY (calibration_id) REFERENCES calibrations(calibration_id),
    FOREIGN KEY (sensor_id) REFERENCES sensors(sensor_id),
);
