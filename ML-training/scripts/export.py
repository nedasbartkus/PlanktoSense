from ultralytics import YOLO

model = YOLO('runs/segment/runs/practice-v2-2/weights/best.pt')

model.export(format='onnx')
