#!/usr/bin/env bash
# The packaged service and applications that use it, with a private PostgreSQL
# socket. Linux only. Needs KSCRIPT_CATALOG, and COMPILER_VERSION with
# STABLE_EDITOR=true. libraries.yml and branch.yml run it.
#   bash tools/test_services.sh toolchain/target/release/kscript SERVICE
set -euo pipefail
source tools/test_list.sh
cli=$1
service=$2
# A MariaDB and a MySQL that one part has beside it. Only the runs at the end
# use them, so that no other test shares their databases.
mysql=${KSCRIPT_TEST_MYSQL:-}
mysql84=${KSCRIPT_TEST_MYSQL84:-}
unset KSCRIPT_TEST_MYSQL KSCRIPT_TEST_MYSQL84
if [[ -z "${KSCRIPT_SERVICE_LIST:-}" ]]; then
  chmod 700 "$service"
fi
if [[ "${STABLE_EDITOR:-}" == true ]]; then
  python3 -B tools/catalog.py --editor target/catalog/kscript-ide.vsix --compiler "$COMPILER_VERSION" --output target/test-catalog
  export KSCRIPT_CATALOG="$PWD/target/test-catalog/kscript-libraries-v1.json"
fi
# The part that runs the image tests fetches their images while the tests before
# them run.
pulls=
if { list_selects -B tests/real_images.py || list_selects -B tests/search_server.py --real; } && command -v docker > /dev/null; then
  command python3 -B tools/pull_images.py & pulls=$!
fi
python3 -B tests/provider_dispatch.py "$cli"
python3 -B libraries/kscript-run/tests/plans.py "$cli"
python3 -B libraries/kscript-convert/tests/check.py "$cli"
for package in server systemd; do
  python3 -B "providers/kscript-$package/tests/check.py" "$cli" --native
done
python3 -B providers/kscript-server/tests/stack.py "$cli"
# Fetches the images. Only this shows that each starts without root and with a read-only disk.
# A fault there still lets the other tests run, and ends the script red.
images=0
if [[ -n "${pulls:-}" ]]; then
  wait "$pulls" || echo "::warning title=Images not fetched ahead::The tests fetch what is missing" >&2
fi
if [[ -n "${KSCRIPT_SERVICE_LIST:-}" ]] || command -v docker > /dev/null; then
  python3 -B tests/real_images.py "$cli" "$service" || images=$?
else
  echo "::warning title=Skipped test::tests/real_images.py needs Docker" >&2
fi
python3 -B tests/deploy_steps.py "$cli"
python3 -B tests/destinations.py "$cli"
python3 -B providers/kscript-docs-site/tests/check.py "$cli"
python3 -B providers/kscript-static-site/tests/check.py "$cli"
for package in fly kubernetes backups; do
  python3 -B "providers/kscript-$package/tests/plans.py" "$cli"
done
for package in service-plan routes; do
  python3 -B "libraries/kscript-$package/tests/plans.py" "$cli"
done
python3 -B tests/adapter_integrity.py "$cli" "$KSCRIPT_CATALOG"
if [[ -n "${KSCRIPT_SERVICE_LIST:-}" ]]; then
  export KSCRIPT_TEST_POSTGRES=discovery
else
  pgbin="$(pg_config --bindir)"
  export PATH="$pgbin:$PATH"
  # A store call may take 5 s, and the disk of a shared runner can stop for longer
  # than that while a commit waits for it. The databases are thrown away, so they
  # live in memory, with the durability settings that every user has.
  memory="$(mktemp -d /dev/shm/kscript-test.XXXXXX)"
  export KSCRIPT_TEST_STORES="$memory"
  pgdir="$(mktemp -d -p "$memory")"
  initdb --auth-local=trust --auth-host=reject -D "$pgdir/data"
  pg_ctl -D "$pgdir/data" -o "-k $pgdir -h '' -c log_min_duration_statement=1000 -c log_lock_waits=on" -l "$pgdir/log" -w start
  finish() {
    code=$?
    pg_ctl -D "$pgdir/data" -m fast -w stop || true
    if [[ $code != 0 ]]; then
      echo "--- PostgreSQL: statements of 1 s and more, waits for locks and checkpoints"
      grep -E -A1 'duration:|still waiting|checkpoint|FATAL|PANIC' "$pgdir/log" | tail -n 100 | cut -c1-300 || true
    fi
    echo "Test databases in memory: $(du -sh "$memory" | cut -f1) on $(stat -f -c %T "$memory")"
    rm -rf "$memory"
    list_slowest || code=1
    exit "$code"
  }
  trap finish EXIT
  createdb -h "$pgdir" kscript_test
  socket=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1],safe=""))' "$pgdir")
  export KSCRIPT_TEST_POSTGRES="postgresql://$(id -un)@$socket/kscript_test?sslmode=disable"
