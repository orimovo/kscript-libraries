"""Run with python3 -B tests/rooms.py /path/to/kscript /path/to/kscript-services.

Two server processes share one store. Sockets of both are in one room, keep a
value, leave, close and die. Loopback only.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from provider_store import Store
from shared_state import run
from socket_server import closed, handshake, text, write


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SUFFIX = ".exe" if os.name == "nt" else ""
@contextmanager
def serving(command, cwd, env, logs, name):
    """A server whose output is kept in files, so that a failure can be explained."""
    out, errors = logs / f"{name}.out", logs / f"{name}.err"
    with open(out, "wb") as o, open(errors, "wb") as e, subprocess.Popen(command, cwd=cwd, env=env, stdout=o, stderr=e) as server:
        try:
            deadline = time.monotonic() + 30
            while b"\n" not in errors.read_bytes():
                assert server.poll() is None and time.monotonic() < deadline, errors.read_bytes()
                time.sleep(0.02)
            line = errors.read_bytes().split(b"\n")[0].strip()
            assert line.startswith(b"LISTENING 127.0.0.1:"), line
            yield int(line.rsplit(b":", 1)[1])
        finally:
            server.kill()
            server.wait(timeout=8)


def explain(logs, store):
    """What a failed run leaves behind: what each server wrote and what the store holds."""
    for each in sorted(logs.iterdir()):
        print(f"===== {each.name}", file=sys.stderr)
        print(each.read_text(encoding="utf-8", errors="replace")[-6000:], file=sys.stderr)
    print("===== store", file=sys.stderr)
    try:
        for row in store.rows("SELECT value, expires_at FROM entries"):
            print(int(row[1]) - now(), str(row[0])[:200], file=sys.stderr)
    except Exception as none:
        # A store that no server reached has no table yet.
        print(none, file=sys.stderr)


def warnings(log):
    """The context of each line that the package wrote."""
    lines = log.read_text(encoding="utf-8").splitlines()
    return [json.loads(line[line.index("{"):]) for line in lines if line.startswith("kscript/rooms:")]


# Where a member list is exactly full: 7,299 entries of 137 bytes and one more.
FULL = 7299

MAIN = """import "kscript/socket" as socket
import "kscript/shared" as shared
import "kscript/rooms" as rooms

fn joined(room: string, id: int, name: string): string {
    try {
        return "joined {rooms.join(room, id, name)}"
    } catch failure {
        return "refused {failure.type}"
    }
}

fn sent(room: string, message: string): string {
    try {
        return "reached {rooms.send(room, message)}"
    } catch failure {
        return "refused {failure.type}"
    }
}

