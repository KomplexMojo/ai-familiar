#!/usr/bin/env bash
# Plant a fake key in a throwaway repository and check that the scan fails.
# The key is made up at run time, so no key is ever stored here.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

random=$(head -c 512 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9' | cut -c1-36)
printf 'token = "%s%s"\n' 'ghp_' "$random" > "$tmp/settings.txt"

git -C "$tmp" init -q
git -C "$tmp" add settings.txt
git -C "$tmp" -c user.name=test -c user.email=test@example.invalid \
  -c commit.gpgsign=false commit -q -m "Plant a fake key"

status=0
"$here/scan-secrets.sh" "$tmp" || status=$?

if [ "$status" -ne 42 ]; then
  echo "FAIL: the scan did not catch the planted fake key (exit $status)" >&2
  exit 1
fi
echo "OK: the scan caught the planted fake key"
