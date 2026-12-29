# Follow Scurry releases

All 33 Scurry uses now follow @latest, including exchange and cleanup.
The moving tag gives Scurry releases the existing permissions of each
job. A comparison with 6850669 across all 29 GitHub YAML files found
only the Scurry refs and their version comments changed.

The new policy check failed on the old commit pins. Run python3 -B
tests/cut_release.py with PyYAML to check all workflows and composite
actions, including rejection of branch names and mixed versions.
All 43 cases passed. The host, native, signed-source, signed-native,
upload-cleanup and compiler test suites also passed. Actionlint with
ShellCheck disabled passed on the changed workflows. Full lint reported
the same two SC2035 and one SC2001 warnings as the base.
