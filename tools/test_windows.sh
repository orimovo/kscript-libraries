#!/usr/bin/env bash
# Real windows and a packaged app, with the window program of this run and the
# compiler in toolchain/. Needs RUNNER_OS. The windows close by themselves.
# CI can install display packages with --prepare before --prebuilt --prepared.
#   bash tools/test_windows.sh linux-x64
# Intel CI uses --build-only and --prebuilt on separate runners.
set -euo pipefail
runner=(python3)
ext=""
# With KSCRIPT_TEST_CARRY_ON set, a failed test does not stop the ones after it,
# and the script fails at its end.
failed=0
check() {
  "$@" || {
    local code=$?
    [[ -n "${KSCRIPT_TEST_CARRY_ON:-}" ]] || exit "$code"
    failed=$code
    echo "Failed: $*" >&2
  }
}
build_host() {
  cargo build --locked --features host,fast-build,lsp --bin kscript --manifest-path toolchain/Cargo.toml
}
if [[ "${2:-}" == --build-only ]]; then
  build_host
  if [[ ${CARGO_BUILD_TARGET:-} == x86_64-apple-darwin ]]; then
    mkdir -p toolchain/target/debug
    cp "toolchain/target/$CARGO_BUILD_TARGET/debug/kscript" toolchain/target/debug/
  fi
  exit 0
fi
msys=/c/msys64
if [[ "$RUNNER_OS" == Windows ]]; then
  case "$1" in
    *-arm64) place=clangarm64; package=mingw-w64-clang-aarch64-mesa ;;
    *) place=ucrt64; package=mingw-w64-ucrt-x86_64-mesa ;;
  esac
fi
install_mesa() {
  "$msys/usr/bin/pacman.exe" -Sy --noconfirm --needed "$package"
}
case "$RUNNER_OS" in
  Linux)
    if [[ ${3:-} != --prepared ]]; then
      sudo apt-get update -qq
      sudo apt-get install -qq -y --no-install-recommends desktop-file-utils libegl1 libgl1 libgl1-mesa-dri libglib2.0-bin \
        libxcursor1 libxi6 libxkbcommon-x11-0 xauth xclip xdotool xvfb
    fi
    # Without -noreset the screen starts again when its last window closes, and
    # refuses a program that starts in that moment.
    runner=(xvfb-run -a -s "-screen 0 1280x1024x24 -noreset" python3)
    ;;
  Windows)
    runner=(python)
    ext=.exe
    if [[ ${2:-} == --prepare ]]; then install_mesa; fi
    ;;
esac
if [[ ${2:-} == --prepare ]]; then exit 0; fi
export PYTHONUTF8=1
cli="toolchain/target/debug/kscript$ext"
if [[ "${2:-}" == --prebuilt ]]; then
  chmod +x "$cli"
else
  build_host
fi
window="target-artifacts/kscript-desktop-$1$ext"
# Artifacts and copies can lose it.
chmod +x "$window"
# Which files of a project an app takes. No window opens, so it needs no OpenGL.
files_pid=""
if [[ "${2:-}" == --prebuilt && ( "$RUNNER_OS" == macOS || "$RUNNER_OS" == Linux ||
      ( "$RUNNER_OS" == Windows && -x "$msys/usr/bin/pacman.exe" ) ) ]]; then
  # This suite has a private KSCRIPT_HOME and opens no windows. Keep the
  # actual windows in sequence so they never compete for focus.
  files_runner=("${runner[@]}")
  if [[ "$RUNNER_OS" == Linux ]]; then
    # A separate display avoids a startup race with the foreground Xvfb.
    files_runner=(xvfb-run -a -n 170 -s "-screen 0 1280x1024x24 -noreset" python3)
  fi
  "${files_runner[@]}" -B tests/app_files.py "$cli" "$window" toolchain &
  files_pid=$!
  # Also reap it if a foreground command fails under set -e.
  trap 'wait "$files_pid" || true' EXIT
else
  check "${runner[@]}" -B tests/app_files.py "$cli" "$window" toolchain
fi
# These computers have no graphics card, and Windows itself only OpenGL 1.1.
# MSYS2, which the runner brings, has Mesa, which draws without a card.
if [[ "$RUNNER_OS" == Windows ]]; then
  if [[ ! -x "$msys/usr/bin/pacman.exe" ]]; then
    if [[ ${3:-} == --prepared ]]; then
      echo "Missing MSYS2 after display preparation" >&2
      exit 1
    fi
    echo "::warning::No window was opened: this computer has no OpenGL 2 and no MSYS2 to get it from"
    exit "$failed"
  fi
  if [[ ${3:-} != --prepared ]]; then install_mesa; fi
  # The window program is started without a PATH, so all of it stands beside it.
  gl="$PWD/target/gl"
  mkdir -p "$gl"
  cp "$msys/$place/bin/"*.dll "$window" "$gl/"
  # Mesa tries Direct3D 12 first, and that driver ends the program without a
  # card. kscript passes on no driver name, so a library without that interface
  # stands in its place, and Mesa draws by itself. A packaged app reads the name.
  cp /c/Windows/System32/version.dll "$gl/d3d12.dll"
  export GALLIUM_DRIVER=llvmpipe
  window="$gl/${window##*/}"
  KSCRIPT_TEST_GL="$(cygpath -w "$gl")"
  export KSCRIPT_TEST_GL
fi
check "${runner[@]}" -B tests/window_program.py "$cli" "$window"
check "${runner[@]}" -B tests/app_program.py "$cli" "$window" --shell
# The stand-in and the packages of the editor need a Unix shell.
if [[ "$RUNNER_OS" != Windows ]]; then
  python3 -B tools/builds.py ide --output target/builds/library-ide
  python3 -B tools/catalog.py --editor target/builds/library-ide/kscript-ide.vsix --output target/catalog \
    --compiler "$(python3 -c 'import tomllib; print(tomllib.load(open("toolchain/Cargo.toml","rb"))["package"]["version"])')"
  export KSCRIPT_CATALOG="$PWD/target/catalog/kscript-libraries-v1.json"
  check python3 -B tests/desktop_editor.py "$cli"
fi
check "${runner[@]}" -B tests/desktop_samples.py "$cli" "$window"
if [[ -n "$files_pid" ]]; then
  trap - EXIT
  check wait "$files_pid"
fi
exit "$failed"
