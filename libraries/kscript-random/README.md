# kscript/random

Random numbers and new ids from the system's secure source. No right, lock or provider is needed, also in a package that uses it.

```kscript
import "kscript/random" as random

echo random.fraction()                  // 0.0 up to, not including, 1.0
echo random.between(1, 6)               // a whole number, both ends included
echo random.pick(["Ann", "Bob"])        // one of them
echo random.shuffle([1, 2, 3])          // the same items in another order
echo random.token()                     // 43 characters nobody can guess
echo random.uuid()                      // 56319a7d-cb5f-4e8d-bfb8-280c93647649
echo random.uuid7()                     // 01a2adff-42d2-7ff8-903a-31752929c386

let shop: uuid = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"
echo random.uuidFor("joan@example.com", namespace: shop)   // the same every time
```

| Function | Gives |
| --- | --- |
| `fraction()` | A `float` of 53 random bits |
| `between(from, to)` | An `int`, each as likely. Bounds up to 9007199254740992 either way, else `RandomRange` |
| `pick(items)` | One item of a list, each as likely. An empty list throws `NothingToPick` |
| `shuffle(items)` | The items in another order, each order as likely |
| `token(bytes)` | Random bytes as base64url: letters, digits, `-` and `_`. 32 bytes when left out, 1 to 65,536, else `TokenSize` |
| `hexToken(bytes)` | The same as two hex digits for each byte |
| `uuid()` | A `uuid`, version 4 |
| `uuid7()` | A `uuid`, version 7: it starts with the time, so later ones sort later. Good as a database key |
| `uuidFor(name, namespace:)` | A `uuid`, version 8: the same for the same name in the same space, from SHA-256. A name above 4,096 bytes throws `NameTooLong` |

| Rule | Detail |
| --- | --- |
| Source | The operating system only. Without it the program stops with `KS_ENTROPY` |
| Same numbers again | Use `seed->randomGenerator()`, which needs no library |
| `uuid7` | It shows when it was made. Two of the same millisecond have no order |
| `uuidFor` | Not secret: somebody who can guess the name can work out the id |