fi
python3 -B tests/storage.py "$cli" "$service"
python3 -B tests/self_exports.py "$cli" "$service"
python3 -B tests/service_reads.py "$cli" "$service"
# Ubuntu's own package. The tests start a server of their own beside it.
[[ -n "${KSCRIPT_SERVICE_LIST:-}" ]] || command -v redis-server || { sudo apt-get update -q; sudo apt-get install -y --no-install-recommends redis-server; }
# With a Redis server of its own beside the file and PostgreSQL.
redis=(python3 -B tests/redis_server.py python3 -B)
python3 -B tests/redis.py "$cli" "$service"
for entry in relations many where targets everyday model tables plans atomic changes stamps queries fields checked search fake dates email hooks native compared hashed; do
  python3 -B tests/storage.py "$cli" "$service" --entry "storage-$entry.test.kscript"
done
python3 -B tests/storage.py "$cli" "$service" --entry storage-claim.test.kscript --nested-loops
python3 -B tests/claim_race.py "$cli" "$service"
"${redis[@]}" tests/atomic.py "$cli" "$service"
python3 -B tests/orm_queries.py "$cli" "$service"
# Meilisearch: a loopback stand-in, and with Docker the pinned image too.
if [[ -n "${KSCRIPT_SERVICE_LIST:-}" ]] || command -v docker > /dev/null; then
  python3 -B tests/search_server.py "$cli" "$service" --real
else
  echo "::warning title=Skipped test::the real image part of tests/search_server.py needs Docker" >&2
  python3 -B tests/search_server.py "$cli" "$service"
fi
python3 -B tests/form_asks.py "$cli" "$service"
python3 -B tests/migration.py "$cli" "$service"
python3 -B tests/database_command.py "$cli" "$service"
python3 -B tests/named_database.py "$cli" "$service"
python3 -B tests/named_model.py "$cli" "$service"
postgres=$KSCRIPT_TEST_POSTGRES
unset KSCRIPT_TEST_POSTGRES
# Each generator has a temporary home. Only make_files uses our PostgreSQL
# socket. new_projects starts a server of its own.
# CI shares the service checks out by their names, so a long script gives each of
# its parts a name. A plain run keeps them in one process, side by side.
in_parts() {
  local script=$1 part parts
  shift
  if [[ -n "${KSCRIPT_SERVICE_LIST:-}${KSCRIPT_SERVICE_SELECTION:-}" ]]; then
    parts=$(command python3 -B "$script" --list)
    for part in $parts; do
      "$@" "--only=$part" || return $?
    done
  else
    "$@"
  fi
}
make_files() { in_parts tests/make_files.py python3 -B tests/make_files.py "$cli" "$service" "$postgres"; }
new_projects() { in_parts tests/new_projects.py python3 -B tests/new_projects.py "$cli" "$service"; }
# The ecosystem recorder needs each check in its original order.
parallel_part() { [[ "${KSCRIPT_TEST_PART:-}" == "$1" && -z "${ECOSYSTEM_OUTPUT:-}" ]]; }
if parallel_part generators; then
  list_together make_files new_projects
else
  make_files
  new_projects
