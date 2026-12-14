#!/bin/sh
set -eu
test "$#" -eq 6 || { echo "Usage: $0 trainer-image explicit-device-ids absolute-smoke-dir absolute-report-dir absolute-driver-dir explicit-device-group-ids" >&2; exit 2; }
image=$1
devices=$2
smoke=$3
reports=$4
driver=$5
groups=$6
test -n "$groups" || { echo "Explicit host device group IDs required" >&2; exit 1; }
case "$smoke:$reports:$driver" in /*:/*:/*) ;; *) echo "Absolute paths required" >&2; exit 1;; esac
test -f "$smoke/data.yaml"
test -f "$smoke/yolo26n.pt"
mkdir -p "$reports"
group_args=
oldIFS=$IFS
IFS=,
for group in $groups; do
  case "$group" in ''|*[!0-9]*) echo "Numeric explicit host device group IDs required" >&2; exit 1;; esac
  group_args="$group_args --group-add=$group"
done
IFS=$oldIFS
oldIFS=$IFS
IFS=,
for device in $devices; do
  case "$device" in ''|*[!0-9]*) echo "Numeric explicit device IDs required" >&2; exit 1;; esac
  test -c "/dev/davinci$device"
  test ! -e "$reports/device-$device.json" || { echo "Use a fresh report directory" >&2; exit 1; }
  # group_args contains only validated decimal IDs and literal option prefixes.
  IFS=$oldIFS
  docker run --rm --network none --user 10001:10001 $group_args \
    --device "/dev/davinci$device:/dev/davinci0" \
    --device /dev/davinci_manager --device /dev/devmm_svm --device /dev/hisi_hdc \
    -e ASCEND_VISIBLE_DEVICES="$device" -e ASCEND_RT_VISIBLE_DEVICES=0 \
    -v "$driver:/usr/local/Ascend/driver:ro" -v "$smoke:/smoke:ro" -v "$reports:/reports" \
    "$image" python -m app.training_runner smoke --device-id "$device" \
    --dataset /smoke/data.yaml --weights /smoke/yolo26n.pt --report "/reports/device-$device.json"
  IFS=,
done
IFS=$oldIFS
python3 "$(dirname "$0")/verify-runtime.py" --devices "$devices" --reports "$reports"
