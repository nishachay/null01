# Models

Compact ONNX models bundled for local CPU inference.

| Model | Size | Parameters | Purpose | Provenance |
|---|---|---|---|---|
| `intent_net.onnx` | `68.6 KB` | `11,523` | Binary thumb-tap detector (`thr = 0.85` recommended) | 1D-CNN backbone pretrained on [`eth-siplab/microdpad`](https://huggingface.co/datasets/eth-siplab/microdpad), fine-tuned with hard negatives (`models/intent_net_report.json`). |
| `pointer_net.onnx` | `34.4 KB` | `3,772` | Optional neural pointer comparison (`0.156 ms` CPU) | Trained on local IMU sweep sessions (`models/pointer_net_v2_report.json`). Default active pointer uses the calibrated `2x3` linear decoder. |

## Metrics Summary

- `intent_net.onnx` (at `thr = 0.85`): `96.7%` event recall (`30` events), `85.8%` window recall, `0.66` false positives/min across `4.52 min` negative validation.
- `pointer_net.onnx`: `0.156 ms` CPU latency, max ONNX parity diff `6e-8` (velocity) / `0.0` (gate).

Dataset preparation scripts live in [`ml/`](../ml/).
