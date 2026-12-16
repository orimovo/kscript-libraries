# Inspect local and production plans

[The planner](plans.kscript) prints argument lists for a local job, a production build and a digest-pinned worker. It also derives a staging site from a typed `environment` block. The final two lines show which variable names are missing and how the staging site would run on loopback port 9090.

From the repository root, use a developer CLI with `KSCRIPT_ENV` unset. The [manifest](kscript.json) selects `plans.kscript` and keeps the planner dependency out of production.

```sh
app=$(mktemp -d)
cp -R examples/providers/. libraries/kscript-providers "$app/"
(cd "$app" && kscript run --env local --locked)
```

The [providers package](../../libraries/kscript-providers/README.md) builds these lists without fetching images, reading secrets or launching programs. Keep arguments separate and never paste a printed list into a shell.

Run `python3 -B tests/providers.py "$(command -v kscript)"` to check the locked VM, standalone, dependency exclusions, invalid inputs and a disposable site on loopback. The build needs Rust and a native linker. Docker is unnecessary.
