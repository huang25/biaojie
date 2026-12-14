#!/usr/bin/env python3
"""Resolve Docker Hub indexes and architecture manifests without a Docker daemon."""
import argparse
import datetime
import hashlib
import json
import pathlib
import urllib.parse
import urllib.request

IMAGES = {
    "POSTGRES_IMAGE": ("postgres", "17"),
    "REDIS_IMAGE": ("redis", "7.2"),
    "PYTHON_IMAGE": ("python", "3.11-slim"),
    "NODE_IMAGE": ("node", "22-alpine"),
    "NGINX_IMAGE": ("nginx", "1.28-alpine"),
}


def resolve(repository, tag, architecture):
    scope = urllib.parse.quote(f"repository:library/{repository}:pull")
    with urllib.request.urlopen(f"https://auth.docker.io/token?service=registry.docker.io&scope={scope}") as response:
        token = json.load(response)["token"]
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json",
    }
    url = f"https://registry-1.docker.io/v2/library/{repository}/manifests/"
    with urllib.request.urlopen(urllib.request.Request(url + tag, headers=headers)) as response:
        raw = response.read()
        index_digest = response.headers.get("Docker-Content-Digest")
    assert index_digest == "sha256:" + hashlib.sha256(raw).hexdigest()
    index = json.loads(raw)
    matches = [m for m in index["manifests"] if m.get("platform", {}).get("os") == "linux"
               and m["platform"].get("architecture") == architecture]
    if len(matches) != 1:
        raise ValueError(f"Expected one linux/{architecture} manifest for {repository}:{tag}")
    digest = matches[0]["digest"]
    with urllib.request.urlopen(urllib.request.Request(url + digest, headers=headers)) as response:
        manifest = response.read()
    assert digest == "sha256:" + hashlib.sha256(manifest).hexdigest()
    return {"tag": f"docker.io/library/{repository}:{tag}", "index_digest": index_digest,
            "platform": f"linux/{architecture}", "image": f"docker.io/library/{repository}@{digest}"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", choices=["amd64", "arm64"], required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    images = {key: resolve(*value, args.arch) for key, value in IMAGES.items()}
    record = {"resolved_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "images": images}
    (args.output / "images.lock.json").write_text(json.dumps(record, indent=2) + "\n")
    (args.output / "images.env").write_text("".join(f"{key}={value['image']}\n" for key, value in images.items()))


if __name__ == "__main__":
    main()
