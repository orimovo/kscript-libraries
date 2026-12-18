# kscript/crypto

Declare `kscript/service` and `kscript/crypto` in the application with `"service": true` on the crypto dependency. Enable `"crypto": true` in the trusted provider's private `kscript-services.json`. Run with `--service /absolute/path/to/kscript-services`. These operations require no database.

```kscript
import "kscript/crypto" as crypto

let token = crypto.randomToken()
if token.length != 64 => throw Token "Expected a 256-bit token"
let digest = crypto.sha256("abc")
echo digest

let mac = crypto.hmacSha256("example-key", "seed:42")
if not crypto.verifyHmacSha256("example-key", "seed:42", mac) => throw Signature "Invalid signature"
```

`hashPassword(password)` accepts 1 to 1024 UTF-8 bytes and returns an Argon2id PHC string with a fresh 16-byte salt. The profile uses version 19, 19 MiB, two iterations, one lane and a 32-byte output. See the [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html). `verifyPassword(password, hash)` returns false for mismatches, malformed hashes and other profiles. Checking the profile before verification bounds the work requested by a hash.

`randomToken()` returns 32 bytes from the operating system as 64 lowercase hexadecimal characters. `sha256(text)` returns the lowercase hexadecimal digest of the exact UTF-8 input. Use the password functions for credentials.

`randomUrlToken()` returns 32 fresh bytes as 43 unpadded base64url characters, for links and URLs. It re-encodes `randomToken()` output in the library, so it needs no newer service binary. `auth` accepts only its own hexadecimal tokens.

`hmacSha256(key, message)` signs the UTF-8 bytes of `message` and returns 64 lowercase hexadecimal characters. `verifyHmacSha256(key, message, mac)` compares in constant time and returns false for a wrong or malformed `mac`, including uppercase hex. Both accept a key of 1 to 1024 bytes and a message of at most 65536 bytes, and throw `CryptoService` outside those limits. Keys are text, so pick a random one such as `randomToken()` output. They need `kscript-services` 0.1.0-rc.6 or later.

 Keep secrets out of source, logs and debugger views. Service failures stop execution.
