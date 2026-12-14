"""Validate an exported dataset and optionally execute a small CPU training run."""
import argparse
import os
from pathlib import Path
import tempfile
import zipfile

import yaml
from PIL import Image


def verify(directory):
    config = yaml.safe_load((directory / "data.yaml").read_text())
    names = config["names"]
    counts = {}
    for split in ("train", "val"):
        image_dir = directory / config[split]
        assert image_dir.is_dir(), f"Missing {split} image directory"
        images = list(image_dir.glob("*.jpg"))
        counts[split] = len(images)
        for image in images:
            with Image.open(image) as bitmap:
                bitmap.verify()
            label = directory / "labels" / split / f"{image.stem}.txt"
            assert label.is_file(), f"Missing labels: {image.name}"
            for row in label.read_text().splitlines():
                values = row.split()
                assert len(values) == 5, f"Malformed label: {label.name}"
                category, x, y, width, height = map(float, values)
                assert category.is_integer() and int(category) in names
                assert width > 0 and height > 0
                assert all(0 <= v <= 1 for v in (x, y, width, height))
                assert x - width / 2 >= -1e-7 and x + width / 2 <= 1 + 1e-7
                assert y - height / 2 >= -1e-7 and y + height / 2 <= 1 + 1e-7
    print(f"PASS: export format, images and labels; train={counts['train']}, val={counts['val']}")
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--train", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("var/yolo-validation"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("YOLO_CONFIG_DIR", str((args.output / "settings").resolve()))
    os.environ.setdefault("YOLO_OFFLINE", "true")
    os.environ.setdefault("MPLCONFIGDIR", str((args.output / "matplotlib").resolve()))
    with tempfile.TemporaryDirectory(prefix="yolo-export-") as temporary:
        directory = Path(temporary)
        with zipfile.ZipFile(args.archive) as archive:
            for name in archive.namelist():
                assert (directory / name).resolve().is_relative_to(directory.resolve()), "Unsafe ZIP path"
            archive.extractall(directory)
        counts = verify(directory)
        from ultralytics.data.utils import check_det_dataset
        check_det_dataset(str(directory / "data.yaml"), autodownload=False)
        print("PASS: Ultralytics dataset loader")
        if args.train:
            assert all(counts.values()), "Training smoke test requires nonempty train and val splits"
            from ultralytics import YOLO
            model = YOLO("yolo11n.yaml")
            model.train(
                data=str(directory / "data.yaml"), epochs=1, imgsz=64, batch=2,
                workers=0, device="cpu", pretrained=False, amp=False, plots=False,
                save=False, val=False, project=str(args.output.resolve()), name="smoke",
                exist_ok=True, optimizer="SGD",
            )
            print("PASS: one CPU training epoch")


if __name__ == "__main__":
    main()
