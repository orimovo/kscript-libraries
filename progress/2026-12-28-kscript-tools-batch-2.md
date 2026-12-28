# Two planners in KScript

28 December 2026. No library changes. `tools/service_parts.py` and
`tools/windows_packages.py` are now `.kscript` files, and the Python ones are
gone. The inventory that this continues is
[batch 1](2026-12-27-kscript-tests-batch-1.md).

`bash tools/kscript_tool.sh NAME WORD...` runs a tool with KScript v0.18.0. It
downloads the release archive once, and checks its pinned SHA-256 on every run.
The tools get their input as words and need no grant and no library.

The Python tests stay, with the same assertions. They run the tool now, so they
need `bash`, `curl`, `unzip` and, for the first run, the network.
`tests/cut_release.py` no longer expects `branch.yml` to run the Windows shard
commands: that run has no Windows, and the pattern of the test now matched them.

Checked on Linux x64: `test_list.py`, `test_package_schedule.py` and
`cut_release.py`. Both new scripts gave the output of the Python they replace,
on the recorded timings and the live Windows list. Planted faults fail: a
`verify` that accepts anything, and a planner that loads the busiest worker.
Not checked: macOS and Windows, where CI is the first run.

## Left

| Item | State |
| --- | --- |
| Tools that other Python imports (`catalog.py`, `releases.py`, `compiler_range.py`) | With their tests |
| Tools that run before any build | Stay Python for now |
