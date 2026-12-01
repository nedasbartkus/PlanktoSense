CREATE TABLE prediction (
    prediction_id INTEGER PRIMARY KEY,
    object_id INTEGER NOT NULL,
    predicted_plankton_species TEXT NOT NULL,
    prediction_confidence REAL NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    FOREIGN KEY (object_id) REFERENCES object(object_id),
);