fi
python3 -B tests/identity.py "$cli" "$service"
python3 -B tests/crypto.py "$cli" "$service"
python3 -B tests/signed_links.py "$cli" "$service"
python3 -B tests/browser_auth.py "$cli" "$service"
python3 -B tests/accounts.py "$cli" "$service"
python3 -B tests/test_app.py "$cli" "$service"
python3 -B tests/sessions.py "$cli" "$service"
python3 -B tests/signed_in.py "$cli" "$service"
python3 -B tests/passkeys.py "$cli" "$service"
python3 -B tests/make_auth.py "$cli" "$service"
python3 -B tests/visits.py "$cli" "$service"
python3 -B tests/oidc.py "$cli" "$service"
python3 -B tests/oidc_provider.py "$cli" "$service"
python3 -B tests/oidc_provider_denied.py "$cli" "$service"
python3 -B tests/portable.py "$cli"
python3 -B tests/openapi.py "$cli" "$service"
python3 -B tests/client_files.py "$cli" "$service"
client_waits() { python3 -B tests/client_waits.py "$cli" "$service"; }
if ! parallel_part queues; then client_waits; fi
python3 -B tests/client_web.py "$cli" "$service"
python3 -B tests/report.py "$cli" "$service"
python3 -B tests/bucket.py "$cli" "$service"
python3 -B tests/mail.py "$cli" "$service"
python3 -B tests/mail_modes.py "$cli" "$service"
# The queued mail and room heartbeat checks have independent stores.
mail_smtp() { python3 -B tests/mail_smtp.py "$cli" "$service"; }
rooms() { python3 -B tests/rooms.py "$cli" "$service"; }
if parallel_part rest; then
  list_together mail_smtp rooms
else
  mail_smtp
fi
python3 -B tests/ai.py "$cli" "$service"
python3 -B tests/library_examples.py "$cli" "$service"
python3 -B tests/ai_slow.py "$cli" "$service"
python3 -B tests/ai_errors.py "$cli" "$service"
python3 -B tests/ai_config.py "$cli" "$service"
python3 -B tests/queue_ops.py "$cli" "$service"
python3 -B tests/queue_connections.py "$cli" "$service"
"${redis[@]}" tests/queue_insight.py "$cli" "$service" "$postgres"
in_parts tests/worker_deaths.py "${redis[@]}" tests/worker_deaths.py "$cli" "$service" "$postgres"
"${redis[@]}" tests/workers.py "$cli" "$service" "$postgres"
# Overlap the real waits with independent fixtures. Keep the two Redis
# launchers serial so they cannot choose the same unused port.
readme_examples() { python3 -B tests/readme_examples.py "$cli" "$service"; }
schedule() { "${redis[@]}" tests/schedule.py "$cli" "$service" "$postgres"; }
worker_command() { in_parts tests/worker_command.py "${redis[@]}" tests/worker_command.py "$cli" "$service" "$postgres"; }
if parallel_part queues; then
  list_together schedule readme_examples
  list_together worker_command client_waits
else
  schedule
  worker_command
fi
"${redis[@]}" tests/shared_state.py "$cli" "$service" "$postgres"
if ! parallel_part rest; then rooms; fi
python3 -B tests/job_blocks.py "$cli" "$service"
python3 -B tests/events.py "$cli" "$service"
python3 -B tests/view_render.py "$cli"
python3 -B tests/view_page.py "$cli"
python3 -B tests/webstack.py "$cli" "$service"
python3 -B tests/application.py "$cli" "$service"
python3 -B tests/fullstack.py "$cli" "$service"
python3 -B tests/issues_web.py "$cli" "$service"
python3 -B tests/board.py "$cli" "$service"
if ! parallel_part queues; then readme_examples; fi
python3 -B tests/delivery.py "$cli" "$service"
python3 -B tests/window.py "$cli" "$service"
if [[ -n "${mysql:-}${mysql84:-}" ]]; then
  KSCRIPT_TEST_MYSQL="${mysql:-}" KSCRIPT_TEST_MYSQL84="${mysql84:-}" command bash tools/test_servers.sh "$cli" "$service" "${KSCRIPT_TEST_SERVERS:-all}"
fi
exit "$images"
