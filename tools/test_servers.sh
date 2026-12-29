#!/usr/bin/env bash
# Typed models and migrations on MariaDB and MySQL, each script on an empty
# database: tools/test_servers.sh KSCRIPT SERVICES [first|second]. KSCRIPT_TEST_MYSQL names a
# MariaDB on port 3306 and KSCRIPT_TEST_MYSQL84 a MySQL on port 3307, both with
# the root password `disposable`. Whatever is in their database `app` is dropped.
set -euo pipefail
cli=$1
service=$2
part=${3-all}
case "$part" in
  all|first|second) ;;
  *) echo "Expected first, second or all" >&2; exit 2 ;;
esac
mariadb=${KSCRIPT_TEST_MYSQL:-}
mysql84=${KSCRIPT_TEST_MYSQL84:-}
# With neither, nothing would run, and nothing would say so.
[[ -n "$mariadb$mysql84" ]] || { echo "No server to test on" >&2; exit 2; }
check_server() {
  local name=$1 port=$2 url=$3 script file option entry
  local -a scripts
  scripts=(tests/claim_race.py tests/migration.py tests/storage.py)
  for entry in atomic checked claim compared dates email everyday fake fields hashed hooks keys many model native queries relations search shared stamps steps tables targets uuid where worked; do
    scripts+=("tests/storage.py --entry storage-$entry.test.kscript")
  done
  # Both disposable servers take the same slice. The query test in the
  # second slice costs roughly as much as ten of the shorter scripts.
  local split=18
  case "$part" in
    first) scripts=("${scripts[@]:0:split}") ;;
    second) scripts=("${scripts[@]:split}") ;;
  esac
  for script in "${scripts[@]}"; do
    MYSQL_PWD=disposable mysql -h 127.0.0.1 -P "$port" -u root -e 'DROP DATABASE IF EXISTS app; CREATE DATABASE app'
    read -r file option entry <<< "$script"
    echo "$name: $script" >&2
    KSCRIPT_TEST_POSTGRES='' KSCRIPT_TEST_MYSQL="$url" python3 -B "$file" "$cli" "$service" ${option:+"$option" "$entry"}
  done
}

# Keep each server's reset and script in order. Only the two distinct local
# endpoints provisioned by CI can overlap. Preserve single-server runs.
if [[ "$mariadb" == *@127.0.0.1:3306/app && "$mysql84" == *@127.0.0.1:3307/app ]]; then
  check_server MariaDB 3306 "$mariadb" &
  maria_pid=$!
  check_server MySQL 3307 "$mysql84" &
  mysql_pid=$!
  status=0
  wait "$maria_pid" || status=$?
  wait "$mysql_pid" || status=$?
  exit "$status"
fi
if [[ -n "$mariadb" ]]; then check_server MariaDB 3306 "$mariadb"; fi
if [[ -n "$mysql84" ]]; then check_server MySQL 3307 "$mysql84"; fi
