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

| A hash that you moved here | Call |
| --- | --- |
| Check it at sign-in | `verifyOldPassword(password, hash)`: also Argon2id and Argon2i of another system, up to `m=65536`, `t=4`, `p=4`. Not bcrypt: that is read only [for accounts that you import](../kscript-auth/README.md#accounts-of-another-system) |
| Renew it | When `needsRehash(hash)` is true after a correct password, store `hashPassword(password)` |

`randomToken()` returns 32 bytes from the operating system as 64 lowercase hexadecimal characters. `sha256(text)` returns the lowercase hexadecimal digest of the exact UTF-8 input. Use the password functions for credentials.

`sha256Bytes(data)` is the digest of bytes, so `crypto.sha256Bytes(io.readBytes("logo.png"))` hashes a binary file. One read gives at most 1 MiB. It needs `kscript-services` 0.1.0-rc.54 or later.

`randomUrlToken()` returns 32 fresh bytes as 43 unpadded base64url characters, for links and URLs. It re-encodes `randomToken()` output in the library, so it needs no newer service binary. `auth` accepts only its own hexadecimal tokens.

`hmacSha256(key, message)` signs the UTF-8 bytes of `message` and returns 64 lowercase hexadecimal characters. `verifyHmacSha256(key, message, mac)` compares in constant time and returns false for a wrong or malformed `mac`, including uppercase hex. Both accept a key of 1 to 1024 bytes and a message of at most 65536 bytes, and throw `CryptoService` outside those limits. Keys are text, so pick a random one such as `randomToken()` output. They need `kscript-services` 0.1.0-rc.6 or later.

## Older hashes, and webhooks

```kscript
import "kscript/crypto" as crypto

let mac = crypto.hmac("webhook-secret", "body", hash: crypto.Hash.sha1, base64: true)
if not crypto.verifyHmac("webhook-secret", "body", mac, hash: crypto.Hash.sha1, base64: true) => throw Signature "Invalid signature"
echo crypto.sha512("abc")
echo crypto.legacyMd5("ann@example.org")
```

| Function | Gives |
| --- | --- |
| `sha512(value)` | 128 hexadecimal characters |
| `hmac(key, message, hash: crypto.Hash.sha256, base64: false)` | The HMAC with `sha1`, `sha256` or `sha512`, in hexadecimal or base64 |
| `verifyHmac(key, message, mac, hash:, base64:)` | True when `mac` fits, compared in constant time. Hexadecimal is lowercase |
| `legacyMd5(value)`, `legacySha1(value)` | The old digests |

⚠️ `legacyMd5`, `legacySha1` and `Hash.sha1` are only to talk to old systems, never for passwords or signatures of your own.

## Encrypt a value you must read again

```kscript fragment
import "kscript/crypto" as crypto

settings Shop { secretKey: hidden string }

let sealed = crypto.encrypt(Shop.secretKey->reveal(), token, context: "user:{user.id}")
let again = crypto.decrypt(Shop.secretKey->reveal(), sealed, context: "user:{user.id}")
```

| Function | Does |
| --- | --- |
| `encryptionKey()` | A new key: 43 characters, `hidden`, so it stays out of output and JSON |
| `encrypt(key, value, context: "")` | `v1.` and the value under AES-256-GCM, with a fresh random nonce |
| `decrypt(key, sealed, context: "")` | The value. `key` is one key or a list of up to 8, newest first, while you change keys |

Make the key once with `echo crypto.encryptionKey()->reveal()`, put that line in `.env` and keep a copy: without it nothing opens again.

`context` says where the value belongs, such as `"user:7:token"`: a copy in another place does not open. A changed value, another key and another context all throw the same `CryptoDecrypt`. A value holds up to 65,536 bytes and a context 1,024. Change the key long before it has sealed 4,000 million values. For passwords use `hashPassword`, which nobody can turn back.

## ES256 and RS256 keys

```kscript
import "kscript/crypto" as crypto

let pair = crypto.keyPair()
let signature = crypto.sign(pair.privateKey->reveal(), "header.claims")
if not crypto.verify(pair.publicKey, "header.claims", signature) => throw Signature "Invalid signature"
echo crypto.thumbprint(pair.publicKey)
```

| Function | Gives |
| --- | --- |
| `keyPair()` | A new P-256 pair as PEM. `privateKey` is `hidden` |
| `sign(privateKey, message)` | ES256 for a P-256 key, RS256 for an RSA key, in base64url as a web token holds it |
| `verify(publicKey, message, signature)` | True when it fits. The key decides the algorithm, never a token's header |
| `publicKey(privateKey)` | The public PEM |
| `jwk(publicKey)`, `publicKeyFromJwk(jwk)` | To and from a JSON web key, such as one of a JWKS address. A `use` other than `sig` is refused |
| `thumbprint(publicKey)` | The thumbprint of RFC 7638 |
| `certificateRequest(privateKey, names)` | A certificate request (PKCS #10) for up to 100 host names |

Never use a signature as a unique id: one message can have more than one signature that verifies. Store an id of your own.

Keys are PEM text: `PRIVATE KEY`, `EC PRIVATE KEY` or `RSA PRIVATE KEY`, and `PUBLIC KEY` or `RSA PUBLIC KEY`. A settings file may hold one on a line with `\n` for the line ends. `jwk` and `thumbprint` take an Ed25519 key too. RSA keys are read, not made: 2048 to 4096 bits to sign, up to 8192 to verify. A key of another kind or size throws `CryptoService`.

Sealed values and these keys need `kscript-services` 0.1.0-rc.34 or later.

## Signed tokens of another system

A JSON web token (JWT) that another service signed, such as a webhook or an API key with an end.

```kscript
import "kscript/crypto" as crypto

fn who(token: string, secret: hidden string): string {
    let found = crypto.readJwt(token, secret, crypto.JwtAlgorithm.hs256, audience: "shop")
    return "{(found?.claims ?? {})->get("sub", "nobody")}"
}

echo who("not a token", crypto.encryptionKey())
```

| You want | Write |
| --- | --- |
| Check an RS256 or ES256 token | `crypto.readJwt(token, publicKeyPem, crypto.JwtAlgorithm.rs256)` |
| When it ends | `found.expiresAt`, in Unix seconds, or null for no end |
| Whether it ran out | `allowExpired: true`, then `found.expired`. Without it a token that ran out is null |
| The sender and the receiver | `issuer: "https://id.example.com"`, `audience: "shop"` |

- ⚠️ You choose the algorithm. A token with another one is null, so is `none`.
- An `hs256` secret has 32 characters or more. A key that does not fit the algorithm throws `CryptoService`.
- A token is at most 8192 characters. `crit` in its header is refused.

## Signed links

A signed link cannot be changed. Anyone who has it can open it, until it runs out.

| Function | Does |
| --- | --- |
| `signLink(link, key, expires?)` | Adds `signature=`, and `expires=` when `expires:` such as `1h` is given |
| `validLink(link, key)` | Whether the link is as signed and has not run out |

`link` is a path and query of your site, such as `/invoices/7`, without `#`, `signature` or `expires`. It starts with one `/`: `//host` is another site and is refused. Give `validLink` the address as it was sent, `request->target()`. The key has at least 32 characters and belongs in a hidden setting. The [HTTP guide](https://github.com/orimovo/kscript-lang/blob/main/docs/http.md#links-that-cannot-be-changed) has a whole example. Check: `python3 -B tests/signed_links.py /path/to/kscript /path/to/kscript-services`.

## Ed25519 signatures

```kscript
import "kscript/crypto" as crypto

let pair = crypto.ed25519KeyPair()
let signature = crypto.signEd25519(pair.privateKey, "hello")
if not crypto.verifyEd25519(pair.publicKey, "hello", signature) => throw Signature "Invalid signature"
if crypto.verifyEd25519(pair.publicKey, "hellO", signature) => throw Signature "Accepted a changed message"
```

| Function | Returns |
| --- | --- |
| `ed25519KeyPair()` | `Ed25519KeyPair` with a fresh `publicKey` and `privateKey` |
| `signEd25519(privateKey, message)` | `Ed25519Signature`, 88 base64 characters |
| `verifyEd25519(publicKey, message, signature)` | `bool` |

| Type | Format |
| --- | --- |
| `Ed25519PublicKey` | `ssh-ed25519 BLOB [comment]` text, or the 32 raw bytes in standard base64 (44 characters) |
| `Ed25519PrivateKey` | The 32-byte seed in standard base64 (44 characters) |
| `Ed25519Signature` | 64 bytes in standard base64 with padding |

Messages are UTF-8 text of at most 65536 bytes. Verification follows RFC 8032 (checked against its test vectors 1 and 2, the ones with text messages). A public key that is a small-order point (the eight points of order dividing 8, in every canonical and non-canonical encoding) is refused with `input`, like any malformed key, because it verifies a forged signature for every message. A signature whose R is a small-order point is `false`.

| Input | Result |
| --- | --- |
| Changed message, a different key, or a changed signature | `false` |
| Signature that is not 64 bytes of standard base64 | `false` |
| Public key that is malformed, non-canonical base64, the wrong length, over 1024 bytes or another key type (`ssh-rsa`, `ecdsa-…`) | `CryptoService`, with no input in the error |
| Private key that is malformed or the wrong length | Refused by the type (`KS_REFINEMENT`) or `CryptoService` |
| Message over 65536 bytes | `CryptoService` |

Signing is for applications and test fixtures. A relay only verifies. Needs `kscript-services` 0.1.0-rc.12 or later.

⚠️ `privateKey` is a secret. The package and service never log it or echo it in an error, but your script can: do not `echo` a key pair, keep keys out of source and load them from a secret store. The service clears its copy of the seed after use on a best-effort basis (the signing library may keep its own).

 Keep secrets out of source, logs and debugger views. Service failures stop execution.

## One shared secret for a script or cron call

A job of another computer sends one token. Keep it in your settings, as `CRON_TOKEN` in `.env` or with `--read-env CRON_TOKEN`, and check it in a guard.

```kscript
import "kscript/crypto" as crypto
import "kscript/settings" as settings

settings App {
    cronToken: hidden string?
}

fn fromCron(authorization: string): bool {
    let secret = App.cronToken
    if secret == null or not authorization->startsWith("Bearer ") { return false }
    return crypto.sameSecret(authorization->slice(7), secret)
}

echo fromCron("Bearer not-the-token")
```

| Rule | |
| --- | --- |
| A guard of a route | `fn cron(request: http.Request): bool => fromCron(request.headers->get("authorization", ""))`, then `group("/cron", use: cron)` |
| The token | 16 characters or more, such as one `randomToken()`. A shorter one throws `CryptoService` |
| Compare | In a time that does not tell how much of a guess was right |

