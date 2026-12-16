# kscript/storage

Group text files under a named disk folder within explicit read and write roots. Copy this folder and [kscript/io](../kscript-io/README.md) into the application. Declare `"kscript/storage": {"path": "kscript-storage"}` and `"kscript/io": {"path": "kscript-io"}` under `dependencies` in `kscript.json`.

```kscript
import "kscript/storage" as storage
import "kscript/io" as io

let notes = storage.disk("notes")
let text = io.readText(notes->path("first.txt"))
let write = notes->create("reply.txt", "Copied " + text)
if not io.writeText(write.path, write.text) => throw ExampleError "Unable to create reply"
```

Save as `main.kscript`. In a fresh project directory run the following shell commands.

```sh
mkdir -p input/notes output/notes
printf 'tea' > input/notes/first.txt
kscript lock main.kscript
kscript run main.kscript --read input --write output --locked
cat output/notes/reply.txt
```

The output is `Copied tea`. Repeating the write fails with `KS_EXISTS`. Omitting either grant fails with `KS_GRANT`. The application entry makes both calls to the reviewed adapter. The library builds a relative path or a `Write` value with `path` and `text` and performs no host calls itself.

## Scope and limits

Choose the disk folder in trusted code. Use `validKey(key)` on external names before calling `path` or `create`. Both functions recheck the disk folder and key, including caller-built disk records. Invalid names fail with `StorageError`. Keep authorization separate from name validation.

A disk folder is one segment. Keys allow 1–8 segments separated by forward slashes, up to 192 characters in total. Each segment is 1–64 ASCII letters, digits, dashes, dots or underscores. Leading and trailing dots, reserved device names, empty segments and traversal are rejected.

Prepare trusted stationary directories before use. The host rejects symlinks and restricts operations to regular UTF-8 files of at most 1 MiB. The checks cannot protect against concurrent directory replacement. Use distinct OS grants for isolation. This package omits creation of directories, binary transfer, modification, deletion, cloud buckets and signed URLs.

Run `python3 -B tests/portable.py /path/to/kscript` at the repository root to check both runtimes and denied operations. The symlink cases run on Unix.
