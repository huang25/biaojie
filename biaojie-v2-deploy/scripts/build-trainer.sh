#!/bin/sh
set -eu
test "$#" -eq 3 || { echo "Usage: $0 linux/arm64|linux/amd64 official-base@sha256:digest absolute-wheel-dir" >&2; exit 2; }
case "$1" in linux/arm64|linux/amd64) ;; *) exit 2;; esac
case "$2" in *@sha256:*) ;; *) echo "Base image digest required" >&2; exit 1;; esac
case "$3" in /*) ;; *) echo "Absolute wheel directory required" >&2; exit 1;; esac
test -d "$3"
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT
python3 "$root/scripts/package.py" --outputs "$(dirname "$root")" --archive "$temporary/source.tar.gz"
mkdir "$temporary/context"
tar -xzf "$temporary/source.tar.gz" -C "$temporary/context"
cp -R "$3" "$temporary/context/biaojie-v2-deploy/app/runtime-wheels"
docker build --platform "$1" --build-arg ASCEND_RUNTIME_IMAGE="$2" \
  -t biaojie-trainer:2.0.0 -f "$root/app/Dockerfile.trainer" "$temporary/context"
