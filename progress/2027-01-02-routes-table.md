# `post("")` is the path of the group

`post("")` inside `group("/people")` serves `POST /people`, as `post("/")` does. `kscript/routes` 0.6.0-rc.30 (gap row C-63 of kscript-lang).

Not done: a route table that cannot serve is not refused by `check`, and not by every request either. A routes block stops at the route that answers, so a library sees a route only when no route before it has answered; a bad path is refused then, as before. The error now names the path, and the README shows the one test that finds it: a request for a page that no route serves. Refusing it at `check` needs the compiler.

Checked: `libraries/kscript-routes/tests/plans.py` on Linux, VM and built.
