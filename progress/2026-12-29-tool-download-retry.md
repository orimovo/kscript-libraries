# The download of the pinned KScript is tried again after a lost connection

`tools/kscript_tool.sh` asked for three retries, but `curl` does not count a connection lost while receiving (exit 56) among the errors to retry. A macOS package shard failed that way on main. It now passes `--retry-all-errors`. The archive is still checked against its SHA-256 before use.

Check: against a local server that resets the first connection, `curl --retry 3` ends with 56 after one request, and with `--retry-all-errors` succeeds on the second.
