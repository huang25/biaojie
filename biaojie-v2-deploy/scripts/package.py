#!/usr/bin/env python3
"""Create a source-only release from an explicit allowlist; no .env/data/private files."""
import argparse
import hashlib
import pathlib
import tarfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--outputs", type=pathlib.Path, required=True)
    parser.add_argument("--archive", type=pathlib.Path, required=True)
    args = parser.parse_args()
    base = args.outputs.resolve()
    selected = []
    deployment = base / "biaojie-v2-deploy"
    for path in deployment.rglob("*"):
        relative = path.relative_to(deployment)
        if not path.is_file() or path.is_symlink():
            continue
        allowed = (
            (len(relative.parts) == 1 and path.name == "README.md")
            or (relative.parts[0] == "scripts" and len(relative.parts) == 2 and path.suffix in {".py", ".sh"})
            or (relative.parts[0] == "docs" and len(relative.parts) == 2 and path.suffix == ".md")
            or (relative.parts[0] in {"app", "postgres", "redis"} and len(relative.parts) == 2
                and (path.name in {"README.md", "compose.yaml", ".env.example", "nginx.conf"}
                     or path.name.startswith("Dockerfile.") or path.suffix in {".sh", ".sql"}))
            or (relative.parts[0] == "locks" and len(relative.parts) == 3
                and relative.parts[1] in {"arm64", "amd64"} and path.name in {"images.lock.json", "images.env"})
        )
        if allowed:
            selected.append(path)
    for folder in ("yolo-annotator/backend/app", "yolo-annotator/backend/tests", "yolo-annotator/frontend/src", "yolo-annotator/frontend/public", "yolo-annotator/frontend/e2e"):
        for path in (base / folder).rglob("*"):
            if path.is_file() and not path.is_symlink() and not path.name.startswith(".") and path.suffix in {".py", ".tsx", ".ts", ".css", ".svg"}:
                if any(part in {"__pycache__", "runtime-wheels", "data", "secrets", "runtime", "node_modules"} for part in path.relative_to(base).parts):
                    continue
                selected.append(path)
    for filename in ("README.md", "VALIDATION.md", "backend/requirements.txt", "frontend/package.json", "frontend/package-lock.json", "frontend/index.html", "frontend/tsconfig.json", "frontend/vite.config.ts", "frontend/playwright.config.ts"):
        selected.append(base / "yolo-annotator" / filename)
    for filename in ("validation/cpu/SOURCE.md", "validation/cpu/onnx-validation.json",
                     "validation/cpu-negative/onnx-validation.json"):
        evidence = deployment / filename
        if evidence.is_file() and not evidence.is_symlink():
            selected.append(evidence)
    if args.archive.exists():
        raise ValueError("Refusing overwrite")
    with tarfile.open(args.archive, "w:gz") as archive:
        for path in sorted(set(selected)):
            archive.add(path, arcname=str(path.relative_to(base)), recursive=False)
    digest = hashlib.sha256(args.archive.read_bytes()).hexdigest()
    args.archive.with_name(args.archive.name + ".sha256").write_text(f"{digest}  {args.archive.name}\n")


if __name__ == "__main__":
    main()
