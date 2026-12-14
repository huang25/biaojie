#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
platform="${IMAGE_PLATFORM:-linux/amd64}"
tag="${IMAGE_TAG:-1.0.1-20261103}"
case "$platform" in
  linux/amd64) architecture=amd64 ;;
  linux/arm64) architecture=arm64 ;;
  *) printf 'Supported IMAGE_PLATFORM: linux/amd64 or linux/arm64\n' >&2; exit 1 ;;
esac
archive="${1:-$project_dir/../biaojie-images-linux-$architecture.tar.gz}"
mkdir -p "$(dirname "$archive")"
archive="$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")"
temporary="$archive.partial"
trap 'rm -f "$temporary"' EXIT
docker buildx build --platform "$platform" --provenance=false --load \
  --tag "biaojie-backend:$tag" "$project_dir/backend"
docker buildx build --platform "$platform" --provenance=false --load \
  --tag "biaojie-web:$tag" --file "$project_dir/deploy/Dockerfile.web" "$project_dir"
docker image save "biaojie-backend:$tag" "biaojie-web:$tag" | gzip > "$temporary"
mv "$temporary" "$archive"
(
  cd "$(dirname "$archive")"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$(basename "$archive")" > "$(basename "$archive").sha256"
  else
    shasum -a 256 "$(basename "$archive")" > "$(basename "$archive").sha256"
  fi
)
printf 'Images: biaojie-backend:%s, biaojie-web:%s (%s)\nArchive: %s\n' "$tag" "$tag" "$platform" "$archive"
