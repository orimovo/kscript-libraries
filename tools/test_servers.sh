#!/usr/bin/env bash
# Typed models and migrations on MariaDB and MySQL, each script on an empty
# database: tools/test_servers.sh KSCRIPT SERVICES. KSCRIPT_TEST_MYSQL names a
# MariaDB on port 3306 and KSCRIPT_TEST_MYSQL84 a MySQL on port 3307, both with
# the root password `disposable`. Whatever is in their database `app` is dropped.
set -euo pipefail
cli=$1
service=$2
mariadb=${KSCRIPT_TEST_MYSQL:-}
mysql84=${KSCRIPT_TEST_MYSQL84:-}
# With neither, nothing would run, and nothing would say so.
[[ -n "$mariadb$mysql84" ]] || { echo "No server to test on" >&2; exit 2; }
for server in "MariaDB 3306 $mariadb" "MySQL 3307 $mysql84"; do
  read -r name port url <<< "$server"
  [[ -n "$url" ]] || continue
  scripts=(tests/claim_race.py tests/migration.py tests/storage.py)
  for entry in atomic checked claim compared dates email everyday fake fields hashed hooks many model native queries relations search stamps tables targets where; do
    scripts+=("tests/storage.py --entry storage-$entry.test.kscript")
  done
  for script in "${scripts[@]}"; do
    MYSQL_PWD=disposable mysql -h 127.0.0.1 -P "$port" -u root -e 'DROP DATABASE IF EXISTS app; CREATE DATABASE app'
    read -r file option entry <<< "$script"
    echo "$name: $script" >&2
    KSCRIPT_TEST_POSTGRES='' KSCRIPT_TEST_MYSQL="$url" python3 -B "$file" "$cli" "$service" ${option:+"$option" "$entry"}
  done
done
