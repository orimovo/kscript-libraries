# A longer limit for plan test commands (A16)

| Change | Detail |
| --- | --- |
| Six `plans.py` | One command may take 600 s (was 120 s, run 90 s): `lock` builds in it, and a busy Mac was too slow |
| Versions | Each of the six packages has a new one, as any change in its folder needs |

The limit of a program that a plan test runs is as before.
