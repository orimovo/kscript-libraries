# A case is told why a socket takes nothing

`test.send`, `test.receive` and `test.close` of a socket that the site refused fail and give the status; before, the case said only that it failed. `test.send` on a closed socket fails (gap row C-66 of kscript-lang). The second needs a KScript that answers so; with an older one it passes silently, as before. `kscript/test` 0.3.2.

Checked: `python3 -B tests/socket_told.py` with a build of that change, on Linux.
