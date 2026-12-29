"""The committed locks, under a compiler that writes another form of lock.

kscript-lang#827 changes what a lock holds. Until the libraries are tested with
no compiler of the old form, both have to pass.
"""
import json
from pathlib import Path
import subprocess


def committed(kscript, app, *words, env=None, name="kscript.lock"):
    """Keeps the committed lock `name` for the project in `app`, unless `kscript`
    writes another form, which then takes its place. `words` follow `kscript`
    and write the lock. A committed lock of the same form is put back as it was,
    so a stale one still fails what follows."""
    lock = Path(app) / name
    kept = lock.read_bytes()
    done = subprocess.run([kscript, *words], cwd=app, env=env, capture_output=True, timeout=120)
    assert done.returncode == 0, done
    if json.loads(lock.read_bytes()).keys() == json.loads(kept).keys():
        lock.write_bytes(kept)


def holds_no_rights(app):
    """Whether the lock in `app` has the new form. A change of rights is then
    not something to lock first."""
    return "manifest" in json.loads((Path(app) / "kscript.lock").read_bytes())
