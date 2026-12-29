# Release builds start from a clean target

In a run on main, the jobs that build signed programs restore no build cache. Test jobs still cache, and on every system the companion test job is the one that saves. Queue and branch runs are as before.

`tests/cut_release.py` reads the workflows and fails when a job that uploads signed files restores a cache without that condition.

Not measured: a run on main with this change. Run: `python3 -B tests/cut_release.py`.
