# Full Linux services on Scurry

Full CI plans once, executes ten service shards and verifies one successful timing per test ID. The verifier and the release gates wait for the independent VM and standalone relay job. It starts after the native binaries are ready and retains the real 295–320 second idle assertion. This assertion sets a lower bound above the proposed three-minute full CI target.

The 99 original command names matched the passing service logs in [run 52124000496](https://github.com/orimovo/kscript-libraries/actions/runs/52124000496). The eleven generator groups now run individually with their own temporary directories. Their seed is the historical 227 seconds divided equally until verified timings replace it. The other 98 names remain unchanged, including the Docker and nested-loop checks. Each runner owns its PostgreSQL socket and private data directory. Scurry receives successful measurements only after the service script and cleanup complete.

Local checks passed with `python3 -B tests/cut_release.py`, `python3 -B tests/test_list.py`, `python3 -B tests/builds.py`, `actionlint .github/workflows/libraries.yml` and `git diff --check`. The hosted service timings and actual PostgreSQL, Docker and relay checks need a full workflow run. Branch and language compatibility keep their original script selection.
