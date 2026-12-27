#!/usr/bin/env bash
# Runs the two halves. `kscript` must be a real path: --exec refuses a link.
#   bash tests/kscript/graph.sh KSCRIPT [ROOT]
set -euo pipefail
cli=$(readlink -f "$1")
root=${2:-$(cd "$(dirname "$0")/../.." && pwd)}
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
# A project cannot depend on a package outside its folder, so the harness is copied beside its two.
here="$scratch/harness"
mkdir "$here" "$scratch/work"
cp -R "$root"/tests/kscript/*.kscript "$root/tests/kscript/kscript.json" "$root/libraries/kscript-process" "$root/libraries/kscript-io" "$here"
"$cli" lock "$here/graph_check.kscript" > /dev/null
"$cli" lock "$here/graph_native.kscript" > /dev/null
work="$scratch/work"
"$cli" "$here/graph_check.kscript" "$work" --read "$root/libraries/kscript-graph" --edit "$work" --exec "kscript=$cli"
"$cli" "$here/graph_native.kscript" --exec "valid=$work/valid" --exec "mixed=$work/mixed" --exec "cycle=$work/cycle"
