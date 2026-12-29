# Keep list selection local to this shell. Nested test scripts run their own lists.
export -n KSCRIPT_SERVICE_LIST KSCRIPT_SERVICE_SELECTION KSCRIPT_SERVICE_TIMINGS
# test_packages.sh and test_services.sh source this. Every `python3` and `python`
# of a list goes through it: each test is named with its time. A list ends with
# `list_slowest`, which names the ten slowest.
#
# With KSCRIPT_TEST_CARRY_ON set, a failed test does not end the list, and
# `list_slowest` names the failed ones and fails. other-kscript.yml sets it, to
# see every fault and not only the first.
#
# Empty runs all. Numbered workers use measured times. Keep the named groups
# for kscript-lang and for running an individual group locally.
list_deaths="tests/worker_deaths.py tests/ai_slow.py"
list_generators="tests/database_command.py tests/make_files.py tests/new_projects.py"
# The two image tests share the Meilisearch download.
list_queues="tests/queue_insight.py tests/queue_ops.py tests/schedule.py tests/shared_state.py tests/worker_command.py tests/workers.py tests/real_images.py tests/search_server.py"
# Language compatibility uses three parts and records the original serial list.
if [[ -n "${ECOSYSTEM_OUTPUT:-}" ]]; then
  list_generators=""
  list_deaths+=" tests/make_files.py tests/client_waits.py"
  list_queues+=" tests/new_projects.py"
else
  list_deaths+=" tests/portable.py tests/client_web.py"
  list_queues+=" tests/client_waits.py tests/readme_examples.py"
fi
# Seconds after which a test is a warning in the run.
list_slow=120
list_times=""
list_skipped=0
# A file, so that a test that failed in a subshell counts too.
list_failed=""
if [[ -n "${KSCRIPT_TEST_CARRY_ON:-}" ]]; then list_failed=$(mktemp); fi

list_plan=""
case "${KSCRIPT_TEST_PART:-}" in
  [1-9] | 1[0-2]) list_plan=$(bash tools/kscript_tool.sh service_parts "$(cat tools/service_times.txt)" --serverSeconds 70) ;;
  "" | deaths | generators | queues | rest) ;;
  *) echo "KSCRIPT_TEST_PART is 1-12, deaths, generators, queues or rest, not ${KSCRIPT_TEST_PART}" >&2; exit 2 ;;
esac

# kscript-lang's tools/ecosystem.py has a `python3` of its own. It stays in use.
if [[ "$(type -t python3)" == function ]]; then
  eval "list_$(declare -f python3)"
elif [[ "${RUNNER_OS:-}" == Windows ]]; then
  list_python3() { command python "$@"; }
else
  list_python3() { command python3 "$@"; }
fi

# Whether this run makes the test with these words. Runs nothing.
list_selects() {
  local list_ask=1
  list_python "$@"
}

list_python() {
  local arg name="" part=rest begun=$SECONDS code=0 word=pass took
  # What a test that this run leaves out answers.
  local left=0
  [[ -z "${list_ask:-}" ]] || left=1
  for arg in "$@"; do
    case "$arg" in
      -c) list_python3 "$@"; return ;;
      tests/redis_server.py) ;;
      *.py | --* | *.kscript)
        name="${name:+$name }$arg"
        case " $list_deaths " in *" $arg "*) part=deaths ;; esac
        case " $list_generators " in *" $arg "*) part=generators ;; esac
        case " $list_queues " in *" $arg "*) part=queues ;; esac ;;
    esac
  done
  # Use the same command names for discovery, selection and success receipts.
  if [[ -n "${KSCRIPT_SERVICE_LIST:-}" ]]; then
    [[ -n "${list_ask:-}" || "$name" == tools/* ]] || printf '%s\n' "$name" >> "$KSCRIPT_SERVICE_LIST"
    return $left
  fi
  if [[ -n "${KSCRIPT_SERVICE_SELECTION:-}" && "$name" != tools/* ]]; then
    grep -Fxq -- "$name" "$KSCRIPT_SERVICE_SELECTION" || return $left
  fi
  if [[ -n "$list_plan" ]]; then
    # Match the complete invocation, including the entry of a storage test.
    # New or renamed checks always run, even before a timing is available.
    local worker check
    part=1
    while read -r worker check; do
      if [[ "$check" == "$name" ]]; then part=$worker; break; fi
    done <<< "$list_plan"
  fi
  # What a list builds with its own tools, every part needs.
  if [[ -n "${KSCRIPT_TEST_PART:-}" && "$name" != tools/* && "$part" != "$KSCRIPT_TEST_PART" ]]; then
    [[ -n "${list_ask:-}" ]] || list_skipped=$((list_skipped + 1))
    return $left
  fi
  [[ -z "${list_ask:-}" ]] || return 0
  list_python3 "$@" || code=$?
  took=$((SECONDS - begun))
  [[ $code == 0 ]] || word=fail
  if [[ $code == 0 && -n "${KSCRIPT_SERVICE_TIMINGS:-}" && "$name" != tools/* ]]; then
    printf '%s\t%s\n' "$took" "$name" >> "$KSCRIPT_SERVICE_TIMINGS"
  fi
  list_times+="$took s  $name"$'\n'
  # To stderr: what a test prints is read by the caller of the list.
  echo "$word  $took s  $name" >&2
  if ((took > list_slow)); then
    echo "::warning title=Slow test::$name took $took s" >&2
  fi
  if [[ $code != 0 && -n "$list_failed" ]]; then
    echo "$name" >> "$list_failed"
    return 0
  fi
  return $code
}
python3() { list_python "$@"; }
python() { list_python "$@"; }

# Both callbacks receive the same arguments. Join even after a failure and
# include the time of the background check in the parent's report.
list_together() {
  local first=$1 second=$2 note pid failed=0 built=0
  shift 2
  note=$(mktemp)
  (
    previous=$list_times
    "$second" "$@" || exit $?
    printf '%s' "${list_times#"$previous"}" > "$note"
  ) & pid=$!
  "$first" "$@" || failed=$?
  wait "$pid" || built=$?
  list_times+=$(< "$note")$'\n'
  rm -f "$note"
  if ((failed)); then return "$failed"; fi
  return "$built"
}

list_group() {
  local cli=$1 test
  shift 2
  for test in "$@"; do list_python -B "$test" "$cli" || return $?; done
}

list_build() { list_python -B "$2" "$1"; }

# The ecosystem wrapper reads earlier results before each check, so keep its order.
list_packages() {
  if [[ -n "${ECOSYSTEM_OUTPUT:-}${KSCRIPT_TEST_PART:-}" ]]; then
    list_group "$@"
    list_build "$@"
  else
    list_together list_group list_build "$@"
  fi
}

# No trap on EXIT: with one, the bash 3.2 of macOS ends a list that it cannot
# finish, such as at an unset variable, with success.
list_slowest() {
  if [[ -n "$list_times" ]]; then
    [[ $list_skipped == 0 ]] || echo "Left to the other parts: $list_skipped tests" >&2
    echo "The slowest tests:" >&2
    printf '%s' "$list_times" | sort -rn | sed -n '1,10p' >&2
  elif [[ -n "${KSCRIPT_TEST_PART:-}" ]]; then
    echo "The part $KSCRIPT_TEST_PART ran no test." >&2
    return 1
  fi
  [[ -n "$list_failed" && -s "$list_failed" ]] || return 0
  echo "Failed tests:" >&2
  cat "$list_failed" >&2
  return 1
}
