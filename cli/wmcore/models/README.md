# Bundled models

`face_detection_yunet_2026may.onnx` (229,738 bytes, sha256 `ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0`)
is the YuNet face detector from the OpenCV Zoo, copied unchanged:
https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet

- Used by `wmcore/adaptive.py` (`--adaptive`) through `cv2.FaceDetectorYN`, which exists in OpenCV 4.x and 5.x
  (the Haar `cv2.CascadeClassifier` it replaces was removed in OpenCV 5).
- Licence: MIT, Copyright (c) 2020 Shiqi Yu (`LICENSE-YuNet.txt`). The rest of this repository is under its own licence
  (see the top-level `LICENSE`).
- The checksum above is checked every time the file is loaded; a file that does not match is not used.
- To use another YuNet-format model, pass `--face-cascade path/to/model.onnx`.
