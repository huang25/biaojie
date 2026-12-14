"""Single-card YOLO26n serving worker. Never selects a CPU inference device."""
from collections import OrderedDict
import hashlib
import io
import logging
import math
import os
from pathlib import Path
import shutil
import signal
import tempfile
import threading
import time

from PIL import Image
from sqlalchemy import select

from .inference import InferenceService
from .services import Services
from .training_runner import offline_settings
from .training_worker import worker_lock


logger = logging.getLogger(__name__)
HEARTBEAT = Path("/tmp/inference-worker.heartbeat")


def detection_json(rows, classes, width, height, scale, left, top):
    labels = {entry["train_id"]: entry for entry in classes}
    results = []
    for x1, y1, x2, y2, confidence, class_idx in rows:
        if (not all(math.isfinite(v) for v in (x1, y1, x2, y2, confidence, class_idx))
                or not 0 <= confidence <= 1 or class_idx != int(class_idx)):
            raise ValueError("Invalid YOLO26 detection")
        if confidence < .25:
            continue
        label = labels[int(class_idx)]
        x1, x2 = (max(0, min(width, (x - left) / scale)) for x in (x1, x2))
        y1, y2 = (max(0, min(height, (y - top) / scale)) for y in (y1, y2))
        if x2 <= x1 or y2 <= y1:
            continue
        pixels = dict(x1=x1, y1=y1, x2=x2, y2=y2)
        results.append(dict(class_id=label["class_id"], class_name=label["name"], confidence=confidence,
                            **pixels, normalized=dict(x1=x1 / width, y1=y1 / height,
                                                      x2=x2 / width, y2=y2 / height)))
    return results


class ModelCache:
    def __init__(self, inference, loader):
        self.inference, self.loader = inference, loader
        self.models = OrderedDict()
        self.root = self.inference.root / "models"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for interrupted in self.root.glob("load-*"):
            if interrupted.is_dir() and not interrupted.is_symlink():
                shutil.rmtree(interrupted)

    def load(self, version, *, revalidate=False):
        key = (version.project_id, version.id)
        if key in self.models and not revalidate:
            self.models.move_to_end(key)
            return self.models[key]
        # Verify a fresh copy for every deliberate activation, even on a cache hit.
        artifact = version.artifact
        store = self.inference.svc.storage_for(version.storage_id)
        with tempfile.TemporaryDirectory(dir=self.root, prefix="load-") as temp:
            weights = Path(temp) / "best.pt"
            size = 0
            digest = hashlib.sha256()
            with weights.open("xb") as stream:
                for block in store.iter_bytes(artifact["key"], artifact["etag"], artifact["version"]):
                    size += len(block)
                    if size > artifact["size"]:
                        raise ValueError("Model artifact size changed")
                    digest.update(block)
                    stream.write(block)
            if size != artifact["size"] or digest.hexdigest() != artifact["sha256"]:
                raise ValueError("Model artifact SHA-256 mismatch")
            model = self.models.get(key)
            if model is None:
                model = self.loader(weights, version)
            self.models[key] = model
            self.models.move_to_end(key)
            if len(self.models) > 2:
                self.models.popitem(last=False)
        return model


def letterbox(image, size):
    scale = min(size / image.width, size / image.height)
    resized = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                           Image.Resampling.BILINEAR)
    left, top = (size - resized.width) // 2, (size - resized.height) // 2
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    canvas.paste(resized, (left, top))
    return canvas, scale, left, top


class NPUBackend:
    def __init__(self):
        offline_settings()
        import numpy
        import torch
        import torch_npu  # noqa: F401
        from ultralytics import YOLO

        if not torch.npu.is_available() or torch.npu.device_count() != 1:
            raise RuntimeError("Inference requires exactly one isolated Ascend NPU; no CPU fallback")
        torch.npu.set_device("npu:0")
        self.torch, self.numpy, self.yolo = torch, numpy, YOLO
        self.device = torch.device("npu:0")
        if (torch.ones(1, device=self.device) + 1).item() != 2:
            raise RuntimeError("NPU compute smoke test failed")

    def forward(self, model, canvas):
        pixels = self.numpy.asarray(canvas, dtype=self.numpy.float32).transpose(2, 0, 1).copy()
        tensor = self.torch.from_numpy(pixels).unsqueeze(0).to(self.device) / 255
        with self.torch.inference_mode():
            output = model(tensor)
        output = output[0] if isinstance(output, tuple) else output
        if (output.device != self.device or output.ndim != 3 or output.shape[0] != 1
                or output.shape[-1] != 6 or not self.torch.isfinite(output).all().item()):
            raise ValueError("Expected finite YOLO26 [1,N,6] detections on npu:0")
        return output[0].cpu().tolist()

    def load(self, path, version):
        # Only verified artifacts produced by this platform reach the checkpoint loader.
        wrapper = self.yolo(str(path), task="detect")
        model = wrapper.model.float().eval()
        expected = {entry["train_id"]: entry["name"] for entry in version.classes}
        names = model.names if isinstance(model.names, dict) else dict(enumerate(model.names))
        if names != expected or not hasattr(model.model[-1], "one2one_cv2"):
            raise ValueError("Checkpoint does not match the frozen YOLO26 class mapping")
        # Training checkpoints may default to the dense head, as with ONNX export.
        model.end2end = True
        model.to(self.device)
        if any(param.device != self.device for param in model.parameters()):
            raise RuntimeError("Checkpoint parameters did not move to npu:0")
        sample = Image.new("RGB", (version.imgsz, version.imgsz), (114, 114, 114))
        detection_json(self.forward(model, sample), version.classes, version.imgsz, version.imgsz, 1, 0, 0)
        logger.info("Validated model version %s on physical NPU 1 / logical npu:0", version.id)
        return model

    def predict(self, cache, version, data):
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            canvas, scale, left, top = letterbox(image, version.imgsz)
        detections = detection_json(self.forward(cache.load(version), canvas),
                                    version.classes, width, height, scale, left, top)
        return dict(width=width, height=height, model_version_id=version.id, detections=detections)


def main():
    logging.basicConfig(level=logging.INFO)
    if os.getenv("INFERENCE_DEVICE_ID") != "1" or os.getenv("ASCEND_RT_VISIBLE_DEVICES") != "0":
        raise SystemExit("Inference must be assigned physical NPU 1 as logical npu:0")
    shutdown = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: shutdown.set())
    svc = Services(initialize=False)
    try:
        # Use the same host locking convention as training, including during upgrade/rollback.
        with worker_lock(svc.settings.training_root, "trainer", "1"):
            with svc.engine.connect() as conn:
                conn.execute(select(1))
            backend = NPUBackend()
            inference = InferenceService(svc)
            cache = ModelCache(inference, backend.load)
            HEARTBEAT.touch()

            def pulse():
                while not shutdown.wait(2):
                    HEARTBEAT.touch()

            heartbeat = threading.Thread(target=pulse, daemon=True)
            heartbeat.start()
            try:
                last_cleanup = -60
                while not shutdown.is_set():
                    if time.monotonic() - last_cleanup >= 60:
                        inference.cleanup()
                        last_cleanup = time.monotonic()
                    if not inference.publish_next(lambda model: cache.load(model, revalidate=True)):
                        if not inference.work_one(lambda model, data: backend.predict(cache, model, data)):
                            shutdown.wait(.5)
            finally:
                shutdown.set()
                heartbeat.join()
                HEARTBEAT.unlink(missing_ok=True)
    finally:
        svc.engine.dispose()


if __name__ == "__main__":
    main()
