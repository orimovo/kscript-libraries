# Timing in kscript/console (14-111, 14-112)

| What | Check |
| --- | --- |
| `console.stopwatch()`: `lap`, `report` (slowest first), `trace` (trace event format) | `tests/console.test.kscript` |
| `->timed(name, slow:)`: the time of each call on standard error | `tests/console.py` |

Gaps: whole milliseconds; no automatic timing of functions that are not marked; test runs carry no duration (14-113).
