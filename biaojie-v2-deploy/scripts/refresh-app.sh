#!/bin/sh
set -eu
# Refresh source only after a full dependency build; reject changed requirements.
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
source_hash=$(shasum -a 256 "$(dirname "$root")/yolo-annotator/backend/requirements.txt" | cut -d ' ' -f 1)
for image in biaojie-api:2.0.0 biaojie-exporter:2.0.0; do
  image_hash=$(docker run --rm --network none --entrypoint sha256sum "$image" /app/requirements.txt | cut -d ' ' -f 1)
  test "$source_hash" = "$image_hash" || { echo "Requirements changed; run a complete build instead" >&2; exit 1; }
done
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT
python3 "$root/scripts/package.py" --outputs "$(dirname "$root")" --archive "$temporary/source.tar.gz"
mkdir "$temporary/context"
tar -xzf "$temporary/source.tar.gz" -C "$temporary/context"
for image in biaojie-api:2.0.0 biaojie-exporter:2.0.0; do
  docker build --build-arg BASE_IMAGE="$image" -t "$image" \
    -f "$root/app/Dockerfile.refresh" "$temporary/context"
done
