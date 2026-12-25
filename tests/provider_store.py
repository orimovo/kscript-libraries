"""The queue or shared state of a test, kept in a private SQLite file, or in a disposable PostgreSQL database or Redis."""

from contextlib import closing
import csv
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import uuid

from redis_server import Client


class Store:
    """`place` is a folder for the file, or the address of a PostgreSQL database or of Redis."""

    def __new__(cls, place, *_):
        redis = isinstance(place, str) and place.startswith("redis")
        return super().__new__(RedisStore if redis else cls)

    def __init__(self, place, kind="jobs"):
        self.kind = kind
        self.name = "t" + uuid.uuid4().hex[:12]
        self.url = place if isinstance(place, str) else None
        # CI keeps the files in memory, see tools/test_services.sh.
        self.path = None if self.url else Path(os.environ.get("KSCRIPT_TEST_STORES") or place) / f"{self.name}.db"
        self.schema = f"kscript_{kind}_{self.name}"

    def write(self, config, **more):
        """Make this the store of the provider with this configuration file."""
        if self.kind == "shared":
            chosen = {"shared": {"url": self.url, "name": self.name, **self.ca()} if self.url else {"path": str(self.path)}}
        else:
            chosen = {"jobs": self.url, "jobsName": self.name, **self.ca("jobsCa")} if self.url else {"jobs": str(self.path)}
        config.write_text(json.dumps(chosen | more), encoding="utf-8")
        return self

    def ca(self, name="ca"):
        return {}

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

    def backdate(self, number, payload):
        """Give a failed job another text, and act as if it failed a day ago."""
        ago = "interval '1 day'" if self.url else "86400"
        text = payload.replace("'", "''")
        self.rows(f"UPDATE jobs SET payload = '{text}', available_at = available_at - {ago} WHERE id = {number}")

    def rewind(self, minutes, *tasks):
        """Act as if the last calendar time of these tasks, or of all, was used up this long ago."""
        named = f" WHERE task IN ({','.join(repr(task) for task in tasks)})" if tasks else ""
        self.rows(f"UPDATE crons SET cursor_ms = cursor_ms - {minutes * 60000}{named}")

    def drop(self):
        if self.url:
            self.rows(f"DROP SCHEMA IF EXISTS {self.schema} CASCADE")


