#!/bin/sh
set -eu
test "$#" -ge 3 || { echo "Usage: $0 save|load images.tar image... OR $0 load images.tar checksum-file" >&2; exit 2; }
action=$1
archive=$2
shift 2
case "$action" in
  save)
    test ! -e "$archive"
    for image in "$@"; do docker image inspect "$image" >/dev/null; done
    docker image save -o "$archive" "$@"
    archive_dir=$(CDPATH= cd -- "$(dirname "$archive")" && pwd)
    archive_name=$(basename "$archive")
    (cd "$archive_dir" && shasum -a 256 "$archive_name") > "$archive.sha256"
    ;;
  load)
    checksum=$(CDPATH= cd -- "$(dirname "$1")" && pwd)/$(basename "$1")
    (cd "$(dirname "$archive")" && shasum -a 256 -c "$checksum")
    docker image load -i "$archive"
    ;;
  *) exit 2 ;;
esac
