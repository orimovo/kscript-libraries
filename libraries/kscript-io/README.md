# Read and write UTF-8 text

Import `kscript/io` from an application with a declared local dependency. Grant each directory explicitly when running the application.

```kscript
import "kscript/io" as io

let text = io.readText("name.txt")
if not io.writeText("copy.txt", text) => throw Copy "Could not write copy.txt"
```

For a script named `copy.kscript` beside the [example manifest](../kscript.json), create its lock in a separate project copy. Run `kscript lock copy.kscript`, then `kscript run copy.kscript --read ./input --write ./output --locked`. Both directories must already exist. `writeText` creates a new file. An existing destination fails with `KS_EXISTS`.

Use relative filenames below the granted directory. The host checks the grant on each operation and rejects traversal and symbolic links. Keep the directory tree stationary during execution. The [web example](../web.kscript) only needs a read grant.
