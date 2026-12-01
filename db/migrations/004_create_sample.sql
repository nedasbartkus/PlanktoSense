CREATE TABLE sample (
    sample_id INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    location TEXT NOT NULL,
    depth REAL NOT NULL,
    device_id TEXT NOT NULL,
    notes TEXT,
    volume REAL NOT NULL,
    preset_id INTEGER NOT NULL,
    preset_name TEXT NOT NULL,
    is_default INTEGER NOT NULL,
    pump_flow_rate_ml_min REAL NOT NULL,
    camera_focus_distance INTEGER NOT NULL,
    camera_zoom_level REAL NOT NULL,
    bubbler_intensity REAL NOT NULL,
    FOREIGN KEY (preset_id) REFERENCES settings_preset(preset_id)
);
