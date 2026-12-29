# Schedule the worker command by store

The service suite spent [99 seconds](https://github.com/orimovo/kscript-libraries/actions/runs/52558647281)
on `tests/worker_command.py` in one worker. The next two runs took
[99](https://github.com/orimovo/kscript-libraries/actions/runs/52560166587)
and [94 seconds](https://github.com/orimovo/kscript-libraries/actions/runs/52562028408).

Scurry uses the same list and selection mechanism as the worker death
tests. One command became three. Each requires its named store, builds
the same programs, and checks jobs, processes and queues. SQLite retains
the additional documentation, standalone and timing checks. No deadlines
changed. Branch and direct runs without a selector still run the stores
together in order. The 14 existing runners now cover 189 commands.

Run `python3 -B tests/worker_command.py --list` and
`python3 -B tests/test_list.py`. Both new checks failed before the change.
All 33 list tests passed. With the checked-in timing seeds and no saved
history, Scurry beta.18 assigned the three stores to separate workers.

On Apple Silicon with compiler 358c8320 and service fc13480, the SQLite,
PostgreSQL and Redis commands took 56.93, 20.16 and 16.57 seconds when
started together. Omitting `--only` tested all three in 90.01 seconds.
The three commands together cost 93.66 process-seconds, with separate
builds and fixture setup. Their rounded times seed the schedule.
The two servers used disposable PostgreSQL 17 and Redis 7 containers on loopback,
with psql inside the PostgreSQL container. Run the following separately
for each listed STORE using the disposable address and binaries from CI.

```sh
python3 -B tests/redis_server.py python3 -B tests/worker_command.py \
  "$CLI" "$SERVICE" "$PG_TEST_URL" --only="$STORE"
```

Hosted Linux timings, including service setup and job placement, remain
to be measured.

## Branch suite

The six branch jobs still run 104 commands. Worker 1 also handles the
MySQL and MariaDB work. Reserve 172 seconds for this in the planner.
For each command in tools/service_times.txt take the rounded median
of its pass lines in runs 52558708140, 52559615416 and 52560536310.
For each job subtract the sum of those observed seconds from job time.
The reservation is the rounded median across runs of the remainder
on worker 1 minus the median remainder on the other five workers.

Reassigning observed command seconds with each job's remainder fixed
changed the longest job from 336 to 290, 318 to 274 and 317 to 288
seconds. On 52566566073, excluded from the fit, the estimate was
274 to 270. These are scheduling estimates. All assignments matched
the output of the old and new planners. Unknown tests still run.

```sh
bash tools/kscript_tool.sh service_parts "$(cat tools/service_times.txt)" --serverSeconds 172
python3 -B tests/test_list.py
python3 -B tests/cut_release.py
```

The 34 scheduling and 46 release tests passed locally.
