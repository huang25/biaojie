#!/usr/bin/env python3
"""Fetch hash-verified official Docker Hub OCI archives using the host network."""
import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lock", type=pathlib.Path, required=True)
    parser.add_argument("--key", required=True)
    args = parser.parse_args()
    item = json.loads(args.lock.read_text())["images"][args.key]
    repository, digest = item["image"].removeprefix("docker.io/").split("@")
    name = repository.split("/")[-1]
    architecture = item["platform"].split("/")[-1]
    tag = f"biaojie-base-{name}:{architecture}-{digest.split(':')[1][:12]}"
    scope = urllib.parse.quote(f"repository:{repository}:pull")
    with urllib.request.urlopen(f"https://auth.docker.io/token?service=registry.docker.io&scope={scope}", timeout=30) as response:
        token = json.load(response)["token"]
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"}
    registry = f"https://registry-1.docker.io/v2/{repository}"
    with tempfile.TemporaryDirectory(prefix="biaojie-oci-") as temporary:
        directory = pathlib.Path(temporary)
        blobs = directory / "blobs/sha256"
        blobs.mkdir(parents=True)

        def fetch(kind, expected):
            filename = blobs / expected.split(":")[1]
            with urllib.request.urlopen(urllib.request.Request(f"{registry}/{kind}/{expected}", headers=headers), timeout=180) as response:
                with filename.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
            actual = hashlib.file_digest(filename.open("rb"), "sha256").hexdigest()
            if expected != f"sha256:{actual}":
                raise ValueError("Registry blob hash mismatch")
            return filename

        manifest_file = fetch("manifests", digest)
        manifest = json.loads(manifest_file.read_text())
        for descriptor in [manifest["config"], *manifest["layers"]]:
            fetch("blobs", descriptor["digest"])
        index = {"schemaVersion": 2, "manifests": [{
            "mediaType": manifest["mediaType"], "digest": digest, "size": manifest_file.stat().st_size,
            "platform": {"os": "linux", "architecture": architecture},
            "annotations": {"io.containerd.image.name": "docker.io/library/" + tag,
                            "org.opencontainers.image.ref.name": tag},
        }]}
        (directory / "index.json").write_text(json.dumps(index))
        (directory / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
        archive_path = directory / "image.tar"
        with tarfile.open(archive_path, "w") as archive:
            for filename in [directory / "index.json", directory / "oci-layout", *blobs.iterdir()]:
                archive.add(filename, arcname=str(filename.relative_to(directory)))
        subprocess.run(["docker", "image", "load", "-i", str(archive_path)], check=True)
    print(tag)


if __name__ == "__main__":
    main()
