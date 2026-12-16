import os

import cv2
import numpy as np
from rknnlite.api import RKNNLite

MODEL_PATH = os.environ.get(
    "ML_SEGMENTER_MODEL", os.path.join(os.path.dirname(__file__), "PlanktoSeg-v1.onnx") # .onnx on PC, .rknn on Rock
)


class _Model:
    """Minimal YOLO-seg runner on the RK3588 NPU (no ultralytics, no torch)."""

    def __init__(self, path, imgsz=1280):
        self.imgsz = imgsz
        self.rk = RKNNLite()
        if self.rk.load_rknn(path) != 0:
            raise RuntimeError(f"Could not load {path}")
        if self.rk.init_runtime(core_mask=RKNNLite.NPU_CORE_0_1_2) != 0:
            raise RuntimeError("Could not start the RKNN runtime (is the NPU device mounted?)")

    def predict(self, bgr, conf=0.5, iou=0.45):
        """-> list of (x1, y1, x2, y2, score, full-res bool mask) in original pixels."""
        s = self.imgsz
        h, w = bgr.shape[:2]
        r = min(s / h, s / w)
        nh, nw = round(h * r), round(w * r)
        top, left = (s - nh) // 2, (s - nw) // 2
        canvas = np.full((s, s, 3), 114, np.uint8)
        canvas[top:top + nh, left:left + nw] = cv2.resize(bgr, (nw, nh))
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)

        det, proto = self.rk.inference(inputs=[rgb[None]], data_format="nhwc")[:2]
        pred = det[0].T                                  # (N, 4 + 1 + 32)
        keep = pred[:, 4] > conf
        pred = pred[keep]
        if not len(pred):
            return []
        scores = pred[:, 4]
        boxes = np.stack([pred[:, 0] - pred[:, 2] / 2, pred[:, 1] - pred[:, 3] / 2,
                          pred[:, 2], pred[:, 3]], 1)
        idx = np.array(cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), conf, iou)).reshape(-1)
        pred, scores, boxes = pred[idx], scores[idx], boxes[idx]

        ph, pw = proto.shape[2:]
        masks = 1 / (1 + np.exp(-(pred[:, 5:37] @ proto[0].reshape(32, -1))))
        masks = masks.reshape(-1, ph, pw)

        out = []
        for m, (x, y, bw, bh), sc in zip(masks, boxes, scores):
            m = cv2.resize(m, (s, s)) > 0.5
            clip = np.zeros((s, s), bool)
            clip[max(int(y), 0):int(y + bh), max(int(x), 0):int(x + bw)] = True
            m = (m & clip)[top:top + nh, left:left + nw].astype(np.uint8)
            m = cv2.resize(m, (w, h)).astype(bool)
            out.append((max((x - left) / r, 0), max((y - top) / r, 0),
                        min((x + bw - left) / r, w), min((y + bh - top) / r, h), float(sc), m))
        return out


model = _Model(MODEL_PATH)
