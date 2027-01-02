# kscript/math

Angles, logarithms, roots, rounding, divisors and whole numbers of up to 1,000 digits, [written in KScript](src/index.kscript). It needs no permission.

```kscript
import "kscript/math" as math

echo math.sin(math.radians(90))      // 1.0
echo math.degrees(math.atan(1))      // 45.0
echo math.log(8)                     // 2.0794415416798357
echo math.log(125, base: 5)          // 3.0
echo math.cbrt(-64)                  // -4.0
echo math.hypot(3, 4)                // 5.0
echo math.round(3.14159, 2)          // 3.14
echo math.lcm(4, 6)                  // 12
echo math.factorialText(25)          // "15511210043330985984000000"
```

| Call | Gives |
| --- | --- |
| `sin(x)`, `cos(x)`, `tan(x)` | Of an angle in radians, however large |
| `asin(x)`, `acos(x)`, `atan(x)` | The angle, in radians |
| `degrees(x)`, `radians(x)` | An angle in the other unit |
| `log(x, base?)` | The natural logarithm, or that in `base` |
| `log2(x)`, `log10(x)` | The logarithm in base 2 or 10 |
| `sqrt(x)`, `cbrt(x)`, `hypot(x, y)` | The square root, the cube root, and the longest side of a right-angled triangle |
| `round(x, places: 0)` | `x` with so many decimal places |
| `gcd(a, b)`, `lcm(a, b)` | The greatest common divisor and the least common multiple of two whole numbers, never below 0 |
| `factorial(n)` | A whole number, for `n` up to 20 |
| `factorialText(n)` | All the digits as text, for `n` up to 5,000 |
| `big(value)` | A [big number](#big-numbers) from an int or its digits |
| `pi`, `tau`, `e` | The constants. `tau` is 2 pi |

The language itself has `x->abs()`, `x->floor()`, `x->ceil()`, `x->min(y)`, `x->max(y)`, `x->exp()`, `y->atan2(x)` and `x ** y`.

## Big numbers

An `int` ends at 9,223,372,036,854,775,807. `math.Big` is a whole number of up to 1,000 digits, and every digit is kept.

```kscript
import "kscript/math" as math

let id = math.big("12345678901234567890")
echo id->plus(math.big(1))->text()      // "12345678901234567891"
echo math.big(2)->power(100)->text()    // "1267650600228229401496703205376"
echo id->compare(math.big(5))           // 1
```

| Call | Gives |
| --- | --- |
| `a->plus(b)`, `a->minus(b)`, `a->times(b)` | A new `Big` |
| `a->dividedBy(b)` | How often `b` goes into `a`, rounded towards zero: -7 by 2 is -3 |
| `a->remainder(b)` | What is left over, with the sign of `a`: -1 here |
| `a->power(n)` | `a` times itself, `n` an `int` of 0 or more |
| `a->compare(b)` | -1, 0 or 1. `==` works too, `<` does not |
| `a->text()` | The digits. `echo a` shows the struct, `{digits: 5}` |

`b` is a `Big`, so write `math.big(1)` for 1. A failure is a `MathError`:

| `argument` | When |
| --- | --- |
| `value` | `math.big` of something that is not digits with an optional `-`, or of more than 1,000 characters |
| `result` | A result of more than 1,000 characters |
| `other` | A division by 0 |
| `exponent` | Below 0 |

⚠️ The limit of 1,000 characters counts the minus, and in `math.big` leading zeros too. It holds for numbers from outside, so one request cannot keep a server busy with a huge number.

A field may be a `math.Big`. ⚠️ In JSON it is the digits as text, `"12345678901234567890"`, and a text or a whole number is read back. Anything else there fails as `Type`. ⚠️ The older form `{"digits": "…"}` is no longer read: change a stored one to its digits. A bare JSON number past `int` does not load yet: send such an id as text.

```kscript
import "kscript/math" as math

struct Order { id: math.Big }

let body = Order(id: math.big("12345678901234567890"))->toJson()
let order: Order = body->parseJson()
echo order.id->text()                   // "12345678901234567890"
```

## Rounding

| Rule | Example |
| --- | --- |
| A half goes away from zero | `math.round(2.5)` is `3.0` and `math.round(-2.5)` is `-3.0` |
| The digits that the number prints decide, as in [kscript/i18n](../kscript-i18n/README.md) | `math.round(2.675, 2)` is `2.68` |
| A whole number stays one and a float stays a float | `[3, 3.55]` from JSON becomes `[3, 3.6]` |
| A result of zero has no minus | `math.round(-0.4)` is `0.0` |

No float is 2.675. The nearest one is 2.67499999999999982236431605997495353221893310546875, and it prints as `2.675`. Python and the C# version of KScript round that longer number, and give 2.67. Use [money](https://github.com/orimovo/kscript-lang/blob/main/docs/native-types.md) for amounts.

`x->round()` in the language gives an `int` and does not take one.

## A number without an answer

A call fails with `MathError`. Its `argument` is the name of the parameter.

```kscript
import "kscript/math" as math

fn decibels(ratio: float): string {
    let level = 10 * math.log10(ratio) catch math.MathError => return "Check {err.argument}"
    return "{math.round(level, 1)} dB"
}
echo decibels(500)   // "27.0 dB"
echo decibels(0)     // "Check x"
```

| `argument` | When |
| --- | --- |
| `x` | `asin` or `acos` outside -1 to 1, a logarithm of 0 or less, `sqrt` below 0, or a result of `degrees` or `hypot` past the largest float |
| `base` | 0 or less, or 1 |
| `places` | Below 0 |
| `n` | Below 0, above 20 for `factorial` or above 5,000 for `factorialText` |
| `a` | A result of `gcd` or `lcm` that does not fit in an `int` |

Text, `null`, or a float where a whole number belongs is `KS_TYPE`.

## Accuracy

The error is in units in the last place: the distance between a float and the next one. The nearest float is at most 0.5 away from the exact answer.

| Calls | Largest error found |
| --- | --- |
| `sqrt` | 0.5, always the nearest float |
| `cbrt`, `hypot`, `degrees`, `radians` | 0.51, and 0.75 for a result below 2.3e-308 |
| `log`, `log2`, `log10`, also with `base` | 0.6 |
| `asin`, `acos` | 0.75 |
| `sin`, `cos`, `tan`, `atan` | 0.86 |

- Measured on 1.4 million values against exact arithmetic: tiny, huge, negative and next to a multiple of pi/2. The same steps in C were tried on 126 million values of ordinary size. None was off by more than 1.
- The [test](../../tests/math_functions.py) measures 48,000 on each run, with the worst values found and, for each power of two, the angle that is hardest to reduce. It prints the error of Python's `math` beside them. For one of those angles, `tan` in Python on Ubuntu is 143,000 units off.
- A whole logarithm is whole: `math.log10(1000)` is `3.0`, and so is each of 548 powers in bases 2 to 39.
- `math.sin(math.pi)` is `0.00000000000000012246467991473532`, not 0. That is right, because `math.pi` is not quite pi.
- Every system gives the same digits. Only `+`, `-`, `*` and `/` decide a result. The test compares all results with one digest on Linux and Windows x64 and on macOS arm64.

⚠️ `x->exp()`, `y->atan2(x)` and `x ** y` use the system's own mathematics, so their last digit may differ between systems.

## Cost

| Call | About how many of the 50 million steps in a run |
| --- | --- |
| `sin(1)` | 190 |
| `sin(1e300)` | 2,000 |
| `log(8)` | 300 |
| `factorialText(1000)` | 1.1 million, 0.1 seconds |
| `factorialText(5000)` | 37 million, 4 seconds |

## Source

The polynomials and the ways of reducing an argument come from fdlibm 5.3 by Sun Microsystems, whose notice is at the top of the [source](src/index.kscript). They are written again in KScript. Large angles follow Payne and Hanek (1983) and exact products Dekker (1971).

## Checks

```sh
kscript test libraries/kscript-math
python3 -B tests/math_functions.py /path/to/kscript
```
