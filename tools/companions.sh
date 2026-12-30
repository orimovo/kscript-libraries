#!/usr/bin/env bash
# Compile and test the optional native tools. Needs PLATFORM and RUNNER_OS.
set -euo pipefail
# A warning stops the build and the tests.
export RUSTFLAGS="-D warnings"
ext=""
if [[ "$RUNNER_OS" == Windows ]]; then ext=.exe; fi
# Linux x64 can ship the Debian binaries to the service tests while
# Ubuntu runs its own release-profile tests in a separate job. Intel macOS
# runs its tests natively and can cross-build the tools on Apple Silicon.
case ${1:-all} in
  all|build|test) ;;
  *) exit 2 ;;
esac
if [[ ${1:-all} != test ]]; then
  mkdir target-artifacts
  for tool in services registry; do
    if [[ ${NATIVE_MODE:-} == restored ]]; then
      cp "prebuilt-native/kscript-$tool-$PLATFORM$ext" target-artifacts/
      continue
    fi
    manifest="$tool/Cargo.toml"
    build=(cargo build --locked --release --manifest-path "$manifest")
    # rust-cache cleans each workspace using just its own dependencies.
    # Keep these paths in step with the workspaces in both workflows.
    native="target/$tool"
    built="$native"
    if [[ "$RUNNER_OS" == Linux ]]; then
      # The runner's C library is newer than that of many computers. A folder of
      # its own, so that nothing the runner linked, or a cache kept, goes out.
      built=target/debian12
      toolchain="+$RUSTUP_TOOLCHAIN"
      RUSTUP_TOOLCHAIN='' bash tools/debian12.sh cargo "$toolchain" "${build[@]:1}" --target-dir "$built"
    else
      "${build[@]}" --target-dir "$native"
      if [[ -n ${CARGO_BUILD_TARGET:-} ]]; then built="$native/$CARGO_BUILD_TARGET"; fi
    fi
    cp "$built/release/kscript-$tool$ext" "target-artifacts/kscript-$tool-$PLATFORM$ext"
  done
  if [[ "$RUNNER_OS" == Linux && ${NATIVE_MODE:-} != save ]]; then
    bash tools/debian12_check.sh "target-artifacts/kscript-services-$PLATFORM" "target-artifacts/kscript-registry-$PLATFORM"
  fi
  if [[ "$PLATFORM" == linux-x64 && ${NATIVE_MODE:-} != save ]]; then
    python3 -B tests/registry.py "target-artifacts/kscript-registry-$PLATFORM"
    python3 -B tests/publish.py "target-artifacts/kscript-registry-$PLATFORM"
  fi
fi
if [[ ${1:-all} == build ]]; then exit 0; fi

for tool in services registry; do
  if [[ ${NATIVE_MODE:-} == save ]]; then
    py=python3; if [[ "$RUNNER_OS" == Windows ]]; then py=python; fi
    "$py" -B tools/pr_native.py compile-tests "$tool"
    continue
  fi
  run_tests() {
    if [[ ${NATIVE_MODE:-} == restored ]]; then
      # Cargo starts a binary's libtest harness in the package directory.
      (cd "$tool" && "../prebuilt-native/test-$tool$ext" "$@")
    else
      local tests=(cargo test --locked --release --manifest-path "$tool/Cargo.toml" --target-dir "target/$tool")
      if (( $# )); then tests+=(-- "$@"); fi
      "${tests[@]}"
    fi
  }
  isolated=""
  case "$PLATFORM/$tool" in
    # Measure password refusal on an idle Intel runner.
    macos-x64/services) isolated=identity::accounts_tests::the_wait_is_longer_than_the_slowest_hash_held_takes_here ;;
    # Keep all eight simultaneous writers, with unrelated tests off this runner during the race.
    windows-arm64/services) isolated=jobs::tests::a_key_stands_for_one_outstanding_job ;;
  esac
  if [[ -n "$isolated" ]]; then
    mkdir -p target
    run_tests --exact "$isolated" | tee target/isolated-test.log
    grep -Fq "test result: ok. 1 passed;" target/isolated-test.log
    run_tests --exact --skip "$isolated"
  else
    run_tests
  fi
