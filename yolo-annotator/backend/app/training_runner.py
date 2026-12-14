"""Isolated training/export child process. Never substitutes CPU for NPU training."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil


def offline_settings():
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["WANDB_DISABLED"] = "true"
    os.environ["HF_HUB_OFFLINE"] = "1"
    from ultralytics import settings
    settings.update({key: False for key in (
        "sync", "hub", "clearml", "comet", "dvc", "mlflow", "neptune", "raytune", "tensorboard", "wandb",
    ) if key in settings})


def metric_callback(directory):
    def record(trainer):
        metrics = trainer.metrics

        def number(value):
            try:
                result = float(value)
                return result if math.isfinite(result) else None
            except (TypeError, ValueError):
                return None

        loss = trainer.tloss
        if isinstance(loss, dict):
            train_loss = number(sum(loss.values()))
        else:
            train_loss = number(loss.sum().item()) if loss is not None else None
        validation = [number(value) for key, value in metrics.items() if key.startswith("val/")]
        entry = {
            "epoch": int(trainer.epoch) + 1, "train_loss": train_loss,
            "val_loss": sum(value for value in validation if value is not None) if validation else None,
            "precision": number(metrics.get("metrics/precision(B)")),
            "recall": number(metrics.get("metrics/recall(B)")),
            "map50": number(metrics.get("metrics/mAP50(B)")),
            "map5095": number(metrics.get("metrics/mAP50-95(B)")),
        }
        with (directory / "metrics.ndjson").open("a") as stream:
            stream.write(json.dumps(entry, allow_nan=False) + "\n")
    return record


def train(directory, dataset, weights, params):
    offline_settings()
    import torch
    import torch_npu
    from ultralytics import YOLO, __version__ as ultralytics_version
    if not weights.is_file() or not dataset.is_file():
        raise ValueError("Offline weights and dataset must exist")
    if not torch.npu.is_available() or torch.npu.device_count() != 1:
        raise RuntimeError("Trainer requires exactly one isolated Ascend NPU; no CPU fallback")
    directory.mkdir(parents=True, exist_ok=True)
    model = YOLO(str(weights))
    model.add_callback("on_fit_epoch_end", metric_callback(directory))
    model.train(
        data=str(dataset), device="npu:0", epochs=params["epochs"], batch=params["batch"],
        imgsz=params["imgsz"], seed=params["seed"], workers=2, amp=False, plots=False,
        project=str(directory), name="fit", exist_ok=True, save=True, val=True,
    )
    for name in ("best.pt", "last.pt"):
        source = directory / "fit" / "weights" / name
        if not source.is_file():
            raise RuntimeError(f"Training did not produce {name}")
        shutil.copyfile(source, directory / name)
    versions = {
        "torch": torch.__version__, "torch_npu": torch_npu.__version__,
        "ultralytics": ultralytics_version, "python": platform.python_version(),
        "architecture": platform.machine(), "model": "yolo26n", "device": "npu:0",
        "weights_sha256": hashlib.sha256(weights.read_bytes()).hexdigest(),
    }
    (directory / "runtime-versions.json").write_text(json.dumps(versions, sort_keys=True))
    (directory / "effective-parameters.json").write_text(
        json.dumps(vars(model.trainer.args), default=str, sort_keys=True, indent=2))


def detections_match(actual, expected):
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    if (actual.shape != expected.shape or not np.isfinite(actual).all()
            or not np.isfinite(expected).all()):
        return False
    if not len(actual):
        return True
    # Close confidence scores can change rank across backends. Require a
    # complete one-to-one match instead of pairing rows by confidence order.
    compatible = np.isclose(actual[:, None, :4], expected[None, :, :4],
                            rtol=1e-3, atol=.05).all(axis=2)
    compatible &= np.isclose(actual[:, None, 4], expected[None, :, 4], rtol=1e-3, atol=1e-6)
    compatible &= actual[:, None, 5] == expected[None, :, 5]
    rows, columns = linear_sum_assignment(~compatible)
    return bool(compatible[rows, columns].all())


def export(directory, imgsz):
    offline_settings()
    import numpy as np
    import onnx
    import onnxruntime as ort
    import torch
    from PIL import Image
    from ultralytics import YOLO
    import yaml
    best = directory / "best.pt"
    if not best.is_file():
        raise ValueError("best.pt is required")
    model = YOLO(str(best))
    exported = Path(model.export(format="onnx", device="cpu", batch=1, imgsz=imgsz,
                                 dynamic=False, half=False, opset=18, simplify=False, nms=False))
    target = directory / "best.onnx"
    if exported.resolve() != target.resolve():
        shutil.copyfile(exported, target)
    graph = onnx.load(str(target))
    onnx.checker.check_model(graph)
    # Export a separate instance, so inference settings are not mutated by the exporter.
    reference = YOLO(str(best)).model.cpu().eval()
    # Ultralytics selects the one-to-one head for nms=False during export.
    reference.end2end = True
    reference.fuse(verbose=False)
    head = reference.model[-1]
    postprocess = head.postprocess
    head.postprocess = lambda values: values
    dense_shape = [1, sum((imgsz // int(stride)) ** 2 for stride in reference.stride), 4 + head.nc]
    checked = onnx.shape_inference.infer_shapes(graph)
    shapes = {value.name: [dim.dim_value for dim in value.type.tensor_type.shape.dim]
              for value in checked.graph.value_info}
    candidates = {node.input[0] for node in checked.graph.node
                  if node.op_type == "Split" and shapes.get(node.input[0]) == dense_shape}
    if len(candidates) != 1:
        raise ValueError("Cannot locate YOLO26 dense detection tensor for parity verification")
    dense_name = candidates.pop()
    checked.graph.output.append(onnx.helper.make_tensor_value_info(dense_name, onnx.TensorProto.FLOAT, dense_shape))
    # Add a diagnostic output in memory only. Published best.onnx keeps its
    # single [1,N,6] output. Dense parity covers negative images before top-k ties.
    session = ort.InferenceSession(checked.SerializeToString(), providers=["CPUExecutionProvider"])
    if (directory / "validation-sample.jpg").is_file():
        samples = [directory / "validation-sample.jpg"]
    else:
        data = yaml.safe_load((directory / "dataset" / "data.yaml").read_text())
        source_dir = Path(data["path"]) / data["val"]
        samples = sorted(source_dir.glob("*.jpg"))[:3]
    if not samples:
        raise ValueError("ONNX parity requires validation images")
    reports = []
    for sample in samples:
        with Image.open(sample) as original:
            image = original.convert("RGB")
            scale = min(imgsz / image.width, imgsz / image.height)
            resized = image.resize((round(image.width * scale), round(image.height * scale)))
            canvas = Image.new("RGB", (imgsz, imgsz), (114, 114, 114))
            canvas.paste(resized, ((imgsz - resized.width) // 2, (imgsz - resized.height) // 2))
            pixels = np.asarray(canvas).copy()
        tensor = np.transpose(pixels.astype(np.float32) / 255, (2, 0, 1))[None]
        actual, actual_dense = session.run(None, {session.get_inputs()[0].name: tensor})
        if actual.ndim != 3 or actual.shape[0] != 1 or actual.shape[-1] != 6 or not np.isfinite(actual).all():
            raise ValueError("Expected finite YOLO26 end-to-end [1,N,6] ONNX output")
        with torch.inference_mode():
            prediction = reference(torch.from_numpy(tensor))
        dense_tensor = prediction[0] if isinstance(prediction, tuple) else prediction
        expected_dense = dense_tensor.cpu().numpy()
        if not (np.isfinite(actual_dense).all()
                and np.allclose(actual_dense[..., :4], expected_dense[..., :4], rtol=1e-3, atol=.05)
                and np.allclose(actual_dense[..., 4:], expected_dense[..., 4:], rtol=1e-3, atol=1e-6)):
            raise ValueError("ONNX and PyTorch dense predictions do not match")
        expected = postprocess(dense_tensor).cpu().numpy()[0]
        detections = actual[0]
        detections = detections[detections[:, 4] > .001]
        expected = expected[expected[:, 4] > .001]

        if not detections_match(detections, expected):
            raise ValueError("ONNX and PyTorch CPU predictions do not match")
        reports.append({"image": sample.name, "dense_predictions": dense_shape[1],
                        "dense_parity": True, "detections": len(detections), "passed": True})
    (directory / "onnx-validation.json").write_text(json.dumps({
        "passed": True, "samples": reports, "opset": 18, "input": [1, 3, imgsz, imgsz],
        "output": "[1,N,6]: x1,y1,x2,y2,confidence,class_id", "nms": False,
        "normalization": "RGB / 255, letterbox with value 114", "precision": "FP32",
        "torch": torch.__version__, "onnxruntime": ort.__version__,
        "detection_matching": "one_to_one",
    }, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("train", "export", "smoke"))
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--device-id")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.action == "smoke":
        if not all((args.dataset, args.weights, args.device_id, args.report)):
            parser.error("smoke requires --dataset --weights --device-id --report")
        args.report.unlink(missing_ok=True)
        directory = args.report.parent / f"smoke-{args.device_id}"
        directory.mkdir(parents=True, exist_ok=True)
        import yaml
        dataset = yaml.safe_load(args.dataset.read_text())
        dataset["path"] = str(Path(dataset.get("path", args.dataset.parent)).resolve())
        (directory / "dataset").mkdir(exist_ok=True)
        (directory / "dataset" / "data.yaml").write_text(yaml.safe_dump(dataset))
        params = {"epochs": 1, "batch": 1, "imgsz": 640, "seed": 42}
        train(directory, args.dataset, args.weights, params)
        export(directory, 640)
        versions = json.loads((directory / "runtime-versions.json").read_text())
        report = {"verified": True, "model": "yolo26n", "device_ids": [args.device_id],
                  "checks": {"npu_training": True, "onnx": True}, "versions": versions,
                  "weights_sha256": hashlib.sha256(args.weights.read_bytes()).hexdigest()}
        temporary = args.report.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, indent=2))
        temporary.replace(args.report)
        return
    if not args.run_dir:
        parser.error("--run-dir is required")
    params = json.loads((args.run_dir / "parameters.json").read_text())
    if args.action == "train":
        train(args.run_dir, args.run_dir / "dataset" / "data.yaml",
              Path(os.getenv("YOLO26_WEIGHTS", "/models/yolo26n.pt")), params)
    else:
        export(args.run_dir, params["imgsz"])


if __name__ == "__main__":
    main()
