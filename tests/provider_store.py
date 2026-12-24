"""The queue or shared state of a test, kept in a private SQLite file or in a disposable PostgreSQL database."""

from contextlib import closing
import csv
import io
import json
import shutil
import sqlite3
import subprocess
import uuid


class Store:
    """`place` is a folder for the file, or the address of a PostgreSQL database."""

    def __init__(self, place, kind="jobs"):
        self.kind = kind
        self.name = "t" + uuid.uuid4().hex[:12]
        self.url = place if isinstance(place, str) else None
        self.path = None if self.url else place / f"{self.name}.db"
        self.schema = f"kscript_{kind}_{self.name}"

    def write(self, config, **more):
        """Make this the store of the provider with this configuration file."""
        if self.kind == "shared":
            chosen = {"shared": {"url": self.url, "name": self.name} if self.url else {"path": str(self.path)}}
        else:
            chosen = {"jobs": self.url, "jobsName": self.name} if self.url else {"jobs": str(self.path)}
        config.write_text(json.dumps(chosen | more), encoding="utf-8")
        return self

    def exists(self):
        if self.url:
            return self.rows(f"SELECT 1 FROM pg_class WHERE oid = to_regclass('{self.schema}.crons')") != []
        if not self.path.exists():
            return False
        return self.rows("SELECT 1 FROM sqlite_schema WHERE name='jobs'") != []

    def rows(self, sql):
        """What a statement returns, as text. A null is an empty text."""
        if self.url:
            command = [shutil.which("psql"), "-XqAt", "--csv", "-v", "ON_ERROR_STOP=1", self.url,
                       "-c", f"SET search_path = {self.schema}, pg_catalog", "-c", sql]
            done = subprocess.run(command, capture_output=True, timeout=60)
            assert not done.returncode, done.stderr
            return [tuple(row) for row in csv.reader(io.StringIO(done.stdout.decode("utf-8"), newline=""))]
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            found = db.execute(sql).fetchall()
            db.commit()
        return [tuple("" if value is None else str(value) for value in row) for row in found]

    def add(self, name, payload, count, attempts=0):
        """Put jobs with one attempt each straight into the store."""
        text = payload.replace("'", "''")
        if self.url:
            numbers, now = f"generate_series(1,{count})", "now()"
        else:
            numbers, now = f"(WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{count}) SELECT i FROM n)", "0"
        self.rows(f"INSERT INTO jobs(name,payload,available_at,attempts,max_attempts) SELECT '{name}','{text}',{now},{attempts},1 FROM {numbers}")

    def hold(self, name):
        """Lease every job of this queue to a worker that has died since. `release` ends that."""
        later = "clock_timestamp() + interval '1 day'" if self.url else "unixepoch('subsec') + 86400"
        self.rows(f"UPDATE jobs SET attempts = attempts + 1, lease_hash = 'gone', available_at = {later} WHERE name = '{name}'")

    def release(self):
        """Let the lease of every job run out now, as if its worker had died long ago."""
        ago = "interval '1 day'" if self.url else "86400"
        self.rows(f"UPDATE jobs SET available_at = available_at - {ago} WHERE lease_hash IS NOT NULL")

    def rewind(self, minutes, *tasks):
        """Act as if the last calendar time of these tasks, or of all, was used up this long ago."""
        named = f" WHERE task IN ({','.join(repr(task) for task in tasks)})" if tasks else ""
        self.rows(f"UPDATE crons SET cursor_ms = cursor_ms - {minutes * 60000}{named}")

    def drop(self):
        if self.url:
            self.rows(f"DROP SCHEMA IF EXISTS {self.schema} CASCADE")


def places(folder, arguments):
    """The stores to test: a file, and the PostgreSQL database named on the command line."""
    return [folder, *arguments]
