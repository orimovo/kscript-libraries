#!/usr/bin/env bash
# Real windows and a packaged app, with the window program of this run and the
# compiler in toolchain/. Needs RUNNER_OS. The windows close by themselves.
# Nothing is installed.
#   bash tools/test_windows.sh linux-x64
set -euo pipefail
runner=(python3)
ext=""
case "$RUNNER_OS" in
  Linux)
    sudo apt-get update -qq
    sudo apt-get install -qq -y --no-install-recommends desktop-file-utils libegl1 libgl1 libgl1-mesa-dri libglib2.0-bin \
      libxcursor1 libxi6 libxkbcommon-x11-0 xauth xclip xdotool xvfb
    runner=(xvfb-run -a python3)
    ;;
  Windows) runner=(python); ext=.exe ;;
esac
export PYTHONUTF8=1
cargo build --locked --features host,fast-build,lsp --bin kscript --manifest-path toolchain/Cargo.toml
cli="toolchain/target/debug/kscript$ext"
window="target-artifacts/kscript-desktop-$1$ext"
# Artifacts and copies can lose it.
chmod +x "$window"
"${runner[@]}" -B tests/window_program.py "$cli" "$window"
"${runner[@]}" -B tests/app_program.py "$cli" "$window" --shell
# The stand-in and the packages of the editor need a Unix shell.
if [[ "$RUNNER_OS" != Windows ]]; then
  python3 -B tools/builds.py ide --output target/builds/library-ide
  python3 -B tools/catalog.py --editor target/builds/library-ide/kscript-ide.vsix --output target/catalog \
    --compiler "$(python3 -c 'import tomllib; print(tomllib.load(open("toolchain/Cargo.toml","rb"))["package"]["version"])')"
  export KSCRIPT_CATALOG="$PWD/target/catalog/kscript-libraries-v1.json"
  python3 -B tests/desktop_editor.py "$cli"
fi
"${runner[@]}" -B tests/desktop_samples.py "$cli" "$window"
