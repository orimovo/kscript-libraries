# Windows package timing refresh

Five sequential file checks used to land together on worker 1. They now
spread across the three workers that do not build the native failure log
example. All four assignments still come from the live package list. No
workflow, compiler, native build input or test command changed.

For each main run below, take the four Windows package job logs. Each
`pass  N s  COMMAND` row must match one unique command in the 52-entry
inventory. Set each weight to the median of the four N values rounded up.
Keep the existing 158-second failure_log.py weight so that the native build
has a worker to itself.

Run `python3 -B tests/test_package_schedule.py` to exercise the pinned planner,
the full list with stand-ins, and receipt rejection. All five tests passed
locally. The distribution regression failed with the old weights.

To replay, use the planner with the weights in 23e3876 and in this change.
On each worker, sum the recorded seconds within each of the four parallel
groups in tools/test_packages.sh (failure log, other web checks, transfers,
local files). Take the longest group and add the five trailing checks
assigned to that worker. Subtract each command's duration
from its pass timestamp. Use the earliest result on each worker as its start
relative to the first worker to start testing and round offsets to seconds.

| Main run | Previous last finish | Projected last finish | Total worker time saved |
| --- | ---: | ---: | ---: |
| 52500266555 | 142 s | 142 s | 13 s |
| 52503583406 | 186 s | 134 s | 20 s |
| 52509671135 | 146 s | 146 s | 21 s |
| 52512235388 | 124 s | 113 s | 17 s |

These are test-stage replays using observed start offsets. Setup, teardown
and changes to CPU contention are outside the model. A new hosted run is
needed to measure the effect on the whole workflow.
