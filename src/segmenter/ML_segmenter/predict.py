import os

import cv2
import numpy as np

from . import model

OUT_DIR = os.environ.get("ML_SEGMENTER_OUT", "runs/segment/predict")


def predict(input):
    """`input`: a path or a list of image paths. Saves an overlay and a YOLO-style .txt per image."""
    paths = [input] if isinstance(input, str) else list(input)
    os.makedirs(OUT_DIR, exist_ok=True)
    for p in paths:
        img = cv2.imread(p)
        overlay = img.copy()
        lines = []
        for x1, y1, x2, y2, score, mask in model.predict(img):
            overlay[mask] = (0.5 * overlay[mask] + 0.5 * np.array([0, 0, 255])).astype(np.uint8)
            cv2.rectangle(overlay, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2)
            lines.append(f"0 {score:.3f} {x1:.1f} {y1:.1f} {x2:.1f} {y2:.1f}")
        name = os.path.splitext(os.path.basename(p))[0]
        cv2.imwrite(os.path.join(OUT_DIR, f"{name}.jpg"), overlay)
        with open(os.path.join(OUT_DIR, f"{name}.txt"), "w") as f:
            f.write("\n".join(lines))