done
if [[ "$PLATFORM" == linux-x64 && ${NATIVE_MODE:-} != save ]]; then
  mkdir -p target
  export CARGO_TARGET_DIR="$PWD/target/services"
  # Match Cargo's package cwd for the filtered runs, including when
  # redis_server.py invokes the command in its disposable environment.
  stores=(cargo test --locked --release --manifest-path services/Cargo.toml --)
  if [[ ${NATIVE_MODE:-} == restored ]]; then
    stores=(bash -c 'cd services && exec ../prebuilt-native/test-services "$@"' test-services)
  fi
  "${stores[@]}" --ignored --exact client::tls::https_certificate_validation | tee target/tls-test.log
  grep -F "test result: ok. 1 passed" target/tls-test.log
  "${stores[@]}" --ignored --exact storage::pg::tls::postgres_certificate_validation | tee target/pg-tls-test.log
  grep -F "test result: ok. 1 passed" target/pg-tls-test.log
  pgbin="$(pg_config --bindir)"
  pg="$(mktemp -d)"
  key=(-newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes)
  openssl req "${key[@]}" -x509 -days 1 -subj "/CN=Disposable CA" -keyout "$pg/ca.key" -out "$pg/ca.pem"
  openssl req "${key[@]}" -subj /CN=localhost -keyout "$pg/server.key" -out "$pg/server.csr"
  printf 'subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n' > "$pg/server.ext"
  openssl x509 -req -days 1 -in "$pg/server.csr" -CA "$pg/ca.pem" -CAkey "$pg/ca.key" \
    -CAcreateserial -extfile "$pg/server.ext" -out "$pg/server.pem"
  chmod 600 "$pg/ca.pem" "$pg/server.key"
  echo disposable > "$pg/password"
  "$pgbin/initdb" -U kscript --pwfile="$pg/password" --auth-local=trust --auth-host=scram-sha-256 -D "$pg/data"
  "$pgbin/pg_ctl" -D "$pg/data" -l "$pg/log" -w start -o "-k $pg -p 54329 -c max_connections=300 -c listen_addresses=localhost -c ssl=on -c ssl_cert_file=$pg/server.pem -c ssl_key_file=$pg/server.key"
  # A failed job shows what the server itself said, then stops it.
  trap 'if (( $? )); then echo "--- PostgreSQL log, last 200 lines ---"; tail -n 200 "$pg/log"; fi
        "$pgbin/pg_ctl" -D "$pg/data" -m fast -w stop' EXIT
  KSCRIPT_TEST_POSTGRES_TLS="postgresql://kscript:disposable@localhost:54329/postgres?sslmode=require" \
    KSCRIPT_TEST_POSTGRES_CA="$pg/ca.pem" \
    "${stores[@]}" --ignored --exact storage::pg::tls::real_postgres_over_tls | tee target/pg-real-test.log
  grep -F "test result: ok. 1 passed" target/pg-real-test.log
  KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/postgres" \
    "${stores[@]}" --ignored --exact storage::tests::postgres_writes_that_return_rows | tee target/pg-returning-test.log
  grep -F "test result: ok. 1 passed" target/pg-returning-test.log
  "$pgbin/createdb" -h "$pg" -p 54329 -U kscript casts
  KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/casts" \
    "${stores[@]}" --ignored --exact storage::tests::postgres_time_and_bytea_casts | tee target/pg-casts-test.log
  grep -F "test result: ok. 1 passed" target/pg-casts-test.log
  "$pgbin/createdb" -h "$pg" -p 54329 -U kscript readonly
  KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/readonly" \
    "${stores[@]}" --ignored --exact storage::tests::postgres_queries_cannot_write | tee target/pg-readonly-test.log
  grep -F "test result: ok. 1 passed" target/pg-readonly-test.log
  "$pgbin/createdb" -h "$pg" -p 54329 -U kscript marked
  KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/marked" \
    "${stores[@]}" --ignored --exact reads::postgres_marked_queries_cannot_write | tee target/pg-marked-test.log
  grep -F "test result: ok. 1 passed" target/pg-marked-test.log
  KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/postgres" \
    KSCRIPT_TEST_POSTGRES_TLS="postgresql://kscript:disposable@localhost:54329/postgres?sslmode=require" \
    KSCRIPT_TEST_POSTGRES_CA="$pg/ca.pem" \
    "${stores[@]}" --ignored --test-threads 1 cancel::postgres_cancel | tee target/pg-cancel-test.log
  grep -F "test result: ok. 2 passed" target/pg-cancel-test.log
  # One database for each, as they begin with an empty one.
  number=0
  for test in postgres_migrations_binds_and_rollback \
    atomic::postgres_one_transaction_over_many_requests atomic::postgres_two_that_decide_on_the_same_row \
    change::a_person_changes_the_tables_on_postgres \
    schema_objects::fresh_on_postgres_drops_the_views_that_a_migration_makes \
    schema_objects::postgres_takes_a_function_from_the_operator_only; do
    number=$((number + 1))
    "$pgbin/createdb" -h "$pg" -p 54329 -U kscript "storage$number"
    KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/storage$number" \
      "${stores[@]}" --ignored --exact "storage::tests::$test" | tee target/pg-storage-test.log
    grep -F "test result: ok. 1 passed" target/pg-storage-test.log
  done
  # Ubuntu's own package. The tests start a server of their own beside it.
  command -v redis-server || { sudo apt-get update -q; sudo apt-get install -y --no-install-recommends redis-server; }
  redis=(python3 -B tests/redis_server.py)
  "${stores[@]}" --ignored --exact redis::tests::redis_certificate_validation | tee target/redis-tls-test.log
  grep -F "test result: ok. 1 passed" target/redis-tls-test.log
  # The 50 ms lock must still be held on the second SET. Keep the original
  # deadline and exercise both transports without concurrent store tests.
  lock=redis::tests::values_counters_and_lists_keep_what_they_are_given
  redis_lock() {
    "${redis[@]}" "$@" "${stores[@]}" --exact "$lock" | tee target/redis-lock-test.log
    grep -Fq "test result: ok. 1 passed;" target/redis-lock-test.log
  }
  redis_lock
  redis_lock --tls
  redis_checks() {
    "${redis[@]}" "${stores[@]}" redis:: jobs:: shared:: --skip "$lock"
    "${redis[@]}" --tls "${stores[@]}" redis:: jobs:: shared:: --skip "$lock"
    # The identity tests again, with their sessions in Redis.
    KSCRIPT_TEST_SESSIONS=redis "${redis[@]}" "${stores[@]}" identity:: | tee target/redis-identity-test.log
    grep -F "test result: ok." target/redis-identity-test.log
  }

  postgres_checks() {
    # Accounts and sessions, each store of a test in a schema of its own.
    "$pgbin/createdb" -h "$pg" -p 54329 -U kscript identity
    KSCRIPT_TEST_IDENTITY="postgresql://kscript:disposable@127.0.0.1:54329/identity" \
      "${stores[@]}" identity:: | tee target/pg-identity-test.log
    grep -E 'test result: ok\. [1-9][0-9]* passed;' target/pg-identity-test.log
  }

  postgres_jobs() {
    # Keep both transports in order on their own database.
    "$pgbin/createdb" -h "$pg" -p 54329 -U kscript jobs
    KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@127.0.0.1:54329/jobs" \
      "${stores[@]}" jobs:: shared::
    KSCRIPT_TEST_POSTGRES="postgresql://kscript:disposable@localhost:54329/jobs?sslmode=require" \
      KSCRIPT_TEST_POSTGRES_CA="$pg/ca.pem" \
      "${stores[@]}" jobs:: shared::
  }

  oidc_checks() {
    # Every step-up case opens fresh stores under the same database-wide
    # citext lock. Keep these cases serial and away from the identity suite.
    # Libtest filters are substrings. A match in both runs in identity only.
    "$pgbin/createdb" -h "$pg" -p 54329 -U kscript oidc
    KSCRIPT_TEST_IDENTITY="postgresql://kscript:disposable@127.0.0.1:54329/oidc" \
      "${stores[@]}" oidc:: --skip identity:: --test-threads 1 | tee target/pg-oidc-test.log
    grep -E 'test result: ok\. [1-9][0-9]* passed;' target/pg-oidc-test.log
  }

  mysql_checks() {
    # The workflow runs a throwaway MariaDB beside the job. One test at a time,
    # as they share its database.
    if [[ -n "${KSCRIPT_TEST_MYSQL:-}" ]]; then
      "${stores[@]}" --ignored --test-threads 1 storage::mysql:: | tee target/mysql-test.log
      grep -F "test result: ok. 6 passed" target/mysql-test.log
    fi
  }

  # Five groups run at once, beside their servers, on a runner of four cores.
  # With a thread for each core in every group, a slow runner could not answer
  # within the time limits of the provider. So each group gets two threads.
  export RUST_TEST_THREADS=2

  # One worker per database. Reap every worker before stopping Postgres.
  postgres_checks &
  pg_pid=$!
  postgres_jobs &
  jobs_pid=$!
  oidc_checks &
  oidc_pid=$!
  redis_checks &
  redis_pid=$!
  mysql_checks &
  mysql_pid=$!
  status=0
  for pid in "$pg_pid" "$jobs_pid" "$oidc_pid" "$redis_pid" "$mysql_pid"; do
    wait "$pid" || status=$?
  done
  exit "$status"
fi
