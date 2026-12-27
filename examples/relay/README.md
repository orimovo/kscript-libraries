# Relay between two dialled-in sockets

[The relay](main.kscript) pairs a warden and a machine that both dial in, and forwards text frames between exactly those two. It is a synthetic test app for plan step 25, with the contract of runner-warden's relay design. It uses `kscript/socket`, `kscript/crypto` (Ed25519), `kscript/oidc` (step-up sign-in) and `kscript/shared`.

| Route | Who | Does |
| --- | --- | --- |
| `POST /wardens` | Signed-in owner, CSRF | Links a warden's public key, returns its token. 5 an account, 20 in all, per 7 days |
| `POST /auth/step-up` | Owner, CSRF | Starts a fresh sign-in, through one `GET` of the same path. 10 an account, 40 in all, per 7 days |
| `POST /machines` | Owner, CSRF, the session that stepped up | One-use join code |
| `POST /agent/v1/machines/join` | Code holder, 10 a minute | Stores the machine key, returns its token |
| `POST /machines/remove` | Owner, CSRF | Deletes the credential, closes its sockets |
| `GET /agent/v1/machines/check` | Machine | 204 until the warden reports; poll again after 2 s |
| `…/relay/control`, `…/relay/stream/new`, `…/relay/stream/:id` | Agents | WebSockets |

Agents send `Authorization: Bearer`, `X-RW-Time`, `X-RW-Nonce` (16 to 64 base64url characters, new for each request) and `X-RW-Signature`, an Ed25519 signature of `rw-relay-v1\n{METHOD} {target}\n{time}\n{nonce}\n{sha256 of body}`. The time may be 60 s either side of the server's, so a request stays fresh for up to 120 s; a nonce is accepted once in that time. An agent gets 200 accepted requests in 125 s.

| Not a product | Detail |
| --- | --- |
| Records | Kept in `kscript/shared`, a cache that can evict. Real records need a database |
| Credentials | Expire after 7 days (the longest `shared` value) |
| TLS | Needs a TLS proxy |

## Limits

| Not handled | Detail |
| --- | --- |
| Signed host | The signature does not name the host, so keep one key per relay |
| Join throttle | 10 a minute for all callers, because no peer address is passed: anyone can block joins |
| Warden revocation | No route. Removing a machine is the only removal; live sockets outlast the 7 day credential, as authority is checked at upgrade only |
| Stream teardown | If the stream lock is busy for 2 s in a close or timer event, teardown is skipped and its open slot stays taken for up to 7 days |
| Host sockets | No cap per owner: one with several machines can fill the host's 256 |
| Caps | Fixed windows that start at first use, shared by all owners where they say "in all" |

## Check

```sh
python3 -B examples/relay/check.py "$(command -v kscript)" /path/to/kscript-services
```

The locked VM and standalone build run concurrently on loopback with a fake identity provider. Both use real sockets. Before locking the disposable copy, the check verifies the 30 s pairing and 5 min idle declarations and call sites, then scales those two deadlines to 5 s and 30 s. A separate observer watches both ends during the other checks to catch early closure. Authentication, replay, provider and other deadlines keep their normal clocks.

Add `--real-time` to run the unchanged example with its full deadlines. Run `python3 -B examples/relay/test_clock.py` to check the fixture, elapsed time and close codes without waiting. The integration run needs `openssl` and a KScript host capable of building a standalone executable.
