# test_packages.sh and test_services.sh source this. Every `python3` and `python`
# of a list goes through it: each test is named with its time, and the list ends
# with the ten slowest.
#
# KSCRIPT_TEST_PART is one part of a list, so that CI can run the parts side by
# side, here and in kscript-lang. Empty runs all. `rest` has every test that is
# not named below, also a new one.
list_deaths="tests/worker_deaths.py"
list_queues="tests/queue_insight.py tests/queue_ops.py tests/schedule.py tests/shared_state.py tests/worker_command.py tests/workers.py"
# Seconds after which a test is a warning in the run.
list_slow=120
list_times=""

case "${KSCRIPT_TEST_PART:-}" in
  "" | deaths | queues | rest) ;;
  *) echo "KSCRIPT_TEST_PART is deaths, queues or rest, not ${KSCRIPT_TEST_PART}" >&2; exit 2 ;;
esac

# kscript-lang's tools/ecosystem.py has a `python3` of its own. It stays in use.
if [[ "$(type -t python3)" == function ]]; then
  eval "list_$(declare -f python3)"
elif [[ "${RUNNER_OS:-}" == Windows ]]; then
  list_python3() { command python "$@"; }
else
  list_python3() { command python3 "$@"; }
fi

list_python() {
  local arg name="" part=rest begun=$SECONDS code=0 word=pass took
  for arg in "$@"; do
    case "$arg" in
      -c) list_python3 "$@"; return ;;
      tests/redis_server.py) ;;
      *.py | --* | *.kscript)
        name="${name:+$name }$arg"
        case " $list_deaths " in *" $arg "*) part=deaths ;; esac
        case " $list_queues " in *" $arg "*) part=queues ;; esac ;;
    esac
  done
  # What a list builds with its own tools, every part needs.
  if [[ -n "${KSCRIPT_TEST_PART:-}" && "$name" != tools/* && "$part" != "$KSCRIPT_TEST_PART" ]]; then
    return 0
  fi
  list_python3 "$@" || code=$?
  took=$((SECONDS - begun))
  [[ $code == 0 ]] || word=fail
  list_times+="$took s  $name"$'\n'
  # To stderr: what a test prints is read by the caller of the list.
  echo "$word  $took s  $name" >&2
  if ((took > list_slow)); then
    echo "::warning title=Slow test::$name took $took s" >&2
  fi
  return $code
}
python3() { list_python "$@"; }
python() { list_python "$@"; }

list_slowest() {
  [[ -n "$list_times" ]] || return 0
  echo "The slowest tests:" >&2
  printf '%s' "$list_times" | sort -rn | sed -n '1,10p' >&2
}
trap list_slowest EXIT
