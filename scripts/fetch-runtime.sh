#!/usr/bin/env bash
# Populate Vendor/runtime with a relocatable Python, mutagen, yt-dlp_macos, and ffmpeg/ffprobe.
# Intended for macos-14 (Apple Silicon) CI. Safe to re-run.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${ROOT}/Vendor/runtime"
ARCH="$(uname -m)"
if [[ "$ARCH" != "arm64" ]]; then
  echo "error: this script packages arm64 (Apple Silicon) binaries; host is $ARCH" >&2
  exit 1
fi

mkdir -p "$OUT"/{bin,lib,python}
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "==> Python (python-build-standalone, aarch64 install_only)"
# GitHub API requires auth from Actions runners (unauthenticated → 403).
gh_curl() {
  if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    curl -fsSL -H "Authorization: Bearer ${GITHUB_TOKEN}" -H "Accept: application/vnd.github+json" "$@"
  else
    curl -fsSL -H "Accept: application/vnd.github+json" "$@"
  fi
}
# Resolve a recent CPython 3.12 install_only tarball for aarch64-apple-darwin.
gh_curl "https://api.github.com/repos/astral-sh/python-build-standalone/releases?per_page=20" \
  -o "$TMP/pbs-releases.json"
PY_URL="$(python3 -c '
import json, re, sys
releases = json.load(open(sys.argv[1], encoding="utf-8"))
pat = re.compile(r"cpython-3\.12\.\d+\+\d+-aarch64-apple-darwin-install_only\.tar\.gz$")
for rel in releases:
    for asset in rel.get("assets") or []:
        name = asset.get("name") or ""
        if pat.search(name):
            print(asset["browser_download_url"])
            raise SystemExit(0)
raise SystemExit("no matching python-build-standalone asset")
' "$TMP/pbs-releases.json")"
echo "    $PY_URL"
curl -fL --retry 3 -o "$TMP/python.tgz" "$PY_URL"
rm -rf "$OUT/python"
mkdir -p "$OUT/python"
tar -xzf "$TMP/python.tgz" -C "$OUT/python" --strip-components 1
PYBIN="$OUT/python/bin/python3"
"$PYBIN" -V
"$PYBIN" -m ensurepip --upgrade >/dev/null
"$PYBIN" -m pip install --upgrade pip
"$PYBIN" -m pip install --upgrade mutagen
"$PYBIN" -c "import mutagen; print('mutagen', mutagen.version)"

echo "==> yt-dlp_macos"
curl -fL --retry 3 -o "$OUT/bin/yt-dlp" \
  "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos"
chmod +x "$OUT/bin/yt-dlp"
"$OUT/bin/yt-dlp" --version || true

echo "==> ffmpeg + ffprobe (Homebrew bottle, relocatable copy)"
if ! command -v brew >/dev/null; then
  echo "error: Homebrew required on the build machine to obtain ffmpeg (end users do not need brew)" >&2
  exit 1
fi
brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg

copy_tool_with_deps() {
  local src="$1"
  local name
  name="$(basename "$src")"
  local dest="$OUT/bin/$name"
  cp -f "$src" "$dest"
  chmod +x "$dest"

  # Recursively gather non-system dylibs and rewrite install names to @executable_path/../lib
  local queue=("$dest")
  local seen=()
  while ((${#queue[@]})); do
    local bin="${queue[0]}"
    queue=("${queue[@]:1}")
    while IFS= read -r dep; do
      [[ -z "$dep" ]] && continue
      case "$dep" in
        /System/*|/usr/lib/*|@*) continue ;;
      esac
      [[ -f "$dep" ]] || continue
      local base
      base="$(basename "$dep")"
      local libdest="$OUT/lib/$base"
      if [[ ! -f "$libdest" ]]; then
        cp -f "$dep" "$libdest"
        chmod 755 "$libdest"
        queue+=("$libdest")
      fi
      install_name_tool -change "$dep" "@executable_path/../lib/$base" "$bin" 2>/dev/null || true
      if [[ "$bin" == "$OUT/lib/"* ]]; then
        install_name_tool -id "@executable_path/../lib/$base" "$libdest" 2>/dev/null || true
      fi
    done < <(otool -L "$bin" 2>/dev/null | awk 'NR>1 {print $1}')
  done
  # Fix ids on all libs
  for lib in "$OUT/lib"/*.dylib; do
    [[ -f "$lib" ]] || continue
    install_name_tool -id "@executable_path/../lib/$(basename "$lib")" "$lib" 2>/dev/null || true
    while IFS= read -r dep; do
      case "$dep" in
        /System/*|/usr/lib/*|@*) continue ;;
      esac
      [[ -f "$OUT/lib/$(basename "$dep")" ]] || continue
      install_name_tool -change "$dep" "@executable_path/../lib/$(basename "$dep")" "$lib" 2>/dev/null || true
    done < <(otool -L "$lib" 2>/dev/null | awk 'NR>1 {print $1}')
  done
}

FFMPEG_SRC="$(brew --prefix ffmpeg)/bin/ffmpeg"
FFPROBE_SRC="$(brew --prefix ffmpeg)/bin/ffprobe"
# Some bottles put binaries in cellar paths referenced by brew --prefix
[[ -x "$FFMPEG_SRC" ]] || FFMPEG_SRC="$(command -v ffmpeg)"
[[ -x "$FFPROBE_SRC" ]] || FFPROBE_SRC="$(command -v ffprobe)"
copy_tool_with_deps "$FFMPEG_SRC"
copy_tool_with_deps "$FFPROBE_SRC"

# Rewrite ffmpeg/ffprobe to look in ../lib via rpath as a belt-and-suspenders measure
install_name_tool -add_rpath "@executable_path/../lib" "$OUT/bin/ffmpeg" 2>/dev/null || true
install_name_tool -add_rpath "@executable_path/../lib" "$OUT/bin/ffprobe" 2>/dev/null || true

echo "==> smoke"
"$OUT/bin/ffmpeg" -version | head -1
"$OUT/bin/ffprobe" -version | head -1
"$OUT/bin/yt-dlp" --version
"$PYBIN" -c "import mutagen, sys; print(sys.executable)"

# Record versions for the release notes
{
  echo "arch=$ARCH"
  echo -n "python="; "$PYBIN" -V 2>&1
  echo -n "yt-dlp="; "$OUT/bin/yt-dlp" --version
  echo -n "ffmpeg="; "$OUT/bin/ffmpeg" -version | head -1
  echo -n "mutagen="; "$PYBIN" -c "import mutagen; print(mutagen.version)"
} > "$OUT/VERSIONS.txt"
cat "$OUT/VERSIONS.txt"
echo "Runtime ready at $OUT"
