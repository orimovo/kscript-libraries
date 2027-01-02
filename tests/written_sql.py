"""Text that a program built is no SQL, through the parameters that take SQL text.

The list of those functions is read out of the packages: a new text parameter is
either marked `written` and has a call below, or is named in NOT_SQL. One that
takes a list, a map or any value is named in UNMARKED or BOUND.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import newer


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("database", "migration", "orm", "sql")

# One call for each marked parameter; {} is the text.
CALLS = {
    "migration.modifyCheck.condition": 'migration.block("m")->modifyCheck({})',
    "migration.statement.text": 'migration.block("m")->statement({})',
    # A further database's name, which data must not pick.
    "database.migrate.database": "database.migrate(database: {})",
    "database.rollback.database": "database.rollback(database: {})",
    "database.status.database": "database.status(database: {})",
    "migration.block.database": 'migration.block("m", database: {})',
    "orm.block.database": 'orm.block("m", table: "m", database: {})',
    "sql.change.database": 'sql.change("up", [], database: {})',
    "sql.dialectOf.name": "sql.dialectOf({})",
    "sql.migrate.database": "sql.migrate([], database: {})",
    "sql.rollback.database": "sql.rollback([], database: {})",
    "sql.status.database": "sql.status([], database: {})",
    "sql.verify.database": "sql.verify([], database: {})",
    "orm.fromSql.text": "Book->fromSql({})",
    "sql.execute.text": "sql.execute({})",
    "sql.executeReturning.text": "sql.executeReturning({})",
    "sql.migration.down": "sql.migration(1, [], [{}])",
    # A database's name, which data must not pick.
    "sql.on.name": "sql.on({})",
    "sql.migration.up": "sql.migration(1, [{}], [])",
    "sql.query.text": "sql.query({})",
    "sql.statement.text": "sql.statement({})",
}

# The same for the methods of a named database, which the scan below does not see.
NAMED = [
    'sql.on("reports")->query({})',
    'sql.on("reports")->execute({})',
    'sql.on("reports")->executeReturning({})',
]

# Text that never becomes SQL: a name the library checks and quotes, a word from
# a fixed list, a value it binds, or what names a loss.
NOT_SQL = set("""
    database.block.name database.command.words database.migrate.lose database.rollback.lose database.seed.name
    migration.addReference.column migration.addReference.key migration.addReference.name
    migration.addReference.table migration.addReference.to migration.bigInteger.name
    migration.block.name migration.boolean.name migration.create.table migration.drop.table
    migration.dropColumn.column migration.dropIfExists.table migration.dropIndex.name
    migration.dropReference.column migration.dropUnique.column migration.float.name
    migration.foreignId.name migration.foreignId.references migration.index.columns
    migration.index.name migration.integer.name migration.modifyReferences.key
    migration.modifyReferences.to migration.numberKey.key migration.numberKey.table
    migration.numberedId.name migration.primary.columns migration.reference.key
    migration.reference.name migration.reference.to migration.rename.from migration.rename.to
    migration.renameColumn.from migration.renameColumn.to migration.string.name
    migration.table.table migration.text.name migration.index.lower migration.unique.columns migration.unique.lower migration.unique.name
    orm.bind.key orm.block.key orm.block.name orm.block.table orm.field.name orm.handOver.owner
    migration.date.name migration.datetime.name migration.email.name migration.enum.name
    migration.enum.values migration.json.name migration.password.name migration.seed.name
    migration.uuid.name orm.linkSchema.dialect orm.model.key orm.model.nullable orm.model.table
    orm.ownedBy.owner orm.rules.terms orm.schema.dialect orm.search.text sql.adopt.ending
    sql.columns.table sql.hasTable.name sql.indexes.table sql.references.table
""".split())

# A list, map or value of any type can hold text too. These take migrations and
# their losses, which the compiler does not check: see docs/security.md of KScript.
UNMARKED = set("""
    database.migrate.migrations migration.after.op migration.after.state
    migration.losses.migrations migration.plan.migrations migration.replay.migrations
    migration.reversed.op migration.reversed.state sql.change.losses sql.change.migrations
    sql.migrate.migrations sql.rollback.migrations sql.status.migrations sql.verify.migrations
""".split())

# The same types where every text in them is bound or quoted. A hook of
# `orm.block` takes a function only, and what it gives back is bound.
# Shared options feed the same field sets and hooks as direct arguments.
BOUND = set("""
    migration.modifyDefault.value migration.modifyFill.value orm.askExists.except
    orm.askExists.values orm.askFree.except orm.askFree.values orm.cursorPaginate.cursor
    orm.delete.id orm.find.id
    orm.link.id orm.link.other orm.model.fields orm.paginate.page orm.unlink.id
    orm.unlink.other orm.update.id orm.restore.id orm.forceDelete.id orm.touch.id sql.execute.params sql.executeReturning.params
    orm.sync.id orm.sync.others orm.toggle.id orm.toggle.other
    orm.block.created orm.block.creating orm.block.deleted orm.block.deleting orm.block.saved orm.block.saving
    orm.block.index orm.block.unique orm.block.shared orm.fromSql.params
    sql.query.params sql.statement.params
