from ultralytics import YOLO
import torch, torchvision

_orig_nms = torchvision.ops.nms
def _cpu_nms(boxes, scores, iou_threshold):
    keep = _orig_nms(boxes.float().cpu(), scores.float().cpu(), iou_threshold)
    return keep.to(boxes.device)

torchvision.ops.nms = _cpu_nms
torchvision.ops.boxes.nms = _cpu_nms

model = YOLO("models/yolo11n.pt")
model.train(
    data="ML-training/data/plankto-french-split/data.yaml",
    imgsz=1280,
    epochs=50,
    batch=4,
    #device=0,
    #flipud=0.5,      # plankton have no "up"
    single_cls=True,
    project='ML-training/runs',
    name='practice-v1',
)
model.val(split="val")
