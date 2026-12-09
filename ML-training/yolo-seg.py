from ultralytics import YOLO

model = YOLO("yolo11n-seg.pt")
model.train(
    data="data/PhySegD/data.yaml",
    imgsz=612,
    epochs=2,
    batch=8,
    flipud=0.5,      # plankton have no "up"
    patience=30,
)
model.val(split="test")