let event = rooms.receive()
if event.kind == "close" {
    shared.put("saw.close", "yes", ttl: 1m)
} else if event.kind == "http" {
    let request = socket.upgrade(event)
    if request == null {
        socket.refuse(404)
    } else {
        let params = socket.route(request, "/s/:name")
        let id = socket.accept()
        if id != null and params != null { rooms.join("lobby", id, params.name) }
    }
} else if event.kind == "message" {
    let id = event.socket
    let data = event.data
    if data->startsWith("say ") {
        socket.send(id, sent("lobby", data->slice(4)))
    } else if data == "who" {
        socket.send(id, rooms.members("lobby")->toJson())
    } else if data->startsWith("big ") {
        try {
            socket.send(id, "kept {rooms.keep(id, "x"->repeat(data->slice(4)->toInt()))}")
        } catch {
            socket.send(id, "refused")
        }
    } else if data->startsWith("keep ") {
        socket.send(id, "kept {rooms.keep(id, data->slice(5))}")
    } else if data == "kept" {
        socket.send(id, "is {rooms.kept(id) ?? "nothing"}")
    } else if data == "leave" {
        socket.send(id, "left {rooms.leave("lobby", id)}")
    } else if data->startsWith("seed ") {
        // seed COUNT LENGTH: a room of that many members, then this socket joins.
        let parts = data->split(" ")
        var list = []
        for i in 0..parts[1]->toInt() { list = list->push(["1", "x"->repeat(parts[2]->toInt())]) }
        shared.put("kscript.rooms.room:big", list->toJson(), ttl: 1m)
        socket.send(id, joined("big", id, "y"->repeat(128)))
        rooms.leave("big", id)
    } else if data->startsWith("name ") {
        socket.send(id, joined("big", id, "y"->repeat(data->slice(5)->toInt())))
    } else if data->startsWith("hold ") {
        socket.send(id, "{shared.lock("kscript.rooms.room:" + data->slice(5), ttl: 8s, wait: 1s) != null}")
    } else if data == "still" {
        // What a program that waits with socket.receive() does: no beat runs.
        socket.send(id, "{socket.cancelTimer(id, "kscript.rooms")}")
    } else if data == "me" {
        socket.send(id, "{id}")
    } else if data->startsWith("in ") {
        socket.send(id, joined(data->slice(3), id, "eve"))
    } else if data->startsWith("out ") {
        // out ROOM SOCKET: a handler puts another socket out of a room.
        let parts = data->split(" ")
        socket.send(id, "{rooms.leave(parts[1], parts[2]->toInt())}")
    } else if data->startsWith("to ") {
        socket.send(id, "reached {rooms.send(data->slice(3), "m")}")
    } else if data->startsWith("in-room ") {
        socket.send(id, rooms.members(data->slice(8))->toJson())
    } else if data->startsWith("mail ") {
        // mail NUMBER CHARACTER TIMES: long texts to one member of another server.
        let parts = data->split(" ")
        let room = "one{parts[1]}"
        shared.put("kscript.rooms.room:" + room, [[parts[1], "far"]]->toJson(), ttl: 1m)
        shared.put("kscript.rooms.socket:" + parts[1], "\\{}", ttl: 1m)
        var reached = 0
        let text = (parts[2] == "plain" ? "z" : "\\u0001")->repeat(65536)
        for i in 0..parts[3]->toInt() { reached += rooms.send(room, text) }
        socket.send(id, "reached {reached}")
    } else if data == "far" {
        // A long text to a member of another server, in a store too small for it.
        shared.put("kscript.rooms.room:far", [["7", "far"]]->toJson(), ttl: 1m)
        shared.put("kscript.rooms.socket:7", "\\{}", ttl: 1m)
        try {
            socket.send(id, "reached {rooms.send("far", "x"->repeat(65536))}")
        } catch failure {
            socket.send(id, failure.message)
        }
    } else if data == "saw" {
        socket.send(id, shared.get("saw.close") ?? "no")
    } else if data == "crowd" {
        // 100 members of another server, and a flood of the longest texts.
        var list = []
        for i in 0..100 {
            list = list->push(["{i + 10}", "m{i}"])
            shared.put("kscript.rooms.socket:{i + 10}", "\\{}", ttl: 1m)
        }
        shared.put("kscript.rooms.room:crowd", list->toJson(), ttl: 1m)
        socket.send(id, sent("crowd", "x"->repeat(65536)))
    } else if data == "flood" {
        shared.put("kscript.rooms.room:flood", [["2", "slow"]]->toJson(), ttl: 1m)
        shared.put("kscript.rooms.socket:2", "\\{}", ttl: 1m)
        var reached = 0
        for i in 0..101 { reached += rooms.send("flood", "m") }
        socket.send(id, "reached {reached}")
    } else if data == "long" {
        socket.send(id, sent("nobody", "x"->repeat(65536)))
        socket.send(id, sent("nobody", "x"->repeat(65537)))
        socket.send(id, sent("r"->repeat(200), "x"))
        socket.send(id, sent("r"->repeat(201), "x"))
        socket.send(id, joined("lobby", id, "n"->repeat(129)))
        socket.send(id, joined("", id, "n"))
    }
}
"""


def ask(stream, message):
    write(stream, message)
    return text(stream)


def connect(address, name):
    stream, status = handshake(address, f"/s/{name}")
    assert status == 101, status
    return stream


def eventually(check):
    deadline = time.monotonic() + 15
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.2)


def now():
    return int(time.time() * 1000)


def left(store, holding):
    """Milliseconds that each entry with this piece of value still lasts."""
    return [int(row[0]) - now() for row in store.rows(f"SELECT expires_at FROM entries WHERE value LIKE '%{holding}%'")]


def beats(store):
    """How often each socket's record was renewed."""
    rows = store.rows("""SELECT value FROM entries WHERE value LIKE '%"beats"%'""")
    return [json.loads(row[0])["beats"] for row in rows]


