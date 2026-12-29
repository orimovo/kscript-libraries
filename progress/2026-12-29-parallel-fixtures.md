# Overlap independent tests on the existing Linux runners

[Main run 52516725724, attempt 2](https://github.com/orimovo/kscript-libraries/actions/runs/52516725724/attempts/2)
took 160 seconds in the Linux package script. Move manuals and examples into
the shorter transfer group. Keep the same four groups and the same 52 commands.
The ecosystem recorder, sharded schedules and non-Linux jobs keep their order.

Run selected independent fixtures in parallel within the fourteen service
workers. Each group gets its own private PostgreSQL socket, data files,
selection and timing file. Keep Redis launchers, Docker tests and the two
new-project port probes in the same group. Both groups must succeed before
returning any Scurry receipt. Stable editor jobs still share a writable
catalogue and run serially.

Run `python3 -B tests/test_list.py` and `python3 -B tests/test_package_schedule.py`.
The regression tests cover the worker barrier, recorder order, duplicate
assignments and propagation of failures on each side. Check the 187 service
commands, 52 package commands and elapsed time against the hosted run.
