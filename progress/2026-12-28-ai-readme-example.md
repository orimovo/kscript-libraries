# The kscript/ai README example with a function for answers

The example added with #428 made `tests/readme_examples.py` fail on main: the count was one short, the example is a test and was run as a script, and it did not start a fake before asking. It now runs under `kscript test` with the service. It needs lang #655, as `tests/ai.py` does.
