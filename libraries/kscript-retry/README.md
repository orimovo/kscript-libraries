# kscript/retry

Try work again when it fails, with a growing wait and a condition.

```sh
kscript lib add kscript/retry
```

```kscript
import "kscript/retry" { retry }

fn load(): string => "rates"

fn rates(): string->retry(5, delay: 200ms, only: "Network") => load()

echo rates()
```

| Argument | What it does |
| --- | --- |
| `tries` | Calls in all, 3 by default |
| `delay` | The first wait, 500 ms by default. Each next one is twice as long, up to a minute |
| `only` | The names of the failures to try again, with commas. Without it, any failure |

For HTTP calls, `client.retry` of `kscript/client` also reads the answer's status and `Retry-After`.
