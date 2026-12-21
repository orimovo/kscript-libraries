# Relay between two dialled-in sockets

[The relay](main.kscript) pairs a warden and a machine that both dial in, and forwards text frames between exactly those two. It is a synthetic test app for plan step 25, with the contract of runner-warden's relay design. It uses `kscript/socket`, `kscript/crypto` (Ed25519), `kscript/oidc` (step-up sign-in) and `kscript/shared`.

| Route | Who | Does |
| --- | --- | --- |
| `POST /wardens` | Signed-in owner, CSRF | Links a warden's public key, returns its token |
| `POST /machines` | Owner, CSRF, fresh step-up | One-use join code |
| `POST /agent/v1/machines/join` | Code holder, 10 a minute | Stores the machine key, returns its token |
| `POST /machines/remove` | Owner, CSRF | Deletes the credential, closes its sockets |
| `GET /agent/v1/machines/check` | Machine | 204 until the warden reports; poll again after 2 s |
| `…/relay/control`, `…/relay/stream/new`, `…/relay/stream/:id` | Agents | WebSockets |

Agents send `Authorization: Bearer`, `X-RW-Time` and `X-RW-Signature`, an Ed25519 signature of `rw-relay-v1\n{METHOD} {target}\n{time}\n{sha256 of body}`, within 60 s.

| Not a product | Detail |
| --- | --- |
| Records | Kept in `kscript/shared`, a cache that can evict. Real records need a database |
| Signature replay | Accepted again inside the 60 s window |
| Join throttle | One window for all callers: no peer address |
| Credentials | Expire after 7 days (the longest `shared` value) |
| TLS | Needs a TLS proxy |

## Check

```sh
python3 -B examples/relay/check.py "$(command -v kscript)" /path/to/kscript-services
```

It runs every case on the locked VM and a standalone build, on loopback with a fake identity provider. The 30 s pairing and 5 min idle limits run on the real clock (the KScript test client is not built), so a run takes about six minutes. It needs `openssl`, and Rust with a linker for the standalone build.
