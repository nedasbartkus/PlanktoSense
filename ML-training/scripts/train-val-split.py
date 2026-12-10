import random, shutil
from pathlib import Path

SRC = Path("data/plankto-french-small-dataset")     # contains images/train and labels/train
DST = Path("data/plankto-french-split")
VAL_FRAC = 0.2

imgs = sorted((SRC / "images" / "train").glob("*.jpg"))
random.Random(0).shuffle(imgs)
n_val = max(1, int(len(imgs) * VAL_FRAC))

for i, p in enumerate(imgs):
    split = "val" if i < n_val else "train"
    (DST / "images" / split).mkdir(parents=True, exist_ok=True)
    (DST / "labels" / split).mkdir(parents=True, exist_ok=True)
    shutil.copy(p, DST / "images" / split / p.name)
    lbl = SRC / "labels" / "train" / (p.stem + ".txt")
    out = DST / "labels" / split / (p.stem + ".txt")
    if lbl.exists():
        shutil.copy(lbl, out)
    else:
        out.write_text("")               # no label file = negative frame

(DST / "data.yaml").write_text(
    f"path: {DST.resolve()}\ntrain: images/train\nval: images/val\nnames:\n  0: plankton\n"
)
print(f"{len(imgs) - n_val} train, {n_val} val")
