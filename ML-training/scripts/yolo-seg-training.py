from ultralytics import YOLO

model = YOLO("models/yolo11n-seg.pt")
model.train(
    data="data/PhySegD/data.yaml",
    imgsz=1024,
    epochs=20,
    batch=8,
    flipud=0.5,      # plankton have no "up"
    patience=30,
)
model.val(split="test")
