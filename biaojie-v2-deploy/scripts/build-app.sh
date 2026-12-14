#!/bin/sh
set -eu
test "$#" -eq 1 || { echo "Usage: $0 arm64|amd64 (online build host)" >&2; exit 2; }
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
case "$1" in arm64|amd64) ;; *) exit 2;; esac
. "$root/locks/$1/images.env"
if test "${LOCAL_BASES:-false}" = true; then
  local_base() {
    digest=${2##*@sha256:}
    short=$(printf '%s' "$digest" | cut -c 1-12)
    printf 'biaojie-base-%s:%s-%s' "$1" "$3" "$short"
  }
  PYTHON_IMAGE=$(local_base python "$PYTHON_IMAGE" "$1")
  NODE_IMAGE=$(local_base node "$NODE_IMAGE" "$1")
  NGINX_IMAGE=$(local_base nginx "$NGINX_IMAGE" "$1")
fi
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT
python3 "$root/scripts/package.py" --outputs "$(dirname "$root")" --archive "$temporary/source.tar.gz"
mkdir "$temporary/context"
tar -xzf "$temporary/source.tar.gz" -C "$temporary/context"
context=$temporary/context
docker build --platform "linux/$1" --build-arg PYTHON_IMAGE="$PYTHON_IMAGE" -t biaojie-api:2.0.0 -f "$root/app/Dockerfile.api" "$context"
docker build --platform "linux/$1" --build-arg NODE_IMAGE="$NODE_IMAGE" --build-arg NGINX_IMAGE="$NGINX_IMAGE" -t biaojie-web:2.0.0 -f "$root/app/Dockerfile.web" "$context"
docker build --platform "linux/$1" --build-arg ULTRALYTICS_VERSION=8.4.203 --build-arg ONNX_VERSION=1.23.2 --build-arg ONNXRUNTIME_VERSION=1.31.1 -t biaojie-exporter:2.0.0 -f "$root/app/Dockerfile.exporter" "$context"
