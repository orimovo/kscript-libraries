#!/usr/bin/env bash
# Runs tools/NAME.kscript with the released KScript that is pinned here, by tag
# and by the SHA-256 of its archive. The archive is checked on every run.
#   bash tools/kscript_tool.sh NAME [WORD...]
set -euo pipefail

tag=v0.18.0
case "$(uname -s) $(uname -m)" in
  "Linux x86_64") system=linux-x64 sum=0cab53eeabd6cc950a833f716efbd793a9025acd86d788c34365ac0c20938005 ;;
  "Linux aarch64") system=linux-arm64 sum=f795bb23bf14d41b91696773f9a52e6d096193ad9c8cd3659ed5d73e81c630ab ;;
  "Darwin x86_64") system=macos-x64 sum=58d8d778657f7c24d102b329b4282ed18d20caa60d4a18df740417c4162c5b48 ;;
  "Darwin arm64") system=macos-arm64 sum=7b104ee265a0e02a93407f889d96ac83b6d4929c1b843b83bd7dfe4814126be6 ;;
  MINGW*x86_64 | MSYS*x86_64) system=windows-x64 sum=393ac3e076e27adc64077e4d71d10de17dd876d1c0956aee8bdd4958c7247ee1 ;;
  MINGW*aarch64 | MSYS*aarch64) system=windows-arm64 sum=f57b541330e13fd64dd189d34fa891d6aa64d2dbfd5c14e2ea54a7571de98526 ;;
  *) echo "No pinned KScript for $(uname -s) $(uname -m)" >&2; exit 2 ;;
esac

digest() {
  if command -v sha256sum > /dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1
}

name=$1
shift
tools=$(cd "$(dirname "$0")" && pwd)
cache=${KSCRIPT_TOOLS_CACHE:-$tools/../target/pinned-kscript}
mkdir -p "$cache"
archive="$cache/kscript-$tag-$system.zip"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
if [[ ! -f "$archive" ]]; then
  curl --proto '=https' --proto-redir '=https' -sSfL --retry 3 --retry-all-errors -o "$work/download.zip" \
    "https://github.com/orimovo/kscript-lang/releases/download/$tag/kscript-$system-prod.zip"
  # Renamed into place, so another run never reads half a file.
  cp "$work/download.zip" "$archive.$$"
  mv -f "$archive.$$" "$archive"
fi
cp "$archive" "$work/kscript.zip"
if [[ "$(digest "$work/kscript.zip")" != "$sum" ]]; then
  rm -f "$archive"
  echo "The KScript archive is not the pinned one: $system $tag" >&2
  exit 1
fi
mkdir "$work/bin"
if command -v unzip > /dev/null; then
  unzip -q "$work/kscript.zip" -d "$work/bin"
else
  # Some Windows shells have no unzip. The tar of Windows reads a ZIP.
  (cd "$work/bin" && "${SYSTEMROOT:-C:/Windows}/System32/tar.exe" -xf ../kscript.zip)
fi
cli="$work/bin/kscript"
if [[ -f "$cli.exe" ]]; then cli="$cli.exe"; fi
chmod +x "$cli"

# The words are data. Git Bash must not rewrite one that looks like a path.
cd "$tools"
MSYS2_ARG_CONV_EXCL='*' "$cli" "$name.kscript" "$@"
