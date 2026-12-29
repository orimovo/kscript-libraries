# Queue settings for each environment

`tests/queue_connections.py` now runs one program against two provider folders. Each keeps its own connections (`jobs` and `jobsNamed`), jobs and failed jobs, and `worker --queue` sets the order (parity 15-117). Nothing else changed. Passed on Linux with KScript 0.20.0 and the `kscript-services` of `catalog/1262.1`.
