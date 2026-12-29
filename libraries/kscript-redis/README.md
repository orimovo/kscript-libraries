# kscript/redis

Values, counters and lists in Redis or Valkey. For a cache that works with any store use [kscript/shared](../kscript-shared/README.md), and for jobs [kscript/queue](../kscript-queue/README.md).

```kscript
import "kscript/redis" as redis

redis.set("greeting", "Hello", ttl: 10m)
echo redis.get("greeting") ?? "Nothing there"

let visits = redis.increment("visits")
echo "{visits} visits"
```

The address belongs to the server, not to the program. Put it in `kscript-services.json` beside [kscript-services](../../services/README.md#install-a-provider), which only you may read (mode 0600).

```json
{ "redis": "rediss://shop:PASSWORD@redis.example.org:6380/1" }
```

```sh
kscript lib add kscript/redis
kscript run main.kscript --service /srv/app/kscript-services
```

Give `kscript/redis` the right `"service": true` in `kscript.json`. `kscript-services check` says whether the server can be reached, and what to change if not.

## Calls

| Call | Result |
| --- | --- |
| `get(key)` | The text, or null |
| `getMany(keys)` | A map with the text of each key that is there, in one step |
| `set(key, value, ttl:, ifAbsent:)` | True when stored. Without `ttl` it stays. With `ifAbsent: true` only a free key is taken |
| `delete(key)`, `exists(key)` | Whether the key was there |
| `expire(key, ttl)` | Gives a key an end. False when there is none |
| `timeLeft(key)` | A duration, or null for a key without an end or one that is not there |
| `increment(key, by:)` | The new number. `by` is 1 unless told otherwise, and may be negative |
| `append(key, value)` | Adds to the end of a list and returns its length |
| `takeFirst(key)` | Takes the first text out of a list, or null |
| `items(key, from:, limit:)` | Part of a list, 100 texts unless told otherwise, at most 1000 |
| `ping()` | True when the server answers |

## Scripts of your own

`redis.run(script, keys:, args:)` runs Lua in one step on the server. It returns text, a whole number, null or a list.

```text
let left = redis.run("return redis.call('DECRBY', KEYS[1], ARGV[1])", keys: ["stock"], args: ["2"])
```

Scripts are **off**. Only the person who runs the server turns them on, in `kscript-services.json`. No program or package can.

```json
{ "redis": { "url": "rediss://shop:PASSWORD@redis.example.org:6380", "scripts": true } }
```

| ⚠️ With scripts on | |
| --- | --- |
| Reach | A script reaches **every key** the Redis user may, also those of queues, limits and locks, past `name`. It can run any command that user may |
| Who | Your program and **any** package with a service grant, also one with no right on `kscript/redis` |
| Which | Every script the program sends then runs, also one built at run time: only `redis.run` insists on written text, a service call sent by hand does not |
| A loop without end | Stops the whole Redis server for everybody until `SCRIPT KILL` |
| After 4 seconds | The call says `unavailable`. The script may still be running |

| Rule | |
| --- | --- |
| The script | Written in the program. A built one fails with `KS_SQL`. What changes goes into `args` |
| `keys` | Get `name` like every key. Without `name`, none may begin with `{kscript_` |
| Bounds | Script 64 KiB, 1000 keys, 1000 arguments of 1000000 bytes together, and an answer of about as much |
| Answers | Lua `false` is null, `true` is 1, and a number loses its fraction |
| Errors | `script` when Redis refuses it or it raises. What Redis says is not passed on, so try it with `redis-cli --eval` |
| Rights | The Redis user needs `+eval` |
| Needs | `kscript-services` 0.1.0-rc.35. Named connections have no scripts |

## Another server

`redisNamed` in [kscript-services.json](../../services/README.md#further-connections) names further ones. `redis.on(NAME)` has every call above. Scripts run on the server of `redis` alone.

```text
let stats = redis.on("stats")
echo stats->increment("visits")
```

| | |
| --- | --- |
| A name that is not there | A `RedisError` with code `no_connection` |
| Needs | KScript 0.18.0 and `kscript-services` 0.1.0-rc.35, or later. ⚠️ KScript 0.17.1 runs `redis.on(..)->get` as the get of a map and answers null |

## When Redis is away

Every call throws a `RedisError`, which `catch` sees. So a page can go on without its cache.

```kscript
import "kscript/redis" as redis

fn report(): string => "Worked out again"

let kept = redis.get("report") catch redis.RedisError => null
echo kept ?? report()
```

| `code` | Meaning |
| --- | --- |
| `unavailable` | No answer within 4 seconds. ⚠️ A write may still have happened, and is not sent again |
| `login` | Wrong user or password |
| `tls` | No safe connection, or a certificate that does not fit the name |
| `cluster` | The server is part of a cluster. Use one without cluster mode, or an endpoint that hides it |
| `configuration` | The address needs TLS, or names a database that is not there |
| `wrong_type` | The key holds another kind of value, or bytes that are not text |
| `limit` | More than 1,000,000 bytes, or no memory left on the server |
| `denied` | No `redis` in the configuration, or this user may not do that |
| `no_connection` | `redisNamed` has no such name |
| `failed` | Anything else |

No message holds the address, the user, the password or words of the server.

## Address

| `redis` in `kscript-services.json` | For |
| --- | --- |
| `"redis://127.0.0.1:6379"` | A server on this machine. `valkey://` and `valkeys://` mean the same as `redis://` and `rediss://` |
| `"rediss://user:PASSWORD@host:6380/1"` | Any other server, with TLS. `/1` is the database. A character such as `@` in a password is written `%40` |
| `{"url": "rediss://…", "ca": "/srv/app/ca.pem"}` | A certificate of your own authority. Without `ca` the public ones are trusted |
| `{"url": "…", "name": "shop"}` | Puts `shop:` in front of every key |
| `"privateNetwork": true` beside it, with `"redis": "redis://:PASSWORD@redis:6379"` | A private network without TLS, such as a container network. Every address of the name must be private |

### An address from a variable

A platform that hands the address over in a variable, such as `REDIS_URL`, needs both of these:

```json
{ "redis": { "variable": "REDIS_URL" }, "passVariables": ["REDIS_URL"] }
```

`passVariables` lets the variable reach the service, and `variable` uses it in place of `url`. `ca` and `name` work beside it, and the address follows the same rules as a written one. A variable that is missing or empty stops the service from starting, and the program only says `KS_SERVICE`. Then check that the variable has a value in the shell or platform that starts `kscript` (a `.env` file does not count), that both settings name it, and that the service does not stand in a folder of a project. `kscript-services check`, run beside the settings with the variable set, says whether the server is reached.

Needs `kscript-services` 0.1.0-rc.50 and a compiler that [passes variables](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#variables-that-a-provider-gets), which is newer than KScript 0.18.0. ⚠️ The compiler passes nothing when the service stands in a folder of a project.

TLS always checks the certificate and the name. There is no switch for that. Without TLS a public address is refused.

The [user of the server](../../services/README.md#rights-on-a-redis-server) needs only the commands above. Tests: [redis.py](../../tests/redis.py) and the [rules for addresses and replies](../../services/src/redis/tests.rs).

## Changes in 0.2.0

| Before | Now |
| --- | --- |
| `--connect 127.0.0.1:6379` and `"connect": true` | `redis` in `kscript-services.json`, `--service` and `"service": true` |
| `set(key, value, ttlSeconds: 60)`, `expire(key, 60)` | `ttl: 60s`, `expire(key, 60s)` |
| Reads in a `parallel` block | `getMany`. In a `parallel` block they are `KS_PARALLEL` now |
| A failure ended the program | A `RedisError` |

Not here: publish and subscribe, streams, clusters and Sentinel.
