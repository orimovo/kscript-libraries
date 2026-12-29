# Run macOS package worker 0 on the producer

In [run 52553776500](https://github.com/orimovo/kscript-libraries/actions/runs/52553776500)
the macOS host published its bundle at 44 seconds. Worker 0 entered Scurry
at 65 seconds, finished at 188 seconds and held up verification until 199
seconds. The 21-second gap includes setup and download time. It is an upper
bound on the saving for that run.

Keep three native workers and request three Macs instead of four. Verify the
discovered compiler before building. Save the producer's Scurry directory
and download the same attempt's bundle into a fresh worker directory. Test
a separate extraction, leaving host build outputs intact. The remote workers
start after discovery. They may spend more runner minutes waiting on cold
builds. They check the producer and catalogue jobs and time out after 20
minutes. On retries they wait for both jobs to succeed. Rerun the entire
workflow to keep all three receipts on one attempt. The signed native build
recipe still includes the full parent workflow, so the first main run with
this change must rebuild those binaries.

Local checks with PyYAML and the pinned tool archive passed. Run
`python3 -B tests/NAME.py` for `cut_release`, `compilers`, `test_pr_host`,
`test_signed_native`, `test_package_schedule` and `test_list`. The nested
service-list fixture now uses the existing verified archive cache. Local
Scurry 569cb4c with stand-in commands scheduled and verified 52 commands
across three shards and rejected a missing worker 0 receipt. Actionlint
passed on both workflows with ShellCheck disabled. ShellCheck reported
the same three existing warnings as the parent.

Check hosted timing, runner minutes and all native tests on warm and cold
runs. The local replay did not execute those tests or contact Actions.
