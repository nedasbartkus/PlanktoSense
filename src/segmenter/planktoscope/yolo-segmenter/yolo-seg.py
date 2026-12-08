from ultralytics import YOLO

model = YOLO("yolo26n-obb.pt")

results = model.train(data="", epochs = 1, imgsz=64)
