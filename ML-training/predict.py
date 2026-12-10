from ultralytics import YOLO

model = YOLO("segment-2/train/weights/best.pt")

model.predict(
    source="field-images",
    imgsz=1024,
    conf=0.05,
    save=True,
    save_txt=True,
    project="runs/predict",
    name="batch2",
    agnostic_nms=True,
)

#model.predict("field-images/00_39_42_990163.jpg", imgsz=1920, conf=0.1, save=True)
