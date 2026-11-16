# qimsdk-python-single-stream-object-detection

## Purpose

QIM SDK Python app for single-stream YOLOX object detection from an MP4 file.
Decodes an MP4 with the Qualcomm hardware H.264 decoder, runs YOLOX inference
via the TFLite external delegate on the HTP/NPU, overlays detected bounding
boxes and class labels, and hardware-encodes the annotated video to an output
MP4 file.

## Files

- `main.py` — pipeline construction and execution
- `README.md` — this file

## Configuration

| Item       | Value |
|------------|-------|
| INPUT_FILE | `/root/Downloads/qimsdk_samples/media/car_static.mp4` |
| MODEL_PATH | `/root/Downloads/qimsdk_samples/models/yolox_quantized.tflite` |
| LABELS_PATH| `/root/Downloads/qimsdk_samples/labels/yolov8.json` |
| OUTPUT_FILE| `/tmp/obj_detect_out.mp4` |
| Backend    | TFLite external delegate, HTP/NPU |
| Confidence | 51.0 |

## Pipeline Flow

### Text Summary

filesrc reads the MP4; qtdemux + h264parse extract the H.264 stream;
v4l2h264dec decodes it; a queue decouples the decoder; a VideoFilter restricts
the stream to NV12; a tee splits into a video/overlay branch and an AI branch.
The AI branch runs qtimlvconverter (preprocess) → qtimltflite (YOLOX inference,
HTP/NPU) → qtimlpostprocess (yolov8 module, labels) → TextFilter metadata,
merged back with the video via qtimetamux. qtivoverlay draws boxes and labels;
v4l2h264enc + h264parse + mp4mux encode and mux; filesink writes the output MP4.

### Mermaid Diagram

```mermaid
flowchart LR
  src[filesrc] --> demux[qtdemux] --> parse[h264parse] --> dec[v4l2h264dec]
  dec --> q_dec[queue] --> vf[VideoFilter NV12] --> split((tee))
  split --> obj_mux[qtimetamux]
  split --> q1[queue] --> pre[qtimlvconverter] --> q2[queue] --> inf[qtimltflite]
  inf --> q4[queue] --> post[qtimlpostprocess yolov8] --> mlf[TextFilter] --> q5[queue] --> obj_mux
  obj_mux --> overlay[qtivoverlay] --> enc[v4l2h264enc] --> parse_out[h264parse] --> mux[mp4mux] --> sink[filesink]
```

## Steps to Run

All referenced models, labels, and media files are present on the device at the paths listed under Configuration.

```bash
scp main.py root@<device-ip>:~/
ssh root@<device-ip>
python3 ~/main.py
```

The annotated result is written to `/tmp/obj_detect_out.mp4` on the device.
