# N7: hashes, sealed values and keys (A24)

| Rows | Change | Test |
| --- | --- | --- |
| 03-026 | `sha512`, `hmac`, `verifyHmac` (SHA-1, SHA-256, SHA-512, hexadecimal or base64), `legacyMd5`, `legacySha1` | `tests/crypto.test.kscript`, `services/src/identity/hashes.rs` |
| 01-088, 06-030 | `encryptionKey`, `encrypt`, `decrypt` with AES-256-GCM | `tests/crypto.test.kscript`, `services/src/identity/seal.rs` |
| 01-089, 02-084, 02-085 | `keyPair`, `sign`, `verify`, `publicKey`, `jwk`, `publicKeyFromJwk`, `thumbprint`, `certificateRequest` | `tests/crypto.py`, `services/src/identity/keys_tests.rs` |

| Limit | Value |
| --- | --- |
| Sealed value, signed or hashed text | 65,536 bytes |
| Keys on `decrypt` | 8 |
| RSA | Read, not made. 2048 to 4096 bits to sign, up to 8192 to verify |
| Names in a certificate request | 100 |

`kscript-services` gains a direct use of `md-5`, which its PostgreSQL client already brings. The crypto operations are part of the unreleased 0.1.0-rc.34.

Checked on macOS with KScript of main bd80185f and OpenSSL 4: `cargo test` of `identity`, `tests/crypto.py`, `tests/identity.py`, the README examples of `crypto`. Not tried on Linux or Windows.
