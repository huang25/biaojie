#!/usr/bin/env python3
"""Save three self-contained offline deployment directories without real configuration."""
import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import tarfile

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", choices=["arm64", "amd64"], required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--packages", nargs="+", choices=["postgres", "redis", "app"])
    args = parser.parse_args()
    if args.output.exists() and not args.packages:
        raise ValueError("Refusing to replace an existing bundle")
    locked = json.loads((ROOT / f"locks/{args.arch}/images.lock.json").read_text())
    groups = {
        "postgres": [("POSTGRES_IMAGE", locked["images"]["POSTGRES_IMAGE"]["image"], f"biaojie-postgres:17-2.0.0-{args.arch}")],
        "redis": [("REDIS_IMAGE", locked["images"]["REDIS_IMAGE"]["image"], f"biaojie-redis:7.2-2.0.0-{args.arch}")],
        "app": [("API_IMAGE", "biaojie-api:2.0.0", "biaojie-api:2.0.0"),
                ("WEB_IMAGE", "biaojie-web:2.0.0", "biaojie-web:2.0.0"),
                ("EXPORTER_IMAGE", "biaojie-exporter:2.0.0", "biaojie-exporter:2.0.0")],
    }
    if args.packages:
        groups = {group: images for group, images in groups.items() if group in args.packages}
    for group in groups:
        if (args.output / group).exists() or (args.output / f"{group}-2.0.0-linux-{args.arch}.tar.gz").exists():
            raise ValueError(f"Refusing to replace existing {group} bundle")
    # Inspect every required image before creating a partially populated release.
    for images in groups.values():
        for _, source, _ in images:
            subprocess.run(["docker", "image", "inspect", source], check=True, stdout=subprocess.DEVNULL)
    for group, images in groups.items():
        bundle = args.output / group
        package = bundle / group
        package.mkdir(parents=True)
        for path in (ROOT / group).iterdir():
            if path.is_file() and (path.name in {".env.example", "README.md", "compose.yaml", "nginx.conf"}
                                   or path.suffix in {".sh", ".sql"} or path.name.startswith("Dockerfile.")):
                shutil.copy2(path, package / path.name)
        scripts = bundle / "scripts"
        scripts.mkdir()
        for path in (ROOT / "scripts").iterdir():
            if path.is_file() and path.suffix in {".sh", ".py"}:
                shutil.copy2(path, scripts / path.name)
        locks = bundle / f"locks/{args.arch}"
        locks.mkdir(parents=True)
        shutil.copy2(ROOT / f"locks/{args.arch}/images.lock.json", locks / "images.lock.json")
        if (ROOT / "docs").is_dir():
            docs = bundle / "docs"
            docs.mkdir()
            for path in (ROOT / "docs").glob("*.md"):
                shutil.copy2(path, docs / path.name)
        manifest = []
        for key, source, target in images:
            if source != target:
                subprocess.run(["docker", "image", "tag", source, target], check=True)
            metadata = json.loads(subprocess.check_output(["docker", "image", "inspect", target]))[0]
            manifest.append({"key": key, "source": source, "image": target, "id": metadata["Id"],
                             "os": metadata["Os"], "architecture": metadata["Architecture"]})
        (bundle / "images.env").write_text("".join(f"{entry['key']}={entry['image']}\n" for entry in manifest))
        (bundle / "image-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        if group == "app":
            models = bundle / "models"
            models.mkdir()
            checkpoint = ROOT / "validation/cpu/best.pt"
            with checkpoint.open("rb") as stream:
                weight_hash = hashlib.file_digest(stream, "sha256").hexdigest()
            if weight_hash != "9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef":
                raise ValueError("Public YOLO26n checkpoint does not match official release digest")
            shutil.copy2(checkpoint, models / "yolo26n.pt")
            shutil.copy2(ROOT / "validation/cpu/SOURCE.md", models / "SOURCE.md")
            evidence = bundle / "validation"
            evidence.mkdir()
            for role in ("cpu", "cpu-negative"):
                report = ROOT / f"validation/{role}/onnx-validation.json"
                if json.loads(report.read_text()).get("passed") is not True:
                    raise ValueError(f"CPU parity evidence missing: {role}")
                shutil.copy2(report, evidence / f"{role}-onnx-validation.json")
            source = ROOT.parent / "yolo-annotator/backend/app"
            expected = {str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in sorted(source.rglob("*.py"))}
            for role in ("api", "exporter"):
                actual = json.loads(subprocess.check_output(["docker", "run", "--rm", "--network", "none",
                    "--entrypoint", "python", f"biaojie-{role}:2.0.0", "-c",
                    "import pathlib,hashlib,json; root=pathlib.Path('/app/app'); "
                    "print(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*.py'))}))"], text=True))
                if actual != expected:
                    raise ValueError(f"{role} image source differs from current source; rebuild before bundling")
                versions = subprocess.check_output(["docker", "run", "--rm", "--network", "none",
                    "--entrypoint", "python", f"biaojie-{role}:2.0.0", "-m", "pip", "freeze"], text=True)
                (bundle / f"python-packages-{role}.txt").write_text(versions)
            (bundle / "source-files.json").write_text(json.dumps(expected, sort_keys=True, indent=2) + "\n")
            (bundle / "source-tree.sha256").write_text(hashlib.sha256(
                json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()).hexdigest() + "\n")
        archive = bundle / "images.tar"
        subprocess.run(["sh", str(ROOT / "scripts/offline-images.sh"), "save", str(archive),
                        *[entry["image"] for entry in manifest]], check=True)
        (bundle / "OFFLINE.md").write_text(
            f"# {group} offline bundle (2.0.0, linux/{args.arch})\n\n"
            "From this bundle directory run `sh scripts/offline-images.sh load images.tar images.tar.sha256`.\n"
            f"Copy `{group}/.env.example` to `{group}/.env`, fill credentials and host paths, "
            "and use the exact local image references in `images.env`. They were loaded from the archive; "
            "no Docker Hub connection is needed. Compare `docker image inspect` IDs with `image-manifest.json`.\n"
            f"Read `{group}/README.md` before `cd {group}` and `docker compose up -d --wait`.\n"
            "The original official registry digests are retained in locks/. No real .env, credentials, "
            "application data, master key, or verified Ascend report is included.\n"
            "The app bundle contains CPU images only; training remains disabled until separately validated.\n"
        )
        lines = []
        for path in sorted(bundle.rglob("*")):
            if path.is_file() and path.name != "SHA256SUMS":
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                lines.append(f"{digest}  {path.relative_to(bundle)}\n")
        (bundle / "SHA256SUMS").write_text("".join(lines))
        deliverable = args.output / f"{group}-2.0.0-linux-{args.arch}.tar.gz"
        with tarfile.open(deliverable, "w:gz", compresslevel=1) as archive:
            archive.add(bundle, arcname=group)
        with deliverable.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        deliverable.with_name(deliverable.name + ".sha256").write_text(f"{checksum}  {deliverable.name}\n")
        print(f"Created {deliverable} ({deliverable.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
