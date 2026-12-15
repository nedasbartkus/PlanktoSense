from ultralytics import YOLO
import torch, torchvision


# ROCm fix
_orig_nms = torchvision.ops.nms
def _cpu_nms(boxes, scores, iou_threshold):
    keep = _orig_nms(boxes.float().cpu(), scores.float().cpu(), iou_threshold)
    return keep.to(boxes.device)

torchvision.ops.nms = _cpu_nms
torchvision.ops.boxes.nms = _cpu_nms

# load model
model = YOLO("runs/segment/runs/practice-v2-2/weights/best.pt")

# make prediction
model.predict(
    source="ML-training/data/plankto-french-split/images/train",
    imgsz=1280,
    conf=0.5,
    save=True,
    save_txt=True,
    project="runs/predict",
    name="batch-1",
    agnostic_nms=True,
)

#model.predict("field-images/00_39_42_990163.jpg", imgsz=1920, conf=0.1, save=True)
