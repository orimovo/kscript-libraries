#!/usr/bin/env bash
# Runs one package test written in KScript.
#   bash tests/kscript/run.sh NAME KSCRIPT [ROOT]
set -euo pipefail
name=$1
# --exec refuses a link.
cli=$(readlink -f "$2")
root=${3:-$(cd "$(dirname "$0")/../.." && pwd)}
root=$(cd "$root" && pwd)
scratch=$(mktemp -d)
scratch=$(cd "$scratch" && pwd -P)
trap 'rm -rf "$scratch"' EXIT
here="$scratch/harness" work="$scratch/work"
app="$work/app"
mkdir -p "$here" "$app" "$work/bin" "$work/built" "$work/home"
tests="$root/tests/kscript"
# A project cannot depend on a package outside its folder.
cp "$tests"/{harness,native,"$name"}.kscript "$tests/kscript.json" "$here"
cp -R "$root/libraries/kscript-process" "$root/libraries/kscript-io" "$here"
cp "$tests/$name.json" "$work/data.json"

package() { cp -R "$root/libraries/$1" "$app/${2:-$1}"; }
example() { cp -R "$root/examples/$1/." "$app"; }
case $name in
  collection_helpers) package kscript-collections ;;
  mask | router | i18n) package "kscript-$name" ;;
  latex)
    example latex
    package kscript-latex
    cp "$root/tests/latex.test.kscript" "$app/formulas.test.kscript" ;;
  debug) package kscript-debug debug ;;
  calendar) example calendar; package kscript-calendar ;;
  codecs) example codecs; package kscript-csv; package kscript-query ;;
  *) echo "Unknown test $name" >&2; exit 2 ;;
esac

for script in "$name" native; do
  "$cli" lock "$here/$script.kscript" > "$scratch/lock.json" || { cat "$scratch/lock.json" >&2; exit 3; }
done
"$cli" "$here/$name.kscript" "$work" --read "$work" --edit "$work" --exec "kscript=$cli"
programs=()
for program in "$work"/bin/*; do programs+=(--exec "$(basename "$program")=$program"); done
"$cli" "$here/native.kscript" --read "$work" "${programs[@]}"
