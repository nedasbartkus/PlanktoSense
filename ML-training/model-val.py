from ultralytics import YOLO

model = YOLO("segment-2/train/weights/best.pt")

model.val(data="data/PhySegD/data.yaml", split="test", imgsz=1024, single_cls=True)
