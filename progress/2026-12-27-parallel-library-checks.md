# Start library checks sooner

In [full run 52148362565](https://github.com/orimovo/kscript-libraries/actions/runs/52148362565), the macOS package step took 261 seconds. The native failure log check took 92 seconds, then the reload check took 41. They now start together, with the same four groups already used on Linux and Windows. The compatibility recorder and named test parts keep their original order.

Windows and Apple silicon now build the desktop release alongside Clippy and the tests in separate target directories, as Intel macOS does. Staging waits for both. The test compiler for packages and services keeps 16 codegen units and disables link-time optimisation. The shared cache uses a new key. Only main saves dependencies. Published programs and the deployed cost measurement retain their release settings.

The six service workers started 183 seconds into that run. Their Debian build now starts alongside discovery and pulls the pinned image during Rust setup. The workers and program checks still require the checked binaries and catalogue. Worker 1 still runs the real pairing and five-minute idle checks in both execution modes. The idle check alone exceeds three minutes.

Local checks on macOS passed with these commands. The scheduling tests use stand-ins and check the command lists, overlap and failure paths. Full platform timings and runner minutes need a queue run.

```sh
actionlint .github/workflows/{libraries,branch,quick}.yml
for test in cut_release test_list test_package_schedule builds compilers; do
  python3 -B "tests/$test.py" || exit 1
done
```
