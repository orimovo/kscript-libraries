#!/usr/bin/env bash
# A published Linux program asks for no newer C library than Debian 12 has, and
# it starts there. The C code of the services has its stack protector. Each is named kscript-TOOL-linux-CHIP.
#   bash tools/debian12_check.sh target-artifacts/kscript-services-linux-x64
set -euo pipefail
most=2.36
image=debian:12@sha256:b67460dbc208490b4a9bc304fbf64bdbba683ac535343686e2fe5639eeffd9e6
status=0
for program in "$@"; do
  needs=$(readelf -V "$program" | grep -o 'GLIBC_[0-9][0-9.]*' | cut -d_ -f2 | sort -Vu | tail -n 1)
  echo "$program asks for GLIBC $needs"
  if [[ "$(printf '%s\n' "$needs" "$most" | sort -V | tail -n 1)" != "$most" ]]; then
    echo "::error::$program needs GLIBC $needs, and Debian 12 has $most"
    status=1
  fi
  # Ubuntu's compiler hardens C code by itself, Debian's only when asked to.
  if [[ "$(basename "$program")" == kscript-services-* &&
        "$(readelf --dyn-syms -W "$program")" != *__stack_chk_fail* ]]; then
    echo "::error::$program has no __stack_chk_fail: its C code was built without the stack protector"
    status=1
  fi
  # Each ends with 0 on its own, without a network, a display or a server.
  case "$(basename "$program")" in
    kscript-services-*) start='echo "{}" > kscript-services.json && ./program check' ;;
    kscript-registry-*) start='./program --help' ;;
    kscript-desktop-*) start='KSCRIPT_STDIN=frames ./program' ;;
    *) echo "::error::Nothing here says how to start $program"; exit 1 ;;
  esac
  if docker run --rm --network none --volume "$(realpath "$program"):/program:ro" "$image" \
      sh -c "umask 077 && cd /tmp && cp /program program && chmod 700 program && $start < /dev/null"; then
    echo "$program starts on Debian 12"
  else
    echo "::error::$program does not start on Debian 12"
    status=1
  fi
done
exit "$status"
