CREATE TABLE settings_preset (
    preset_name TEXT PRIMARY KEY,
    is_default INTEGER NOT NULL, -- 0 is FALSE, 1 is TRUE
    pump_flow_rate_ml_min REAL NOT NULL,
    camera_focus_distance INTEGER NOT NULL,
    camera_zoom_level REAL NOT NULL,
    bubbler_intensity REAL NOT NULL
);
