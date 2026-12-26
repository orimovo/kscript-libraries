# Files in a bucket

`kscript/bucket` keeps files on Amazon S3 or a server that speaks its API, such as RustFS, MinIO or Cloudflare R2. The [provider](../../services/README.md#buckets) holds the key and signs each request, so the program never sees it.

The operator names each bucket in `kscript-services.json` beside the provider, mode 0600:

```json
{"buckets": {"files": {"origin": "https://s3.eu-west-2.amazonaws.com", "region": "eu-west-2",
  "bucket": "shop-files", "keyId": "AKIA...", "secretFile": "/etc/shop/s3-secret"}}}
```

The application's `kscript.json`:

```json
{"schemaVersion": 1, "dependencies": {
  "kscript/bucket": {"path": "kscript-bucket", "service": true},
  "kscript/service": {"path": "kscript-service"}
}}
```

```kscript
import "kscript/bucket" as bucket

let files = bucket.open("files")
files->put("notes/first.txt", "Tea")
echo files->read("notes/first.txt")
for item in files->list("notes") { echo "{item.key} {item.size}" }
files->move("notes/first.txt", "notes/done.txt")
echo files->link("notes/done.txt", expires: 1h)
files->delete("notes/done.txt")
```

Run it with `--service /absolute/path/to/kscript-services`.

## What there is

| Call | Result |
| --- | --- |
| `bucket.open(name = "files", timeout = 5m)` | The bucket of that name in the settings. `timeout` is for `download` |
| `put(key, text, type = "")`, `putBytes(key, data, type = "")` | Stores up to 1 MiB, over a file that is there. The type comes from the end of the key |
| `read(key)`, `readBytes(key)` | The contents, or null when there is no such file |
| `info(key)`, `exists(key)` | `Item` with `size`, `type` and `modified` (UTC), or null |
| `list(folder = "", deep = false, limit = 1000)` | Items, folders first. `limit` up to 10,000 |
| `createFolder(name)`, `deleteFolder(name)` | An empty folder. Every file below a folder, and says how many |
| `delete(key)`, `copy(from, to)`, `move(from, to)` | `move` is a copy and a delete |
| `create()` | Makes the bucket. False when it is there |
| `link(key, expires = 10m)`, `uploadLink(key, expires = 10m)` | An address that reads, or takes a `PUT` of, this one file without the key. Up to 7 days |
| `upload(key, pieces, type = "")` | [A file of any size](#large-files) into the bucket |
| `download(key, to, maxBytes = 64 MiB)`, `downloadOver(…)` | [A file of any size](#large-files) into a folder, and its size |

⚠️ Whoever has a link has the file until it expires. A link names the key id, never the secret.

⚠️ An upload link fixes neither the size nor the type of the file, so its holder chooses both.

⚠️ Every package with `"service": true` can use every configured bucket and make links that last up to 7 days.

## Large files

`upload` asks for the file piece by piece. `download` writes it straight into the folder of `--write`.

```kscript
import "kscript/bucket" as bucket
import "kscript/io" as io

let files = bucket.open("files")
echo files->upload("film.mp4", fn(from: int) => io.readBytes("film.mp4", from: from, length: 1048576))
echo files->download("film.mp4", "copy.mp4", maxBytes: 2000000000)
```

```json
{"schemaVersion": 1, "dependencies": {
  "kscript/bucket": {"path": "kscript-bucket", "service": true, "write": true, "handlers": true},
  "kscript/io": {"path": "kscript-io"},
  "kscript/service": {"path": "kscript-service"}
}}
```

```sh
kscript run main.kscript --service /absolute/path/to/kscript-services --read in --write out
```

| Right | For |
| --- | --- |
| `"handlers": true` and `--read` | `upload` calls your function, which reads your file |
| `"write": true` and `--write` | `download`. `downloadOver` needs `"edit": true` and `--edit` |

## When it does not work

Each call throws `bucket.BucketError` with a `code`.

```kscript
import "kscript/bucket" as bucket

try {
    bucket.open("files")->copy("missing.txt", "copy.txt")
} catch bucket.BucketError as e {
    echo e.code
}
```

| `code` | Meaning |
| --- | --- |
| `missing`, `bucket` | No such file, or no such bucket |
| `key` | The server refuses the key id or the secret |
| `denied` | The key may not do this, or no `buckets` in the settings |
| `unknown` | No bucket of this name in the settings |
| `region`, `clock` | Wrong `region` in the settings, or this machine's clock is off |
| `exists` | `download` onto a name that is taken |
| `input`, `limit`, `encoding` | A key that is not allowed, more than 1 MiB as one value, or `read` of a file that is not text |
| `timeout`, `network`, `tls`, `busy` | The server did not answer, or asks you to slow down |
| `taken`, `gone`, `refused`, `protocol` | The bucket name belongs to someone else, a lost upload, another refusal, an unknown answer |

## Limits

- Each request to the server has 4.5 s, and a page has 4 s. `upload` sends parts of 8 MiB, so it needs about 2 MiB a second. `download` has its own `timeout`.
- A key has up to 1,024 bytes, does not start with `/` and has no part `.` or `..`.
- A file that the server stored with a `Content-Encoding` is `encoding`.
- An upload that the program did not finish can stay on the server as parts. Set a lifecycle rule that removes unfinished multipart uploads.
- A `parallel` entry cannot call a bucket. Requests are addressed as `origin/bucket/key`.
- Not here: access rules, versions, metadata, tags and temporary session tokens.

This needs `kscript-services` 0.1.0-rc.33. Check: `python3 -B tests/bucket.py KSCRIPT SERVICE`, against a loopback server that checks each signature. Real S3, RustFS and MinIO are not tried yet.