def exercise(cli, provider, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    app = root / "app"
    app.mkdir()
    deps = {}
    for name in ("socket", "shared", "service", "rooms"):
        shutil.copytree(LIBRARIES / f"kscript-{name}", app / f"kscript-{name}")
        deps[f"kscript/{name}"] = {"path": f"kscript-{name}"}
    deps["kscript/socket"]["listen"] = True
    source = app / "main.kscript"
    source.write_text(MAIN, encoding="utf-8")

    def manifest():
        (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")

    # Rooms need both rights: to answer sockets and to use the shared store.
    for rights in ({"listen": True}, {"service": True}):
        deps["kscript/shared"]["service"] = True
        deps["kscript/rooms"] = {"path": "kscript-rooms", **rights}
        manifest()
        run([cli, "lock", source], app, env, "KS_GRANT")
    deps["kscript/rooms"] = {"path": "kscript-rooms", "listen": True, "service": True}
    manifest()
    run([cli, "lock", source], app, env)

    private = root / "private"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private / ("kscript-services" + SUFFIX)))
    # macOS checks a new copy of a program when it first starts, which on a busy
    # machine takes longer than a request may: start it once before a server does.
    subprocess.run([str(service)], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    store = Store(private, "shared").write(config)
    flags = ["--serve", "--workers", "4", "--listen", "127.0.0.1:0", "--service", str(service)]
    command = [cli, "run", source, *flags, "--locked"]
    # One server is the built program, whose output is read for its warnings.
    binary = root / ("server" + SUFFIX)
    run([cli, "build", source, "--out", binary, "--locked"], app, env)
    logs = Path(os.environ.get("ROOMS_LOGS") or root / "logs").resolve()
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / "first.out"
    try:
        scenario(store, config, command, [str(binary), *flags], app, env, logs, log)
    except BaseException:
        explain(logs, store)
        raise
    store.drop()
    print("rooms: two servers, one store")


def scenario(store, config, command, built, app, env, logs, log):
    with serving(built, app, env, logs, "first") as one:
        ann = connect(("127.0.0.1", one), "ann")
        # Its answer comes after it joined, so it stands first in the room.
        ask(ann, "me")
        with serving(command, app, env, logs, "second") as two:
            bob = connect(("127.0.0.1", two), "bob")
            eventually(lambda: ask(ann, "who") == '["ann","bob"]')
            # This server's member has it at once, the other's with its next beat.
            write(ann, "say hello")
            assert [text(ann), text(ann)] == ["hello", "reached 2"]
            assert text(bob) == "hello"
            assert ask(ann, "keep seven") == "kept true"
            assert ask(ann, "kept") == "is seven"
            assert ask(bob, "kept") == "is nothing"
            # Nothing lasts over a minute, and a beat renews a socket's record and value.
            # Nothing outlives a record: a full store drops what ends first.
            assert all(0 < each <= 60000 for each in left(store, ""))
            store.rows("UPDATE entries SET expires_at = expires_at - 30000")
            eventually(lambda: all(each > 45000 for each in left(store, '"beats"') + left(store, "seven")))
            # Every tenth beat renews the room.
            store.rows("""UPDATE entries SET value = json_set(value, '$.beats', 9) WHERE value LIKE '%"beats"%'""")
            eventually(lambda: left(store, '"bob"]')[0] > 45000)
            # One socket renewed the room, and the other may be at it still. A list
            # that goes while a socket renews it can be written back, so wait until
            # both are done and neither renews it for some seconds.
            eventually(lambda: [1 <= count % 10 <= 8 for count in beats(store)] == [True, True])
            # A full store can drop a member list. Texts may have been missed, so
            # each member is told to connect again.
            store.rows("""DELETE FROM entries WHERE value LIKE '[[%'""")
            assert [closed(ann), closed(bob)] == [4012, 4012]
            eventually(lambda: {"lost": "member list"} in warnings(log))
            ann = connect(("127.0.0.1", one), "ann")
            ask(ann, "me")
            bob = connect(("127.0.0.1", two), "bob")
            eventually(lambda: ask(ann, "who") == '["ann","bob"]')
            # The same when it drops what one socket holds, or what it kept.
            for asked, holding in (("in gap", """value LIKE '%"gap":"eve"%'"""), ("keep lost", "value = 'lost'")):
                fay = connect(("127.0.0.1", one), "fay")
                assert ask(fay, asked) in ("joined true", "kept true")
                store.rows(f"DELETE FROM entries WHERE {holding}")
                assert closed(fay) == 4012, asked
            # And when it drops a text that waits for a member of another server.
            ivy = connect(("127.0.0.1", two), "ivy")
            assert ask(ivy, "in gaps") == "joined true"
            assert ask(ivy, "still") == "true"
            assert ask(ann, "to gaps") == "reached 1"
            store.rows("""DELETE FROM entries WHERE value = '["m"]'""")
            assert ask(ivy, "in again") == "joined true"
            assert closed(ivy) == 4012
            eventually(lambda: ask(ann, "who") == '["ann","bob"]')
            # Leaving.
            assert ask(bob, "leave") == "left true"
            assert ask(bob, "leave") == "left false"
            assert ask(ann, "who") == '["ann"]'
            # Also after its next beat.
            time.sleep(3)
            assert ask(ann, "who") == '["ann"]'
            # A visitor who closes is gone at once.
            eve = connect(("127.0.0.1", two), "eve")
            eventually(lambda: ask(ann, "who") == '["ann","eve"]')
            assert ask(eve, "keep eight") == "kept true"
            eve.close()
            eventually(lambda: ask(ann, "who") == '["ann"]')
            # What it kept stays for 10 seconds, for the close event.
            eventually(lambda: all(each <= 10000 for each in left(store, "eight")))
            assert left(store, "eight")
            cat = connect(("127.0.0.1", two), "cat")
            eventually(lambda: ask(ann, "who") == '["ann","cat"]')
        # The second server died. Its record runs out, as it would within a minute.
        store.rows("""UPDATE entries SET expires_at = 0 WHERE value LIKE '%"lobby":"cat"%'""")
        write(ann, "say again")
        assert [text(ann), text(ann)] == ["again", "reached 1"]
        assert not store.rows("""SELECT 1 FROM entries WHERE value LIKE '%"cat"]%'""")
        cat.close()
        bob.close()

        # A close while another server holds the room still reaches the application.
        dot = connect(("127.0.0.1", one), "dot")
        # Its answer comes after it joined, so the hold below cannot refuse that.
        ask(dot, "me")
        store.rows("""DELETE FROM entries WHERE value = 'yes'""")
        assert ask(ann, "hold lobby") == "true"
        dot.close()
        eventually(lambda: ask(ann, "saw") == "yes")
        # Until the hold is over: the next socket joins the lobby as it connects,
        # and a join that finds the room busy closes it with 1011.
        time.sleep(8)

        # A socket that is put out of a room while its join of another is refused
        # stays out.
        eve = connect(("127.0.0.1", one), "eve")
        me = ask(eve, "me")
        assert ask(eve, "in secret") == "joined true"
        assert ask(ann, "hold other") == "true"
        write(eve, "in other")
        time.sleep(0.7)
        assert ask(ann, f"out secret {me}") == "true"
        eve.settimeout(20)
        assert text(eve) == "refused RoomsError"
        time.sleep(3)
        assert ask(ann, "in-room secret") == "[]"

        # A close with three busy rooms still reaches the application, and soon.
        for room in "abc":
            assert ask(eve, f"in {room}") == "joined true"
        store.rows("""DELETE FROM entries WHERE value = 'yes'""")
        for room in "abc":
            assert ask(ann, f"hold {room}") == "true"
        eve.close()
        started = time.monotonic()
        eventually(lambda: ask(ann, "saw") == "yes")
        assert time.monotonic() - started < 4
        time.sleep(8)

        # A socket whose program never beats is not dropped in silence.
        gus = connect(("127.0.0.1", one), "gus")
        assert ask(gus, "in quiet") == "joined true"
        assert ask(gus, "still") == "true"
        assert {"name": "eve", "room": "quiet"} not in warnings(log)
        # Ten seconds pass, and no beat has written its record.
        store.rows("""UPDATE entries SET expires_at = 0 WHERE value = 'joined'""")
        # A send still reaches it here, and says that nothing renews it.
        assert ask(ann, "to quiet") == "reached 1"
        assert text(gus) == "m"
        eventually(lambda: {"name": "eve", "room": "quiet"} in warnings(log))
        store.rows("""UPDATE entries SET expires_at = 0 WHERE value LIKE '%"quiet":"eve"%'""")
        assert ask(ann, "in-room quiet") == "[]"
        assert warnings(log).count({"name": "eve", "room": "quiet"}) == 1

        # A text to a room that nobody is in writes nothing.
        rows = store.rows("SELECT count(*) FROM limits")
        assert ask(ann, "to nowhere") == "reached 0"
        assert store.rows("SELECT count(*) FROM limits") == rows
        gus.close()

        # A mailbox is full at 1,000,000 bytes as written, never past it.
        assert ask(ann, "mail 7 plain 18") == "reached 15"
        assert ask(ann, "mail 8 control 4") == "reached 2"

        # Each limit, filled up to it.
        assert ask(ann, "long") == "reached 0"
        refused = "refused RoomsError"
        assert [text(ann) for _ in range(5)] == [refused, "reached 0", refused, refused, refused]
        assert ask(ann, f"seed {FULL - 1} 128") == "joined true"
        assert ask(ann, f"seed {FULL} 128") == refused
        assert ask(ann, "seed 9999 1") == "joined true"
        assert ask(ann, "seed 10000 1") == refused
        assert ask(ann, "flood") == "reached 100"
        # A room holds 4 MiB of waiting texts in 10 seconds, and they end first.
        assert ask(ann, "crowd") == "reached 64"
        assert all(0 < each <= 10000 for each in left(store, 'xxxxxxxx"]') )
        assert ask(ann, "big 1000000") == "kept true"
        assert ask(ann, "big 1000001") == "refused"
        ann.close()

    # A store too small says so and forgets the refused room: first for a value
    # that does not fit, then for two that do not fit beside each other.
    for most in (100, 200):
        settings = json.loads(config.read_text(encoding="utf-8"))
        settings["shared"]["maxBytes"] = most
        config.write_text(json.dumps(settings), encoding="utf-8")
        store.rows("DELETE FROM entries")
        with serving(command, app, env, logs, f"small-{most}") as port:
            ann = connect(("127.0.0.1", port), "ann")
            assert ask(ann, "name 90") == "refused RoomsError", most
            assert not store.rows("""SELECT 1 FROM entries WHERE value LIKE '%yyyy%'""")
            ann.close()

    # A text that does not fit tells its sender, by the name of the setting.
    settings["shared"]["maxBytes"] = 10000
    config.write_text(json.dumps(settings), encoding="utf-8")
    store.rows("DELETE FROM entries")
    with serving(command, app, env, logs, "small-text") as port:
        ann = connect(("127.0.0.1", port), "ann")
        assert "shared.maxBytes" in ask(ann, "far")
        ann.close()


if __name__ == "__main__":
    cli, provider = (str(Path(each).resolve()) for each in sys.argv[1:3])
    with tempfile.TemporaryDirectory() as folder:
        exercise(cli, provider, Path(folder).resolve())
