# Retry a failed Scurry upload once

All 29 references in the ten workflows resolve to the full reviewed commit
of Scurry v0.3.0-beta.12. The release jobs, permissions and upload names
are unchanged. The cleanup and wait actions have identical source trees
in both releases.

Local checks passed with `python3 -B tests/cut_release.py` (39 cases) and
`python3 -B tests/test_upload_cleanup.py` (three cases). Actionlint reported
the same three ShellCheck findings in libraries.yml as the base commit.
The network timeout was not reproduced locally. The cleanup job runs on main.
