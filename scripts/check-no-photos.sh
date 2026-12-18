#!/usr/bin/env bash
# Fails when a tracked image or PDF lies outside the allowed fixture folders.
set -euo pipefail

command -v file >/dev/null || { echo "check-no-photos: 'file' not found" >&2; exit 2; }

allowed() {
  case "$1" in
    frontend/static/* | backend/tests/photos/fixtures/*) return 0 ;;
  esac
  return 1
}

status=0
while IFS= read -r -d '' path; do
  allowed "$path" && continue

  ext=""
  case "$path" in
    *.*) ext=${path##*.} ;;
  esac
  ext=${ext,,}

  flagged=0
  case "$ext" in
    jpg | jpeg | png | tif | tiff | webp | heic | heif | gif | bmp | pdf | dng | raw | cr2 | nef | arw)
      flagged=1 ;;
  esac

  if [ "$flagged" -eq 0 ]; then
    mime=$(file --brief --mime-type -- "$path")
    case "$mime" in
      image/* | application/pdf) flagged=1 ;;
    esac
  fi

  if [ "$flagged" -eq 1 ]; then
    echo "$path"
    status=1
  fi
done < <(git ls-files -z)

exit "$status"
