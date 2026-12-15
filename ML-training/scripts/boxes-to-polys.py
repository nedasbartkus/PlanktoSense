from pathlib import Path
import shutil, cv2
from ultralytics import SAM

SRC = Path("ML-training/data/plankto-french-split")
DST = Path("ML-training/data/plankto-french-split-seg")

sam = SAM("sam_l.pt")          # downloads on first run; sam_l.pt is more accurate

for split in ("train", "val"):
    (DST / "images" / split).mkdir(parents=True, exist_ok=True)
    (DST / "labels" / split).mkdir(parents=True, exist_ok=True)
    for img_path in sorted((SRC / "images" / split).glob("*.jpg")):
        shutil.copy(img_path, DST / "images" / split / img_path.name)
        lbl = SRC / "labels" / split / (img_path.stem + ".txt")
        out = DST / "labels" / split / (img_path.stem + ".txt")
        rows = [l.split() for l in lbl.read_text().splitlines() if l.strip()] if lbl.exists() else []
        if not rows:
            out.write_text("")
            continue
        h, w = cv2.imread(str(img_path)).shape[:2]
        boxes = []
        for _, cx, cy, bw, bh in rows:
            cx, cy, bw, bh = float(cx) * w, float(cy) * h, float(bw) * w, float(bh) * h
            boxes.append([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2])
        r = sam(str(img_path), bboxes=boxes, device="cpu", verbose=False)[0]
        lines = []
        for poly in r.masks.xyn:               # normalized polygon per box
            if len(poly) >= 3:
                lines.append("0 " + " ".join(f"{v:.5f}" for v in poly.flatten()))
        out.write_text("\n".join(lines))

(DST / "data.yaml").write_text(
    f"path: {DST.resolve()}\ntrain: images/train\nval: images/val\nnames:\n  0: plankton\n"
)
