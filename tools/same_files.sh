# The folder holds the listed files, each with its digest, and nothing else.
# Usage: LISTED="$digests" bash tools/same_files.sh FOLDER
# `library-catalog` is skipped: an earlier attempt of a run can leave it there,
# and nothing reads it from among the builds.
set -euo pipefail
listed=$(grep . <<< "$LISTED")
cd "$1"
found=$(find . -path ./library-catalog -prune -o ! -type d -print | cut -c3- | LC_ALL=C sort)
if [[ "$(cut -c67- <<< "$listed" | LC_ALL=C sort)" != "$found" ]]; then
  echo "$1 does not hold the files that were made" >&2
  exit 1
fi
sha256sum --check --strict <<< "$listed"
