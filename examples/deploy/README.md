# Preview staging and production

[The environment definition](environments.kscript) uses a typed [providers block](../../libraries/kscript-providers/README.md) to derive staging from production. Both use a placeholder worker digest. Only the project name and the loopback port differ. The [Docker package](../../libraries/kscript-docker/README.md) turns each target into a Compose plan.

From the repository root, stage the two pinned packages under the paths in [kscript.json](kscript.json). Use a developer CLI with `KSCRIPT_ENV` unset.

```sh
app=$(mktemp -d)
cp -R examples/deploy/. "$app/"
mkdir "$app/libraries"
cp -R libraries/kscript-docker libraries/kscript-providers "$app/libraries/"
(
  cd "$app" &&
  kscript run --env dev --locked &&
  kscript deploy --list &&
  kscript deploy --env staging --plan &&
  kscript deploy --env production --plan
)
```

The locked run builds both typed environments silently. The two top-level blocks register their literal names with the Docker provider. The list shows the file and package for each target. Each `--plan` command prints a JSON object with a Compose document in `input`. Look for `127.0.0.1:8081:8081` in staging and `127.0.0.1:8080:8080` in production. These commands never invoke Docker or access a registry.

After editing the example, review the changed sources and refresh the [command lock](kscript.command-deploy.lock) with `kscript deploy --lock`. The [development lock](kscript.dev.lock) for ordinary runs and builds is separate. Refresh it with `kscript lock environments.kscript --env dev` when dependencies change.

Run `python3 -B examples/deploy/check.py "$(command -v kscript)"` to check the locked VM, standalone and both command plans. The test also verifies invalid target names, production exclusion and package drift. Building the executable needs Rust and a native linker.
