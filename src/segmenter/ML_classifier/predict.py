"""Names and outlines plankton crops with the PlanktoScope multi-task U-Net.

    pip install onnxruntime opencv-python numpy
    python predict.py examples/*.png            # add --masks to save each mask next to its crop

As a module:

    from predict import PlanktonUNet
    net = PlanktonUNet('unet_multitask.onnx')          # or 'unet_multitask.rknn' on a Rock 5B (rknn-toolkit-lite2)
    r = net(crop_bgr)                                  # crop_bgr: one organism, uint8 BGR as cv2.imread gives it
    r['label'], r['confidence'], r['unsure'], r['top5'], r['mask']

Give it one organism with a small margin around it (the box adds 5 % per side). Any size works:
the crop is fitted into 224 x 224 without stretching and padded with the median of its border pixels.
"""
import json
import os
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SIZE = 224
MEAN = np.array([123.675, 116.28, 103.53], np.float32)  # ImageNet, on 0..255 RGB
STD = np.array([58.395, 57.12, 57.375], np.float32)


def letterbox(rgb):
    """Fit into SIZE x SIZE without stretching, pad with the median of the border pixels.
    Returns the square image and where the crop sits in it (x0, y0, w, h)."""
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]], 0)
    bg = np.median(border, 0).astype(np.uint8)
    h, w = rgb.shape[:2]
    r = SIZE / max(h, w)
    nh, nw = max(1, round(h * r)), max(1, round(w * r))
    im = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_LINEAR)
    out = np.empty((SIZE, SIZE, 3), np.uint8)
    out[:] = bg
    y0, x0 = (SIZE - nh) // 2, (SIZE - nw) // 2
    out[y0:y0 + nh, x0:x0 + nw] = im
    return out, (x0, y0, nw, nh)


class PlanktonUNet:
    def __init__(self, model=os.path.join(HERE, 'unet_multitask.onnx'), classes=os.path.join(HERE, 'classes.json'),
                 rejection=os.path.join(HERE, 'rejection.json')):
        self.classes = json.load(open(classes, encoding='utf-8'))['classes']
        self.threshold = float(json.load(open(rejection, encoding='utf-8'))['threshold'])
        if model.endswith('.rknn'):  # Rock 5B / RK3588 NPU; normalisation is built into the .rknn file
            from rknnlite.api import RKNNLite
            self.rk = RKNNLite()
            assert self.rk.load_rknn(model) == 0 and self.rk.init_runtime(core_mask=RKNNLite.NPU_CORE_0_1_2) == 0
            self.sess = None
        else:
            import onnxruntime as ort
            self.sess = ort.InferenceSession(model, providers=['CPUExecutionProvider'])
            self.inp = self.sess.get_inputs()[0].name

    def run(self, square_rgb):
        """Raw outputs for one 224 x 224 RGB uint8 image: mask logits (224, 224), class logits (279,)."""
        if self.sess is not None:
            meta = self.sess.get_inputs()[0]
            if 'uint8' in meta.type:  # normalisation is built into this export: raw RGB in
                nchw = len(meta.shape) == 4 and meta.shape[1] == 3
                x = np.ascontiguousarray(square_rgb.transpose(2, 0, 1) if nchw else square_rgb)[None]
            else:
                x = ((square_rgb.astype(np.float32) - MEAN) / STD).transpose(2, 0, 1)[None]
            mask, logits = self.sess.run(None, {self.inp: x})[:2]
        else:
            mask, logits = self.rk.inference(inputs=[np.ascontiguousarray(square_rgb[None])], data_format='nhwc')[:2]
        return np.asarray(mask).reshape(SIZE, SIZE), np.asarray(logits, np.float64).reshape(-1)

    def __call__(self, crop_bgr):
        rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
        square, (x0, y0, w, h) = letterbox(rgb)
        mask_logits, z = self.run(square)
        p = np.exp(z - z.max())
        p /= p.sum()
        top = np.argsort(-p)[:5]
        mask = mask_logits[y0:y0 + h, x0:x0 + w] > 0  # sigmoid > 0.5
        mask = cv2.resize(mask.astype(np.uint8), (crop_bgr.shape[1], crop_bgr.shape[0]),
                          interpolation=cv2.INTER_NEAREST).astype(bool)
        conf = float(p[top[0]])
        return dict(label=self.classes[top[0]] if conf >= self.threshold else 'unclassified',
                    best_guess=self.classes[top[0]], confidence=conf, unsure=conf < self.threshold,
                    top5=[(self.classes[i], float(p[i])) for i in top], mask=mask)


def main(paths):
    net = PlanktonUNet()
    for path in paths:
        im = cv2.imread(path, cv2.IMREAD_COLOR)
        if im is None:
            print(f'{path}: not an image')
            continue
        r = net(im)
        guesses = ', '.join(f'{c} {q:.2f}' for c, q in r['top5'][:3])
        print(f'{os.path.basename(path)}: {r["label"]} ({r["confidence"]:.2f}); top 3: {guesses}; '
              f'mask {r["mask"].mean() * 100:.0f} % of the crop')
        if '--masks' in sys.argv:
            cv2.imwrite(os.path.splitext(path)[0] + '_mask.png', r['mask'].astype(np.uint8) * 255)


if __name__ == '__main__':
    main([a for a in sys.argv[1:] if not a.startswith('--')])
