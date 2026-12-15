---
license: other
library_name: onnx
pipeline_tag: image-classification
tags:
  - plankton
  - planktoscope
  - image-segmentation
  - onnx
  - rknn
---

# PlanktoScope multi-task U-Net (v1)

This model takes a crop of a single organism, names it (one of 279 plankton classes, including
"artefact", "bubble", "bad focus" and "detritus") and outlines it with a pixel mask. We use the mask
for the biovolume.

It's the classifier on our PlanktoScope box (Rock 5B, RK3588 NPU). A detector finds the organisms in
each frame, and this model gets one crop per organism.

## Files

| File | What it is |
|---|---|
| `unet_multitask.onnx` | The model, float32, 21 MB. Runs anywhere (onnxruntime, OpenCV DNN, TensorRT...). |
| `unet_multitask.rknn` | The same model converted for the RK3588 NPU (INT8). This one runs on the box. |
| `unet_multitask.pt` | PyTorch weights (`state_dict`), for finetuning or your own export. |
| `classes.json` | The 279 class names in output order (`classes`) and how many training images each had (`counts`). |
| `rejection.json` | The "not sure" threshold and how I picked it. |
| `predict.py` | Small example: crop in, class, confidence and mask out. |
| `examples/` | Four labelled crops from the validation set and four crops from our box camera. |

## Quick start

```
pip install onnxruntime opencv-python numpy
python predict.py examples/*.png
```

```python
from predict import PlanktonUNet

net = PlanktonUNet()                      # loads unet_multitask.onnx, classes.json, rejection.json
r = net(crop_bgr)                         # uint8 BGR crop, as cv2.imread gives it
r['label']        # class name, or 'unclassified' when the model is not sure
r['best_guess']   # top class even when not sure
r['confidence']   # softmax probability of the top class
r['top5']         # [(class, probability), ...]
r['mask']         # bool array, same size as the crop: True on the organism
```

On a Rock 5B with `rknn-toolkit-lite2` installed, `PlanktonUNet('unet_multitask.rknn')` runs it on the NPU.

## Input and output

Input `image`: float32, shape 1 x 3 x 224 x 224, RGB. To get there:

1. Crop one organism with a margin of 5 % of its size on each side. The box cuts the crop along the
   organism's long axis, but a plain axis-aligned crop from a detector box works too.
2. Fit the crop into 224 x 224 without stretching it: scale the longer side to 224 and fill the rest
   with the median colour of the crop's border pixels (`letterbox` in `predict.py`).
3. Normalise each channel of the 0 to 255 RGB values as `(x - mean) / std`, with
   mean = (123.675, 116.28, 103.53) and std = (58.395, 57.12, 57.375) (ImageNet).
   The `.rknn` file has this built in, so feed it the uint8 RGB image directly (NHWC).

Outputs:

- `mask_logits`, 1 x 1 x 224 x 224. The organism is wherever the logit is above 0 (sigmoid above 0.5).
  To get the mask on the original crop, cut out the letterboxed part and resize it back; `predict.py` does this.
- `class_logits`, 1 x 279. Softmax gives the class probabilities, in the order of `classes.json`.

When the top probability is below 0.7532, the box reports the organism as `unclassified`. On the
validation split that keeps 90 % of the crops, raises their accuracy from 94.8 % to 98.1 %, and puts
68 % of the mistakes in the rejected 10 %.

## How good it is

On the validation split (10 % of each class, at most 300 crops per class):

| | |
|---|---|
| Top-1 accuracy | 94.8 % |
| Top-5 accuracy | 99.6 % |
| Macro F1 (all 279 classes weighted equally) | 0.935, and 0.974 on the crops it is sure about |
| Mask IoU | 0.875 |

On 300 test crops, the NPU version (INT8) picks the same top class as the float model 99 % of the
time, and the two masks overlap with IoU 0.976.

These numbers are for crops from the instruments in the training data. On our own box camera, most
crops still come out `unclassified` (try `examples/box_camera_*.png`): our images are softer and have
about half the contrast of the training images, so the model isn't confident. The masks are still
fine. The box has a sort page for naming real crops, and once we have a few hundred sorted,
`finetune_classifier.py` (in the box code) retrains the class head on our own images.

## Training

- EfficientNet-Lite0 encoder (`timm` `tf_efficientnet_lite0`, starting from ImageNet), a U-Net decoder
  for the mask and a classification head on the deepest features. 224 x 224 input, 20 epochs,
  batch 256, AdamW (lr 0.001, weight decay 0.0001). The loss is cross-entropy with label smoothing 0.1
  for the class, plus 0.5 times (BCE + Dice) for the mask.
- Data: a subset of a compilation of public plankton image sets (FlowCamNet, WHOI, SYKE IFCB 2022,
  MedPlanktonSet, a lensless set and PlanktoScope images), keeping classes with at least 80 images.
  Those sets come with their own licences, hence `license: other`.
- Masks: nobody drew them by hand. Each training mask comes from a background-difference threshold on
  the crop, and crops where that rule doesn't work well are left out of the mask loss.

## Loading the PyTorch weights

Tested with `segmentation-models-pytorch` 0.5.0 and `timm` 1.0.20:

```python
import torch
import segmentation_models_pytorch as smp

ck = torch.load('unet_multitask.pt', map_location='cpu', weights_only=False)
model = smp.Unet(encoder_name='tu-tf_efficientnet_lite0', encoder_weights=None, classes=1,
                 activation=None, aux_params=dict(classes=len(ck['classes']), dropout=0.2))
model.load_state_dict(ck['model'])
model.eval()
mask_logits, class_logits = model(x)      # x: 1 x 3 x 224 x 224, normalised as above
```

`ck['classes']` is the same list as `classes.json`, and `ck['metrics']` has the validation scores.
I exported the ONNX file from these weights (opset 13, input `image`, outputs `mask_logits` and
`class_logits`); the two give the same outputs to within 0.00002.
