# Working on KScript libraries

Keep packages independent. Each directory in `libraries/kscript-*` has its own `kscript.json`, entry point and explicit exports. Keep language rules, the data bridge and host permission checks in [kscript-lang](https://github.com/orimovo/kscript-lang). Put protocol behaviour and rendering here.

Check library changes with the KScript VM, application locks and standalone examples. A change must pass with the newest KScript release; see [tested and released on their own](README.md#tested-and-released-on-their-own). Never add `needs-newer-kscript.txt` to get past a fault of a library. Add negative cases for malformed input and undeclared effects. A package must never run install hooks, fetch code, assume ambient host permissions or interpolate untrusted data as code. Update documentation and review distribution pins when changing shipped packages. Keep KScript components usable without client scripts.

For a custom CI artifact, add a package-owned `ci/build.sh`. Keep build steps out of package install and command dispatch. Run `python3 -B tests/builds.py` and build the affected package into a fresh directory with `python3 -B tools/builds.py SLUG --output DIR`. Bump the manifest version before editing an already tagged package. Check existing tags with `python3 -B tools/releases.py` after committing. Only the gated release job publishes package tags.

## Security review

Assign a separate security reviewer when changing provider permissions, application authentication, database ownership, deployment, package trust or release workflows. Trace denied operations through the package, host and provider. Add a regression test for each corrected issue and record unverified platform or external-service behavior. Keep fixtures disposable, use private loopback or Unix sockets and exclude real secrets. Never run a candidate artifact with the release signing key.
