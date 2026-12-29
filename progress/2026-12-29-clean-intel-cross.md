# Clean Intel builds on Apple Silicon

The desktop, services and registry release builds now target Intel from
Apple Silicon. This extends the branch build policy to main and releases.
No change to native tests, locked release flags, clean targets or signing.
The Intel test worker also starts the two companion executables from the
same run. It copies them beside a temporary configuration, without keys.

On native Intel in 52500266555, Cargo reported 518s for desktop, 505s
for services and 31.55s for registry. Cross-builds in Preflight 52501995460
reported 187s, 149s and 10.8s respectively. These are different jobs,
not a controlled benchmark of the new release workflow. The new hosted
run and the actual native startup check are still to be measured.

Local checks on macOS included the following.

- `lipo -archs` and `xcrun vtool -show-build` on catalog/1294.1 and on
  Preflight 52501995460 artifacts 18136801267 and 18137235819 showed
  x86_64, minimum 10.12 and SDK 15.5 for all three binaries in each set.
  Inspected headers only. No downloaded executable ran.
- `python3 -B tests/test_pr_native.py` checks both accepted Mach-O
  metadata formats, rejected targets, a colocated configuration and
  mandatory startup with stand-ins. A stand-in failed when the service
  configuration was separate from the executable.
- `python3 -B tests/cut_release.py` checks the runner matrix, producer
  names, pre-digest ABI checks and clean build rules.
- `actionlint -shellcheck='' .github/workflows/{ci-companions,libraries}.yml`
  and `git diff --check`.
