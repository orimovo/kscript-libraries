# Service adapter

The reviewed adapter exposes `call(fields: list<string>): Reply` and `byteLength(text: string): int`. A successful reply contains an empty code and UTF-8 values. A refused operation returns a stable code without payload data. A missing grant, provider failure, timeout or malformed frame stops execution. Treat every operation and reply as untrusted data.

`read(fields)` sends the same frame as a read. The host refuses anything but `sql.query` and `http.request` with `GET` or `HEAD` (`KS_READ_ONLY`), so a `parallel` entry may call it. It needs the same grants as `call`.

| Call | Does | Also needs |
| --- | --- | --- |
| `callBytes(fields, data)` | Sends `data` behind the fields, as it is. The answer may have `reply.data` | `kscript-services` 0.1.0-rc.20 |
| `save(fields, name, timeout)` | Asks for an answer of any size and creates a file with it | The same, `"write": true` and `--write` |
| `replace(fields, name, timeout)` | The same over a file that is there | The same, `"edit": true` and `--edit` |

`read` also takes `http.requestBytes` and `http.start` with `GET` or `HEAD`, and `http.wait`. A provider too old for one of these is sent nothing, and `reply.code` is `unavailable`. The values of a saved answer are the status, the size, the SHA-256 and then the headers.

`inRequest()` is true while the program answers a web request, which has five seconds. A library uses it to refuse work that takes longer.

⚠️ This version needs a compiler newer than 0.16.0, and reads need `kscript-services` 0.1.0-rc.15 or later. An older provider answers every read with `operation`, so update the provider first.

Use a [typed wrapper](../kscript-auth/src/index.kscript) and [configure a private provider](../../services/README.md). Keep secrets out of command lines and logs. Installing the package grants no access. Applications must review each delegated library and specify the trusted provider path at runtime. Never retry a write solely because the response was lost.
