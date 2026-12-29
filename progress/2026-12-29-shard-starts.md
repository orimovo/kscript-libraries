# Start worker groups when their host is ready

[Run 52500266555](https://github.com/orimovo/kscript-libraries/actions/runs/52500266555)
spent 2,214 seconds across fourteen service workers waiting for inputs.
The Linux host finished at 149 seconds and the companion at 194 seconds.
Start the service workers after the host so that their Redis and compiler
setup can still overlap the companion. Start the four macOS package workers
after their shared host produces its Scurry plan. Keep the same catalogue,
artifact checks, test partitions and receipt verification.

The dependency tests failed with the old schedule. On the new schedule,
`/usr/bin/python3 -B tests/cut_release.py` passed 41 tests and
`/usr/bin/python3 -B tests/compilers.py` passed 30.
`actionlint -shellcheck='' .github/workflows/libraries.yml` passed.
ShellCheck reported the same three existing warnings on the parent and
the branch. Compare queue delay, setup time, wait minutes and all worker
receipts on GitHub. These local tests do not measure runner availability.
