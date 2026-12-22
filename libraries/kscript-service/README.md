# Service adapter

The reviewed adapter exposes `call(fields: list<string>): Reply` and `byteLength(text: string): int`. A successful reply contains an empty code and UTF-8 values. A refused operation returns a stable code without payload data. A missing grant, provider failure, timeout or malformed frame stops execution. Treat every operation and reply as untrusted data.

`read(fields)` sends the same frame as a read. The host refuses anything but `sql.query` and `http.request` with `GET` or `HEAD` (`KS_READ_ONLY`), so a `parallel` entry may call it. It needs the same grants as `call`.

⚠️ This version needs the KScript release after 0.11.0 and `kscript-services` 0.1.0-rc.15 or later. An older provider answers every read with `operation`, so update the provider first.

Use a [typed wrapper](../kscript-auth/src/index.kscript) and [configure a private provider](../../services/README.md). Keep secrets out of command lines and logs. Installing the package grants no access. Applications must review each delegated library and specify the trusted provider path at runtime. Never retry a write solely because the response was lost.
