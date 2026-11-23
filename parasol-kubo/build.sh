#!/usr/bin/env bash
set -euo pipefail

# Track the latest ipfs/kubo release and pin docker-compose.yml to its
# multi-arch manifest digest. Version = the upstream tag verbatim (e.g.
# v0.43.1).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$SCRIPT_DIR"
STORE_ROOT="$(cd "$APP_ROOT/.." && pwd)"
APP_ID="parasol-kubo"
COMPOSE_FILE="$APP_ROOT/docker-compose.yml"
MANIFEST_FILE="$APP_ROOT/umbrel-app.yml"
UPSTREAM_IMAGE="docker.io/ipfs/kubo"
UPSTREAM_RELEASES_API="https://api.github.com/repos/ipfs/kubo/releases?per_page=20"

MODE="check"
REQUESTED_VERSION=""
RELEASE_NOTES=""

fail() {
  echo "Error: $*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command not found: $1"
}

current_version() {
  awk -F'"' '/^version:/ {print $2; exit}' "$MANIFEST_FILE"
}

resolve_latest_tag() {
  curl -sf "$UPSTREAM_RELEASES_API" | python3 -c "
import json, re, sys

data = json.load(sys.stdin)
pattern = re.compile(r'^v[0-9]+\.[0-9]+\.[0-9]+$')
candidates = [r for r in data if not r['draft'] and not r['prerelease'] and pattern.match(r['tag_name'])]
if not candidates:
    sys.exit('Could not find a primary release tag matching vX.Y.Z')
candidates.sort(key=lambda r: r['published_at'])
print(candidates[-1]['tag_name'])
"
}

validate_release_tag() {
  local tag="$1"
  [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || \
    fail "Unsupported ipfs/kubo tag format: $tag"
}

inspect_upstream_image() {
  local tag="$1"
  local inspection
  echo "Inspecting $UPSTREAM_IMAGE:$tag..." >&2
  inspection="$(docker buildx imagetools inspect "$UPSTREAM_IMAGE:$tag")"

  grep -q 'Platform:[[:space:]]*linux/amd64' <<<"$inspection" || \
    fail "$UPSTREAM_IMAGE:$tag does not publish linux/amd64"
  grep -q 'Platform:[[:space:]]*linux/arm64' <<<"$inspection" || \
    fail "$UPSTREAM_IMAGE:$tag does not publish linux/arm64"

  local digest
  digest="$(awk '/^Digest:/ {print $2; exit}' <<<"$inspection")"
  [[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] || \
    fail "Could not resolve the multi-architecture digest for $UPSTREAM_IMAGE:$tag"
  printf '%s\n' "$digest"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) MODE="check"; shift ;;
    --version) REQUESTED_VERSION="$2"; shift 2 ;;
    *) fail "Unknown option: $1" ;;
  esac
done

echo "Current package version: $(current_version)"
