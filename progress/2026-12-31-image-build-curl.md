# The build stage of `server.recipe` has curl (kscript/server 0.7.4)

New projects keep no libraries in git, so `kscript build` in the image
downloads them, with `/usr/bin/curl`. The build stage installed only
`ca-certificates unzip`, and a build ended with "the newest library lists were
not fetched: curl cannot be started", then `KS_CATALOG`. It now installs curl.
The last stage had it already, which covers `develop: true`. Docker, Fly and
Kubernetes get their Dockerfile from this one recipe.

`providers/kscript-server/tests/stack.py` asserts it on the recipe text; it
failed before the fix. The repository has no test that runs Docker. Checked by
hand with KScript 0.24.0-rc.1, on the `--api` starter without its `.kscript`
folder, with this container's proxy settings added to the Dockerfile: the build
stage of 0.7.3 failed as above, that of 0.7.4 built the program, and the image
of `develop: true` fetched 18 libraries and listened with a read-only project.
