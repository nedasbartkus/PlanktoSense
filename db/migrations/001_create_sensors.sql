CREATE TABLE sensors (
    sensor_id INTEGER PRIMARY KEY,
    sensor_type TEXT NOT NULL,
    hardware_version TEXT NOT NULL,
    unit_raw TEXT NOT NULL,
    unit_calibrated TEXT NOT NULL
);