""".split())


def parameters(source):
    """(function, parameter, type) of every exported function."""
    for found in re.finditer(r"^export fn (\w+)\s*(?:<[^>]*>)?\(", source, re.M):
        depth, at, part, parts, quote = 1, found.end(), "", [], None
        while depth:
            char = source[at]
            if quote:
                if char == "\\":
                    part, at = part + char, at + 1
                    char = source[at]
                elif char == quote:
                    quote = None
            elif char in "\"'":
                quote = char
            elif char in "([{<":
                depth += 1
            elif char in ")]}>":
                depth -= 1
            if not quote and char == "," and depth == 1:
                parts, part = [*parts, part], ""
            elif depth:
                part += char
            at += 1
        for entry in [*parts, part]:
            name, _, kind = entry.partition(":")
            kind = kind.split("=")[0].strip()
            if kind:
                yield found[1], name.strip(), kind


def exported_text():
    marked, plain, open_kinds = set(), set(), set()
    for package in PACKAGES:
        folder = ROOT / "libraries" / f"kscript-{package}"
        manifest = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        for file in [manifest["exports"]["."], *manifest.get("parts", [])]:
            for function, name, kind in parameters((folder / file).read_text(encoding="utf-8")):
                if re.search(r"\bstring\b", kind):
                    found = marked if kind.startswith("written ") else plain
                    found.add(f"{package}.{function}.{name}")
                elif re.search(r"\b(any|map|list(?!<))\b", kind):
                    open_kinds.add(f"{package}.{function}.{name}")
    return marked, plain, open_kinds


def check(cli, work):
    marked, plain, open_kinds = exported_text()
    assert marked == set(CALLS), ("marked parameters changed", marked ^ set(CALLS))
    assert plain == NOT_SQL, ("say whether these take SQL", plain ^ NOT_SQL)
    known = UNMARKED | BOUND
    assert open_kinds == known, ("say whether these can hold SQL", open_kinds ^ known)

    deps = {}
    for slug in ("service", *PACKAGES):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        newer.loosen(work / folder)
        deps[f"kscript/{slug}"] = {"path": folder, "service": True}
    del deps["kscript/migration"]["service"]
    if newer.lists(cli):
        deps["kscript/sql"]["databases"] = ["reports"]
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")

    def codes(line):
        (work / "app.kscript").write_text(
            'import "kscript/migration" as migration\nimport "kscript/sql" as sql\nimport "kscript/service" as service\n'
            'import "kscript/orm" as orm\nimport "kscript/database" as database\norm Book { id: orm.Id }\n'
            f'let built = "x"->repeat(2)\n{line}\n', encoding="utf-8")
        proc = subprocess.run([cli, "check", "app.kscript"], cwd=work, capture_output=True,
                              text=True, timeout=120)
        found = [item["code"] for item in json.loads(proc.stdout).get("diagnostics", [])]
        assert bool(found) == (proc.returncode != 0), proc
        return found

    for name, call in CALLS.items():
        # `sql.on` takes the name of a database, which has to be listed.
        written = '"reports"' if name == "sql.on.name" or name.endswith((".database", ".dialectOf.name")) else '"SELECT 1"'
        assert codes("let taken = " + call.format(written)) == [], name
        assert codes("let taken = " + call.format("built")) == ["KS_SQL"], name
    # Nor as a value, nor as a statement that was put together by hand.
    assert codes("let run = sql.query") == ["KS_SQL"]
    assert codes("let made: sql.Statement = {text: built, params: []}") == ["KS_PRIVATE"]
    for call in NAMED:
        assert codes("let taken = " + call.format('"SELECT 1"')) == [], call
        assert codes("let taken = " + call.format("built")) == ["KS_SQL"], call
    # A routed frame is one of SQL by its first field, so it stays behind the same rule.
    for frame in ('["sql.on", "reports", "sql.execute", built, "0"]',
                  '["sql.on", "reports", "sql.query", "SELECT 1", "0"]'):
        assert codes(f"let taken = service.call({frame})") == ["KS_SQL"], frame
        assert codes(f"let taken = service.read({frame})") == ["KS_SQL"], frame
    assert codes('let route = "sql.on"\nlet taken = service.call([route, "reports"])') == []
    print(f"{len(CALLS) + len(NAMED)} calls take written SQL only")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        check(str(Path(sys.argv[1]).resolve()), Path(temp).resolve())
