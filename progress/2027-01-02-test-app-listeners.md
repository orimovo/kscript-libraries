# A press takes the other components along

`press` of `kscript/test-app` on a live component sends every other component of the page that has changed, as the page's script does, so one that listens with `on:done` keeps what it holds from press to press (gap row C-50 of kscript-lang). `kscript/test-app` 0.1.6.

Not done: a bound input that changes, or a key, still sends nothing by itself; a test posts those.

Checked: `tests/test_app.py` on Linux.
