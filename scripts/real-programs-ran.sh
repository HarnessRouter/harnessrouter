#!/bin/bash
# Every test named in scripts/real-programs-tests.txt ran and passed. A test that is renamed, moved, skipped or no longer selected fails here.
#   scripts/real-programs-ran.sh <what `pytest -rp` printed>
set -euo pipefail
list="$(dirname "$0")/real-programs-tests.txt"
[ -s "$list" ] || { echo "no list of tests at $list"; exit 1; }
missing=0
while IFS= read -r id || [ -n "$id" ]; do
  grep -qxF -- "PASSED $id" "$1" || { echo "did not run and pass: $id"; missing=1; }
done < "$list"
[ "$missing" = 0 ] || exit 1
echo "all $(grep -c . "$list") tests with a real program ran and passed"
