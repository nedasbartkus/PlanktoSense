import os

import cv2
import numpy as np

from . import model

OUT_DIR = os.environ.get("ML_SEGMENTER_OUT", "runs/segment/predict")
MARGIN = 10  # pixels of context around each crop, same as the classic pipeline


def predict(input, objects_dir=None):
    """`input`: a path or a list of image paths.

    Saves an overlay and a .txt per image in OUT_DIR. If `objects_dir` is given, it also saves one
    cropped JPEG per detection there and returns {image_path: [{"bbox": (x, y, w, h),
    "score": float, "path": crop_path}, ...]}.
    """
    paths = [input] if isinstance(input, str) else list(input)
    os.makedirs(OUT_DIR, exist_ok=True)
    if objects_dir:
        os.makedirs(objects_dir, exist_ok=True)

    results = {}
    for p in paths:
        img = cv2.imread(p)
        if img is None:
            raise FileNotFoundError(f"Could not read image {p}")
        h, w = img.shape[:2]
        name = os.path.splitext(os.path.basename(p))[0]
        overlay = img.copy()
        lines, objects = [], []

        for i, (x1, y1, x2, y2, score, mask) in enumerate(model.predict(img)):
            overlay[mask] = (0.5 * overlay[mask] + 0.5 * np.array([0, 0, 255])).astype(np.uint8)
            cv2.rectangle(overlay, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2)
            lines.append(f"0 {score:.3f} {x1:.1f} {y1:.1f} {x2:.1f} {y2:.1f}")

            bx, by = int(x1), int(y1)
            bw, bh = int(x2) - bx, int(y2) - by
            if not objects_dir or bw < 1 or bh < 1:
                continue
            crop = img[
                max(by - MARGIN, 0) : min(by + bh + MARGIN, h),
                max(bx - MARGIN, 0) : min(bx + bw + MARGIN, w),
            ]
            crop_path = os.path.join(objects_dir, f"{name}_ml{i}.jpg")
            cv2.imwrite(crop_path, crop)
            objects.append({"bbox": (bx, by, bw, bh), "score": float(score), "path": crop_path})

        cv2.imwrite(os.path.join(OUT_DIR, f"{name}.jpg"), overlay)
        with open(os.path.join(OUT_DIR, f"{name}.txt"), "w") as f:
            f.write("\n".join(lines))
        results[p] = objects
    return results
