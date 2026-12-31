#!/usr/bin/env bash
# Scan the git history of a repository (default: this one) for secrets.
# Exits 42 if a secret is found. Needs Go to build the scanner.
set -euo pipefail

version=v8.30.1
root=$(cd "$(dirname "$0")/.." && pwd)
bin=${XDG_CACHE_HOME:-$HOME/.cache}/ai-familiar/gitleaks-$version

if [ ! -x "$bin/gitleaks" ]; then
  GOBIN=$bin go install "github.com/zricethezav/gitleaks/v8@$version"
fi

exec "$bin/gitleaks" git --redact --no-banner --exit-code 42 "${1:-$root}"
