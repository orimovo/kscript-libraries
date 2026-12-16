# kscript/crypto

Declare `kscript/service` and `kscript/crypto` in the application with `"service": true` on the crypto dependency. Enable `"crypto": true` in the trusted provider's private `kscript-services.json`. Run with `--service /absolute/path/to/kscript-services`. These operations require no database.

```kscript
import "kscript/crypto" as crypto

let token = crypto.randomToken()
assert(token.length == 64)
let digest = crypto.sha256("abc")
assert(digest == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
```

`hashPassword(password)` accepts 1 to 1024 UTF-8 bytes and returns an Argon2id PHC string with a fresh 16-byte salt. The profile uses version 19, 19 MiB, two iterations, one lane and a 32-byte output. See the [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html). `verifyPassword(password, hash)` returns false for mismatches, malformed hashes and other profiles. Checking the profile before verification bounds the work requested by a hash.

`randomToken()` returns 32 bytes from the operating system as 64 lowercase hexadecimal characters. `sha256(text)` returns the lowercase hexadecimal digest of the exact UTF-8 input. Use the password functions for credentials. Keep secrets out of source, logs and debugger views. Service failures stop execution.
