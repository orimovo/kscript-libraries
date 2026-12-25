# kscript/random

Random numbers, picks and tokens from the system, in [pure KScript](src/index.kscript).

```kscript
import "kscript/random" as random

let dice = random.int(1, 6)
let winner = random.pick(["Ann", "Bob", "Cy"])
let cards = random.shuffle([1, 2, 3, 4])
let link = "https://example.com/reset/{random.token(32)}"
echo "{winner} threw {dice}, then drew {cards[0]}"
```

| Call | Gives |
| --- | --- |
| `int(from, to)` | A whole number, both ends included, each as likely |
| `fraction()` | A number from 0 up to, and never, 1 |
| `pick(items)`, `shuffle(items)` | One item, or all of them in another order |
| `token(bytes)` | Text nobody can guess, in letters, digits, `-` and `_`. 32 bytes when left out give 43 characters |
| `uuid.new()`, `uuid.v7()` | An ID. These are in [the language](https://github.com/orimovo/kscript-lang/blob/main/docs/native-types.md#new-ids) |

| About | Rule |
| --- | --- |
| Source | The system's own generator, for every call. There is no other to fall back on |
| Your own files | Need no right |
| A package | Needs `"random"` in the `host` list of its entry in your `kscript.json`, or its call is `KS_GRANT` |
| `int(6, 1)`, `pick([])`, a token of 0 or of more than 1,024 bytes | `RandomError`. `random.pick(names) catch random.RandomError => "nobody"` goes on |

## In a test

```kscript
import "kscript/random" as random

fn testDice() {
    random.fix("case 1")
    let first = random.int(1, 6)
    random.fix("case 1")
    assert(random.int(1, 6) == first)
}
```

`fix` makes every random value after it follow from the seed, until the test ends. Outside `kscript test` it is `KS_TEST_ONLY`, so no program can turn its randomness off.
