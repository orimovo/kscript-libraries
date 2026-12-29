# Two checks of deployment plans (15-031, 15-051)

A registry login may not use the variable of a build's folder or release, in `kscript/server` 0.7.2 and so in `kscript/fly` and `kscript/kubernetes`. `kscript/run` 0.11.6 leaves the count of `steps(deploy:)` to the CLI, which refuses more than 16 at `deploy --lock` (kscript-lang #608).
