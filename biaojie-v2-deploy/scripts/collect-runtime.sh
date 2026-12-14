#!/bin/sh
set -eu
test "$#" -eq 2 || { echo "Usage: $0 locked-trainer-image output-directory" >&2; exit 2; }
image=$1
out=$2
mkdir -p "$out"
docker image inspect "$image" > "$out/image-inspect.json"
docker run --rm --network none --entrypoint python "$image" -m pip freeze > "$out/python-packages.txt"
docker image save -o "$out/trainer-image.tar" "$image"
shasum -a 256 "$out"/* > "$out/SHA256SUMS"
