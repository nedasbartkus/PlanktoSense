from . import model

### ROCm fix (not rock! ROCm is AMD software)
# _orig_nms = torchvision.ops.nms
# def _cpu_nms(boxes, scores, iou_threshold):
#     keep = _orig_nms(boxes.float().cpu(), scores.float().cpu(), iou_threshold)
#     return keep.to(boxes.device)

# torchvision.ops.nms = _cpu_nms
# torchvision.ops.boxes.nms = _cpu_nms

# make prediction
def predict(input):
    model.predict(
        source=input,
        imgsz=1280,
        conf=0.5,
        save=True,
        save_txt=True,
    )
