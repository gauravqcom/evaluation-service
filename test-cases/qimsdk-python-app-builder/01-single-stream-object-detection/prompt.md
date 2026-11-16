Create a QIM SDK Python app for single-stream object detection from an MP4 file, encoding the result to a file.

## Pipeline Behavior
- Decode an MP4 file using Qualcomm hardware decoder
- Run YOLOX object detection on full frames using NPU
- Overlay bounding boxes and class labels on each frame
- Encode the overlaid video and save to an output MP4 file

## Configuration
- Input:      /root/Downloads/qimsdk_samples/media/car_static.mp4
- Model:      /root/Downloads/qimsdk_samples/models/yolox_quantized.tflite
- Labels:     /root/Downloads/qimsdk_samples/labels/yolov8.json
- Backend:    TFLite external delegate, HTP/NPU
- Confidence: 51.0
- Output:     encode to file at /tmp/obj_detect_out.mp4
