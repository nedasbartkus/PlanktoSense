from ultralytics import YOLO

model = YOLO('/home/drop/Documents/projects/PlanktoSense/runs/segment/runs/practice-v2-2/weights/best.pt')

model.export(format='rknn')