class RedisStore(Store):
    """Shows the keys as the tables that the other stores have, see services/src/jobs/redis.rs."""

    # Everything at one moment.
    LOOK = "local found = {} for i, key in ipairs(KEYS) do found[i] = redis.call('TYPE', key).ok == 'hash' and redis.call('HGETALL', key) or {} end return found"

    def __init__(self, place, kind="jobs"):
        super().__init__(place, kind)
        self.base = "{%s}:" % self.schema

    def ca(self, name="ca"):
        return {name: os.environ["KSCRIPT_TEST_REDIS_CA"]} if self.url.startswith("rediss") else {}

    def ask(self, *commands):
        # The address of the provider has only the rights that a store needs.
        client = Client(os.environ["KSCRIPT_TEST_REDIS_ADMIN"], os.environ.get("KSCRIPT_TEST_REDIS_CA"))
        with closing(client):
            return [client.ask(*command) for command in commands]

    def key(self, name):
        return self.base + name

    def exists(self):
        return self.ask(["EXISTS", self.key("meta")]) == [1]

    def tables(self):
        names = ["values"] if self.kind == "shared" else ["jobs", "payloads", "crons", "schedules"]
        found = self.ask(["EVAL", self.LOOK, len(names), *map(self.key, names)])[0]
        found = [dict(zip(row[::2], row[1::2])) for row in [[text.decode() for text in row] for row in found]]
        db = sqlite3.connect(":memory:")
        if self.kind == "shared":
            db.execute("CREATE TABLE entries (key TEXT)")
            db.executemany("INSERT INTO entries VALUES (?)", ((key,) for key in found[0]))
            return db
        db.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, name TEXT, attempts INTEGER, max_attempts INTEGER, lease_hash TEXT, dedup_key TEXT, payload TEXT)")
        db.execute("CREATE TABLE schedules (task TEXT)")
        db.execute("CREATE TABLE crons (task TEXT)")
        db.executemany("INSERT INTO crons VALUES (?)", ((task,) for task in found[2]))
        db.executemany("INSERT INTO schedules VALUES (?)", ((task,) for task in found[3]))
        jobs, payloads, self.crons = found[0], found[1], found[2]
        assert jobs.keys() == payloads.keys()
        for number, row in jobs.items():
            name, attempts, most, lease, key = row.split(" ", 4)
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)", (int(number), name, int(attempts), int(most), None if lease == "-" else lease, key or None, payloads[number]))
        return db

    def rows(self, sql):
        with closing(self.tables()) as db:
            before = dict(db.execute("SELECT id, name FROM jobs")) if self.kind == "jobs" else {}
            keyed = db.execute("SELECT id, name, dedup_key FROM jobs WHERE dedup_key IS NOT NULL").fetchall() if self.kind == "jobs" else []
            found = db.execute(sql).fetchall()
            left = dict(db.execute("SELECT id, name FROM jobs")) if self.kind == "jobs" else {}
        gone = [["HDEL", self.key(part), number] for number in before.keys() - left for part in ("jobs", "payloads")]
        gone += [["ZREM", self.key(f"{part}:{before[number]}"), number] for number in before.keys() - left
                 for part in ("open", "spent", "openIds", "spentIds", "openHeld", "spentHeld")]
        gone += [["HDEL", self.key(f"keys:{name}"), key] for number, name, key in keyed if number not in left]
        self.ask(*gone)
        return [tuple("" if value is None else str(value) for value in row) for row in found]

    def add(self, name, payload, count, attempts=0):
        place = "spent" if attempts else "open"
        # Below the numbers of the store, and never one that is there.
        first = max([1_000_000, *(int(each) + 1 for each in self.ask(["HKEYS", self.key("jobs")])[0] if int(each) < 10**12)])
        ids = range(first, first + count)
        for some in (ids[at:at + 1000] for at in range(0, count, 1000)):
            self.ask(["HSET", self.key("jobs"), *(part for each in some for part in (each, f"{name} {attempts} 1 - "))],
                     ["HSET", self.key("payloads"), *(part for each in some for part in (each, payload))],
                     ["ZADD", self.key(f"{place}:{name}"), *(part for each in some for part in (1, each))],
                     ["ZADD", self.key(f"{place}Ids:{name}"), *(part for each in some for part in (each, each))])

    def lease(self, change):
        """Change when the lease of every job that a worker holds ends, in microseconds."""
        for part in ("open", "spent"):
            for held in self.ask(["KEYS", self.key(f"{part}Held:*")])[0]:
                name = held.decode().removeprefix(self.key(f"{part}Held:"))
                for number, _ in zip(*[iter(self.ask(["ZRANGE", held, 0, -1, "WITHSCORES"])[0])] * 2):
                    self.ask(*(["ZINCRBY", self.key(f"{place}:{name}"), change, number] for place in (part, f"{part}Held")))

    def hold(self, name):
        later = int(self.ask(["TIME"])[0][0]) * 1_000_000 + 86_400_000_000
        rows = self.ask(["HGETALL", self.key("jobs")])[0]
        for number, row in zip(rows[::2], rows[1::2]):
            queue, attempts, most, _, key = row.decode().split(" ", 4)
            if queue != name:
                continue
            attempts = int(attempts) + 1
            sets = [self.key(f"{part}:{name}") for part in ("open", "openIds", "openHeld", "spent", "spentIds", "spentHeld")]
            place = sets[:3] if attempts < int(most) else sets[3:]
            self.ask(["HSET", self.key("jobs"), number, f"{queue} {attempts} {most} gone {key}"], *(["ZREM", each, number] for each in sets),
                     ["ZADD", place[0], later, number], ["ZADD", place[1], number, number], ["ZADD", place[2], later, number])

    def release(self):
        self.lease(-86_400_000_000)

    def backdate(self, number, payload):
        name = self.ask(["HGET", self.key("jobs"), number])[0].decode().split(" ")[0]
        self.ask(["HSET", self.key("payloads"), number, payload], ["ZINCRBY", self.key(f"spent:{name}"), -86_400_000_000, number])

    def rewind(self, minutes, *tasks):
        self.tables().close()
        for field, row in self.crons.items():
            if not tasks or field.split(" ")[1] in tasks:
                cursor, rest = row.split(" ", 1)
                self.ask(["HSET", self.key("crons"), field, f"{int(cursor) - minutes * 60000} {rest}"])

    def drop(self):
        keys = self.ask(["KEYS", self.key("*")])[0]
        if keys:
            self.ask(["DEL", *keys])


def places(folder, arguments):
    """The stores to test: a file, the PostgreSQL database named on the command line, and the Redis of redis_server.py."""
    redis = os.environ.get("KSCRIPT_TEST_REDIS")
    return [folder, *arguments, *([redis] if redis else [])]
