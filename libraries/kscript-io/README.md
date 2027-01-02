# Files and folders

`kscript/io` reads, creates and changes files, text or not, and lists, copies, moves and deletes files and folders. Only the application itself can use it.

```kscript
import "kscript/io" as io

let text = io.readText("name.txt")
if not io.writeText("copy.txt", text) => throw Copy "Could not write copy.txt"
```

Names start at the folder you grant when you run the script. There is no access without a flag.

```sh
kscript copy.kscript --read input --write output
```

| Flag | The script can |
| --- | --- |
| `--read DIR` | Read, list and look at what is in the folder |
| `--write DIR` | Create files and folders in it. Nothing that is there changes |
| `--edit DIR` | Create, and also replace, extend, move and delete in it |

`--edit` does not include reading. Give the same folder to `--read` for that. For settings and data of the program itself there are [folders of its own](#folders-of-your-program).

## Change files

```kscript
import "kscript/io" as io

let count = (io.readTextOrNull("count.txt") ?? "0")->trim()->toInt()
io.replaceText("count.txt", "{count + 1}")
io.appendText("log.txt", "run {count + 1}\n")
echo io.readText("log.txt")
```

```sh
kscript count.kscript --read data --edit data
```

`replaceText` writes the new text beside the file and gives it the name in one step, so nobody finds half a file, also after a crash or on a full disk. `writeText` and `copy` do the same for a new file. `appendText` adds to the file itself. A full disk can keep the first part of what it adds.

### Several programs, one file

| At the same time | What you can rely on |
| --- | --- |
| One replaces, others read | Each reads all of the old text or all of the new |
| Several append | Every text is kept, in one piece. Which comes first is open. A reader can see the start of a long one |
| Several create, copy or move a file to one name | One gets the name, the others `KS_EXISTS` |
| Several move or delete one file | One moves it, the others get `KS_FILE_MISSING`. `delete` gives `false` when it is gone |
| One appends, another replaces, moves or deletes | The added text can go with the old file |
| Two read a number, add one and replace it | ⚠️ One of the two is lost, as reading and replacing are two steps. Append a line for each, or use a [database](../kscript-database/README.md) |

| Where | |
| --- | --- |
| Linux and macOS | All of this, on a disk of the computer itself. On a network disk, texts that two computers append can mix |
| Windows | The same between KScript programs. ⚠️ Another program, such as an editor or a virus scanner, can hold a file so that nobody replaces, moves or deletes it. The call tries for a second and then stops with `KS_IO` |
| A disk such as exFAT | A new file can be there empty for a moment |

## A log file that starts anew

`appendRotating` appends like `appendText`, and first renames a file that is full or old:

```kscript fragment
io.appendRotating("app.log", line + "\n", maxBytes: 10000000, daily: true, keep: 14)
```

| Argument | Starts a new file |
| --- | --- |
| `maxBytes` | When the text would take the file past this size. A text longer than that still goes into one file |
| `daily` | When the file last changed on an earlier day, in UTC |
| `keep` | Not a reason: how many old files stay, 7 when left out |

The old file is named `app.log.rotated-20261224T090312121Z`, after its last change, or with the next number when that is not later than the newest old name. Only names of exactly that shape, after the name of your file, are deleted. The run needs `--read DIR` as well as `--edit DIR`, to see the size and the old files. `--read` and `--edit` must give the same folder, and the log is best in a folder of its own.

| `RotationRefused` with `code` | Why. Nothing is written or renamed |
| --- | --- |
| `folders` | `--read` and `--edit` give different folders |
| `listing` | The file is due, and the folder holds more than one listing can, so old files could not be found and deleted |

When two workers rotate at the same moment no line is lost, but a file can be started twice. With a low `keep` that can delete an old file sooner than you expect.

Send the lines of [`kscript/log`](../kscript-log/README.md) or of [`kscript/report`](../kscript-report/README.md) to such a file with your own call:

```kscript fragment
let entry = report.entry("Stock is low", level: "warn", fields: {left: 2})
io.appendRotating("errors.jsonl", entry->line() + "\n", daily: true, keep: 30)
```

The file that `--log-file` writes is not rotated by this: the host holds it open. Use a name of its own.

## A long file, line by line

One text holds up to 1 MiB. `io.lines` reads a longer file in parts, and the loop holds one part at a time.

```kscript
import "kscript/io" as io

var failed = 0
for line in io.lines("server.log") {
    if line->contains("failed") { failed += 1 }
}
echo failed
```

```sh
kscript count.kscript --read logs
```

- One line holds a little less than 1 MiB: its file's name and place count too.
- Lines end with `\n` or `\r\n`. A line end at the end of the file makes no empty line. An empty file has none.
- The loop ends where the file ended when it began, also when something is added meanwhile. A second loop starts at the first line again.
- `KS_FILE_CHANGED`: the name belongs to another file now, or the file became shorter.
- A script ends with `KS_STEP_LIMIT` after 50,000,000 steps. The loop above takes about 12 for each line. For a file of millions of lines give more with `--steps N --deadline SECONDS`.

## Pictures, PDFs and other bytes

A file that is not UTF-8 text is read and written as [`bytes`](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#bytes).

```kscript
import "kscript/io" as io

let picture = io.readBytes("cat.png")
if not io.writeBytes("copy.png", picture) => throw Copy "Could not write copy.png"

// One value holds up to 1 MiB. Copy a larger file in parts.
let size = io.info("film.mp4")?.size ?? 0
var at = 0
while at < size {
    io.appendBytes("backup.mp4", io.readBytes("film.mp4", from: at, length: 1048576))
    at += 1048576
}
echo io.info("backup.mp4")?.size
```

```sh
kscript copy.kscript --read data --edit data
```

Pass bytes to another library as they are, or as text with `->toBase64()`.

## Look around

```kscript
import "kscript/io" as io

let found = io.list(pattern: "*.txt", deep)
for file in found.items { echo "{file.name}: {file.size} bytes" }
if found.more { echo "There are more." }

io.createFolder("old/may")
for file in found.items {
    if not file.folder { io.move(file.name, "old/may/" + file.name->replace("/", "-")) }
}
echo io.delete("old", all)
```

| Call | Result |
| --- | --- |
| `readText(name)` | The text |
| `readTextOrNull(name)` | The text, or null when nothing has the name |
| `lines(name)` | The lines, for a `for` loop |
| `readLines(name)` | The lines as a list, without line ends. The file is read as one text |
| `writeText(name, text)` | Creates a file. `true` |
| `replaceText(name, text)` | Replaces or creates a file |
| `appendText(name, text)` | Adds to a file or creates it |
| `appendRotating(name, text, maxBytes?, daily = false, keep = 7)` | The same, and [starts a new file](#a-log-file-that-starts-anew) when it is full or old. Needs `--read` and `--edit` |
| `readBytes(name, from = 0, length?)` | The bytes, or a part of them |
| `readBytesOrNull(name)` | The bytes, or null when nothing has the name |
| `writeBytes`, `replaceBytes`, `appendBytes` | As for text, with bytes |
| `exists(name)` | Whether a file or a folder has the name |
| `isFile(name)`, `isFolder(name)` | Which of the two has the name. False for a free name |
| `info(name)` | `Info` with `name`, `folder`, `size` in bytes and `changed` in milliseconds since 1970, or null |
| `created(name)` | When it was made, in the same milliseconds, or null |
| `list(folder = "", pattern = "*", deep = false)` | `Listing` with `items` as `Info`, `more` and `skipped` |
| `createFolder(name)` | Makes a folder and those it is in. `false` when it was there |
| `copy(from, to)` | Copies a file or a whole folder |
| `move(from, to)` | Moves or renames a file or a folder |
| `delete(name, all = false)` | Deletes a file or an empty folder, with `all` also a full one. `false` when nothing has the name |

- A listing is sorted. A folder comes before what is in it. In `pattern`, `*` stands for any text and `?` for one character of the last part of a name.
- A listing holds about 6,000 files and folders, fewer when their names are long. `more` is true when it ends early. The limit counts what was looked at, not what fits the pattern.
- A name can hold control characters. Print names that others chose with `terminal.text(file.name)` of [kscript/terminal](../kscript-terminal/README.md).
- `copy` and `move` refuse a name that is taken. Delete it first.
- `skipped` counts links, special files, names that no call accepts and, on Linux and macOS, folders inside that the system does not let you list.
- `copy` of a folder throws `NotCopied` before it creates anything when a listing of it would skip something, such as a link, or would not hold all of it. When it stops later, such as on a full disk, what it copied stays.

## Folders of your program

`io.app` gives a folder that the system keeps for your program, wherever it is started. The first call makes it.

```kscript
import "kscript/io" as io

let settings = io.app("config")
let theme = settings->readOrNull("theme.txt") ?? "light"
settings->replace("theme.txt", theme)
io.app("logs")->append("notes.log", "started with {theme}\n")
echo settings.path
```

```sh
kscript notes.kscript --app-data
```

| `io.app(..)` | For | macOS | Linux |
| --- | --- | --- | --- |
| `"config"` | Settings | `~/Library/Application Support/NAME` | `~/.config/NAME` |
| `"data"` | What the person made | The same folder | `~/.local/share/NAME` |
| `"state"` | Such as the last window | The same folder | `~/.local/state/NAME` |
| `"cache"` | What can be made again | `~/Library/Caches/NAME` | `~/.cache/NAME` |
| `"logs"` | Logs | `~/Library/Logs/NAME` | `~/.local/state/NAME/logs` |

On Windows `config` is in `%APPDATA%\NAME` and the others are in `%LOCALAPPDATA%\NAME`.

⚠️ On macOS `config`, `data` and `state` are one folder. Do not use one file name for two of them. Elsewhere a folder can be inside another one, such as `logs` in `state` on Linux: a list of `state` shows it, and `delete("logs", all: true)` there removes the logs.

| Call | Result |
| --- | --- |
| `.path` | Where the folder is, to show it |
| `->read(name)`, `->readOrNull(name)` | The text of a file |
| `->bytes(name, from = 0, length?)` | The bytes, or a part of them |
| `->lines(name)` | The lines, for a `for` loop |
| `->write(name, text)`, `->writeBytes(name, data)` | Creates a file. A name that is taken is refused |
| `->replace(name, text)`, `->replaceBytes(name, data)` | Replaces or creates a file in one step |
| `->append(name, text)` | Adds to a file or creates it |
| `->exists`, `->info`, `->list`, `->createFolder`, `->move`, `->delete` | As the calls above |
| `->copy(from, to)` | Copies one file |

- NAME is the `name` in `kscript.json`, such as `acme/notes`. Without a name there it is `kscript/` and the file name of the script, so two scripts called `notes.kscript` share a folder. `main.kscript` and `index.kscript` need the name in `kscript.json`: `KS_APP_NAME`.
- A folder with files is yours only with the empty file `.kscript-app` in it. Without it you get `KS_APP_FOLDER`, and nothing in the folder changes. Did you put your files back from a backup that left it out? Make that file again.
- Two starts of a program share the folders. See [several programs, one file](#several-programs-one-file).
- `KSCRIPT_APP_DATA=/absolute/folder` puts all five below that folder instead. Choose a folder that nobody else can write to.
- `kscript test --app-data` gives each test file empty ones and deletes them afterwards.

### A scratch folder

For files that are gone afterwards, make a folder of this run in `cache` and delete it in `finally`. It needs no folder of the person, only `--app-data`.

```kscript
import "kscript/io" as io
import "kscript/random" as random

let cache = io.app("cache")
let scratch = "scratch/{random.uuid()}"
cache->createFolder(scratch)
try {
    cache->write("{scratch}/part.txt", "tea")
    echo cache->read("{scratch}/part.txt")
} finally {
    cache->delete(scratch, all)
}
```

`"{cache.path}/{scratch}"` is its full path, for a program that you start. A run that is killed leaves its folder. It is in `cache`, so the system or `cache->delete("scratch", all)` removes it.

## Settings a person changes for themselves

Keep the project's values in a [settings block](https://github.com/orimovo/kscript-lang/blob/main/docs/settings.md), and lay the person's own file over them. Read the file again to take up a change.

```kscript
import "kscript/io" as io
import "kscript/settings" as settings

settings App {
    theme: string = "light"
    perPage: int = 20
}
interface Prefs { theme: string, perPage: int }

let folder = io.app("config")
let saved = folder->readOrNull("settings.json") ?? '{}'
let own: map = saved->parseJson()
let prefs: Prefs = App->merge(own)
echo "{prefs.theme} {prefs.perPage}"

folder->replace("settings.json", own->set("theme", "dark")->toJson())
```

| The person's file | What you get |
| --- | --- |
| None, or `{}` | The project's values |
| Some of the fields | Theirs for those, the project's for the rest |
| A key that `Prefs` does not have | Ignored |
| A wrong type, an empty or a broken file | `Type`. `catch Type` to go on with the project's values |

⚠️ Put no secret and no path in `Prefs`: the person writes the file. It changes values only, never what the program may do. That comes from the flags alone. `replace` swaps the file in one step, so no reader sees half of it.

## When a call is refused

These stop the script. Use `readTextOrNull` when a file may be missing: another program can delete it after a test with `exists`.

| Code | Reason |
| --- | --- |
| `KS_GRANT` | No flag for this, a name outside the folder, a link, or on Linux and macOS a folder that the system does not let you list |
| `KS_EDIT` | The call changes something and there is only `--write` |
| `KS_EXISTS` | The name is taken |
| `KS_FILE_MISSING` | Nothing has the name, or its folder is missing |
| `KS_NOT_EMPTY` | `delete` of a full folder without `all` |
| `KS_FILE_CHANGED` | `lines` of a file that was replaced or became shorter during the loop, or a name that other programs change without a pause for a second |
| `KS_IO` | The disk refused, or on Windows another program holds the file |
| `KS_UTF8` | `readText` or `lines` of a file that is not UTF-8 text |
| `KS_VALUE_LIMIT` | A text or a part over 1 MiB, a line of nearly 1 MiB, or a copy over 64 MiB |

Links, hard links and special files are never followed, read or changed. The [rules of the host](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#changing-files) say what it checks and what it cannot prevent.

Needs a compiler newer than 0.16.0. An older one rejects this package.

Check: `python3 -B tests/io_files.py /path/to/kscript`.
