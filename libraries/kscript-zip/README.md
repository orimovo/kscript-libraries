# kscript/zip

Puts files into one archive. All of it is KScript, and the result is a `bytes` value to save, to send or to attach. It needs KScript 0.17.0.

```kscript
import "kscript/io" as io
import "kscript/zip" as zip

let files = [zip.file("notes/may.txt", "Three owls."), zip.file("birds.csv", "Owl,3\nRook,41\n")]
io.replaceBytes("may.zip", zip.bytes(files))
```

| Call | Gives |
| --- | --- |
| `zip.file(name, content)` | One file, from text or bytes. A `/` in the name makes a folder |
| `zip.bytes(files, date: "2026-05-03")` | The archive. Without a date each file has 1980-01-01, so the same files give the same bytes |

| Rule | Detail |
| --- | --- |
| Names | At most 255 letters. `..`, a `/` at the start, `\`, `:` and control characters are a `zip.ZipError`, so an archive cannot write outside its folder. A name that comes twice is one as well, and `Owl` and `owl` are the same |
| Size | 850,000 bytes and 1,000 files. A byte that is no text counts as one and a half. More is `zip.TooLarge` with `limit`, `found` and `unit` |
| Work | About 40 steps for a byte of text and 61 for another, of the 50 million a program has |
| Not here | Compression, passwords, and opening an archive |

A route sends one with `routes.bytes(made, "may.zip")`. [kscript/word](../kscript-word/README.md) makes its files with this package.

Tests: [zip.test.kscript](../../tests/zip.test.kscript) and [office.py](../../tests/office.py), where Python opens the archives.
