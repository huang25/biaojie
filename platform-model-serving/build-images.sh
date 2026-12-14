#!/bin/bash
set -euo pipefail
if [ "$#" -ne 2 ]; then
  echo "Usage: bash build-images.sh /path/to/backend/app /path/to/frontend/dist" >&2
  exit 2
fi
src=$(cd -- "$1" && pwd)
dist=$(cd -- "$2" && pwd)
test -s "$dist/index.html"
for module in main migrate inference_worker inference_gateway; do
  test -s "$src/$module.py"
done
for base in biaojie-api:2.0.0 biaojie-web:2.0.0 platform-trainer:2.0.1-910b; do
  test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$base")" = linux/arm64
done
for tag in biaojie-api:2.1.1-serving biaojie-web:2.1.1-serving platform-inference-worker:2.1.1-910b; do
  if docker image inspect "$tag" >/dev/null 2>&1; then
    echo "Refusing to overwrite existing release image: $tag" >&2
    exit 1
  fi
done
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/api" "$work/trainer" "$work/web"
mkdir "$work/api/app" "$work/trainer/app" "$work/web/dist"
cp "$src/"*.py "$work/api/app/"
for module in "$src/"*.py; do
  if [ "${module##*/}" != training_runner.py ]; then
    cp "$module" "$work/trainer/app/"
  fi
done
cp -R "$dist/." "$work/web/dist/"
# COPY preserves staged modes; the image's unprivileged users must be able to read these files.
find "$work/api/app" "$work/trainer/app" "$work/web/dist" -type d -exec chmod 0755 {} +
find "$work/api/app" "$work/trainer/app" "$work/web/dist" -type f -exec chmod 0644 {} +
docker build --pull=false --network=none -f - -t biaojie-api:2.1.1-serving "$work/api" <<'DOCKERFILE'
FROM biaojie-api:2.0.0
COPY app/ /app/app/
DOCKERFILE
docker build --pull=false --network=none -f - -t platform-inference-worker:2.1.1-910b "$work/trainer" <<'DOCKERFILE'
FROM platform-trainer:2.0.1-910b
COPY app/ /app/app/
DOCKERFILE
docker build --pull=false --network=none -f - -t biaojie-web:2.1.1-serving "$work/web" <<'DOCKERFILE'
FROM biaojie-web:2.0.0
COPY dist/ /usr/share/nginx/html/
DOCKERFILE
echo "Release images built; no containers changed."
