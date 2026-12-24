"""Check kscript/math in a locked VM app and a standalone program, and measure
its error against exact values: python3 -B tests/math_functions.py /path/to/kscript."""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-math"
IMPORT = 'import "kscript/math" as math\n'
LARGEST = sys.float_info.max

# The largest error that the README states, in units in the last place. No float
# can be nearer than 0.5 for every value. TINY is for a result with fewer digits
# than others have, below the smallest normal float.
ERROR = {"sin": 0.86, "cos": 0.86, "tan": 0.86, "asin": 0.75, "acos": 0.75, "atan": 0.86,
         "degrees": 0.51, "radians": 0.51, "log": 0.6, "log2": 0.6, "log10": 0.6, "log_base": 0.6,
         "sqrt": 0.5, "cbrt": 0.51, "hypot": 0.51}
TINY = 0.75
# The worst value found for each, so that the table cannot say less than is known.
# The first nine come from 14 million values each, tried with the same steps in C.
WORST = {"sin": 0.806971511821994, "cos": 3.8504321842070355, "tan": 5.6244973827818576, "asin": 0.51087074123433529,
         "acos": 0.54074441668288453, "atan": 0.68991483678808552, "log": 0.70164846056728714, "log2": 1.4016631487708475,
         "log10": 1.3330609273527483, "log_base": [0.7504379287685562, 1.3617460271752417],
         "degrees": 3.08399796834403e-310, "radians": -6.6763596842291684e-307,
         "hypot": [-5.226128922346477e-309, 1.7991847952122633e-308]}
# All the results together, in the order of `values`. A system that gives another
# last digit anywhere has another digest.
DIGEST = "b702017e3df7fb6407e7df475b223dfbe8b56c6f1024fb05c0c1e52f04f4d541"


# Exact values, as (whole number, bits): number / 2 ** bits.

@lru_cache(None)
def pi(bits):
    work = bits + 32

    def inverse(n):
        term = total = (1 << work) // n
        k = 1
        while term:
            term //= -n * n
            k += 2
            total += term // k
        return total
    return (16 * inverse(5) - 4 * inverse(239)) >> 32


def spare(x):
    """Enough bits for 200 digits of a tiny value too."""
    return 320 + max(0, -math.frexp(x)[1])


def turn(x):
    """The quarter turns in an angle, and the rest of it."""
    bits = spare(x)
    wide = bits + max(0, math.frexp(x)[1])
    top, bottom = x.as_integer_ratio()
    value, quarter = (top << wide) // bottom, pi(wide) >> 1
    n = (2 * value + quarter) // (2 * quarter)
    return n % 4, (value - n * quarter) >> (wide - bits), bits


def sin(x, ahead=0):
    n, x, bits = turn(x)
    n = (n + ahead) % 4
    square = x * x >> bits
    term = total = 1 << bits if n % 2 else x
    k = 1 - n % 2
    while abs(term) > 1:
        k += 2
        term = -(term * square >> bits) // ((k - 1) * k)
        total += term
    return (total if n < 2 else -total), bits


def cos(x):
    return sin(x, 1)


def tan(x):
    (a, bits), (b, _) = sin(x), cos(x)
    return (a << bits) // b, bits


def arctan(y, x, bits):
    """atan(y / x), neither below 0."""
    if y > x:
        return (pi(bits) >> 1) - arctan(x, y, bits)
    t = (y << bits) // x
    halves = 0
    while t > 1 << bits - 4:
        t = (t << bits) // ((1 << bits) + math.isqrt((1 << 2 * bits) + t * t))
        halves += 1
    square = t * t >> bits
    term = total = t
    k = 1
    while abs(term) > 1:
        term = -(term * square >> bits)
        k += 2
        total += term // k
    return total << halves


def signed(x, value, bits):
    return (-value if x < 0 else value), bits


def atan(x):
    bits = 320 + abs(math.frexp(x)[1])
    return signed(x, arctan(*abs(x).as_integer_ratio(), bits), bits)


def asin(x):
    bits = spare(x)
    top, bottom = abs(x).as_integer_ratio()
    side = math.isqrt(bottom * bottom - top * top << 4 * bits)
    return signed(x, arctan(top << 2 * bits, side, bits), bits)


def acos(x):
    top, bottom = x.as_integer_ratio()
    side = math.isqrt(bottom * bottom - top * top << 640)
    return 2 * arctan(side, bottom + top << 320, 320) if bottom + top else pi(320), 320


def ln(top, bottom):
    """For a value from 0.7 to 2, with 400 bits."""
    t = (top - bottom << 400) // (top + bottom)
    square = t * t >> 400
    term = total = t
    k = 1
    while abs(term) > 1:
        term = term * square >> 400
        k += 2
        total += term // k
    return 2 * total


@lru_cache(None)
def log(x):
    value, power = math.frexp(x)
    if value < 0.7:
        value, power = value * 2, power - 1
    return ln(*value.as_integer_ratio()) + power * ln(2, 1), 400


def log_base(x, base):
    return (log(x)[0] << 400) // log(base)[0], 400


def log2(x):
    return log_base(x, 2.0)


def log10(x):
    return log_base(x, 10.0)


def sqrt(x):
    top, bottom = x.as_integer_ratio()
    return math.isqrt((top << 2400) // bottom), 1200


def cbrt(x):
    top, bottom = abs(x).as_integer_ratio()
    number = (top << 1800) // bottom
    root = 1 << number.bit_length() // 3 + 1
    while (nearer := (2 * root + number // (root * root)) // 3) < root:
        root = nearer
    return signed(x, root, 600)


def hypot(x, y):
    (a, b), (c, d) = x.as_integer_ratio(), y.as_integer_ratio()
    return math.isqrt(((a * d) ** 2 + (c * b) ** 2 << 2600) // (b * d) ** 2), 1300


def degrees(x):
    top, bottom = x.as_integer_ratio()
    return (180 * top << 2600) // (bottom * pi(1300)), 1300


def radians(x):
    top, bottom = x.as_integer_ratio()
    return top * pi(1300) // (180 * bottom), 1300


def error(result, exact):
    """How far a float is from the exact value, in units in the last place."""
    value, bits = exact
    unit = max(abs(value).bit_length() - bits - 53, -1074)
    top, bottom = result.as_integer_ratio()
    away, scale = abs((top << bits) - value * bottom), bottom << bits
    return away / (scale << unit) if unit >= 0 else (away << -unit) / scale


# Values. Only what every system and Python version draws alike.

def values():
    draw = random.Random(20261224)

    def between(low, high):
        return lambda: low + (high - low) * draw.random()

    def sign(size):
        return size if draw.getrandbits(1) else -size

    def any_size():
        return math.ldexp(draw.getrandbits(53) | 1 << 52, draw.getrandbits(16) % 2045 - 1074)

    def small():
        return sign(math.ldexp(1 + draw.random(), -draw.getrandbits(6)))

    def quarters():
        """The floats next to a multiple of pi/2."""
        value = math.pi / 2 * (1 + draw.getrandbits(20))
        for _ in range(draw.getrandbits(2)):
            value = math.nextafter(value, math.inf)
        return sign(value)

    def near_one():
        return 1 + math.ldexp(draw.random() - 0.5, -draw.getrandbits(5))

    def many(count, *kinds):
        return [kind() for kind in kinds for _ in range(count)]

    edges = set()
    for value in (5e-324, 1e-310, sys.float_info.min, 1e-300, 1e-250, 1e-120, 2.0**-27, 0.0625, 0.4375, 0.5, 0.67434,
                  0.6875, 0.5**0.5, math.pi / 4, 1.0, 1.1875, 2.0**0.5, math.pi / 2, 2.0, 2.4375, math.pi * 0.75, math.pi,
                  16.0, 65536.0, 1e6, 2.0**53, 2.0**63, 1e22, 1e150, 1e250, 1e290, 1e300, LARGEST):
        for near in (math.nextafter(value, 0), value, math.nextafter(value, LARGEST)):
            edges |= {near, -near}
    edges = sorted(edges - {0.0})
    above = [x for x in edges if x > 0]
    inside = [x for x in edges if abs(x) <= 1]

    angles = many(800, between(-20, 20), between(-1e6, 1e6), quarters, small, lambda: sign(any_size())) + hardest() + edges
    ratios = many(800, between(-1, 1), lambda: sign(1 - abs(small()) / 4), lambda: small() / 4) + inside
    numbers = many(800, any_size, between(0, 20), between(0, 1e6), near_one) + above
    either = many(800, lambda: sign(any_size()), between(-20, 20), small) + edges
    sides = [[sign(size), sign(size * draw.random())] for size in many(1200, lambda: any_size() / 1.5, between(0, 100))]
    bases = [pair for pair in zip(many(500, any_size, near_one, between(0, 1000)), many(500, between(1, 20), any_size, near_one))
             if pair[1] != 1]
    given = {
        "sin": angles, "cos": angles, "tan": angles, "asin": ratios, "acos": ratios, "atan": either,
        "degrees": [x for x in either if abs(x) < 3e306], "radians": either,
        "log": numbers, "log2": numbers, "log10": numbers, "log_base": [list(pair) for pair in bases],
        "sqrt": numbers, "cbrt": either, "hypot": sides,
    }
    return {name: xs + [WORST[name]] if name in WORST else xs for name, xs in given.items()}


def hardest():
    """For each power of two, the angle that comes closest to a multiple of pi/2."""
    found = []
    for power in range(-52, 972):
        # The denominators of the continued fraction of 2 ** power / (pi / 2).
        below, over = 1 << 1300 + max(power, 0), (pi(1300) >> 1) << max(-power, 0)
        before, now = 0, 1
        below, over = over, below % over
        while over and now < 1 << 53:
            best = now
            digit, (below, over) = below // over, (over, below % over)
            before, now = now, digit * now + before
        found.append(math.ldexp(best, power))
    return found


def roundings():
    """Numbers and decimal places, with many halves."""
    draw = random.Random(2675)
    pairs = []
    for index in range(4000):
        digits = draw.getrandbits(22) * 10 + 5
        x = [digits / 10 ** (draw.getrandbits(3) + 1), 2000 * draw.random() - 1000,
             math.ldexp(draw.getrandbits(53), -53 - draw.getrandbits(10)),
             math.ldexp(draw.getrandbits(53) | 1 << 52, draw.getrandbits(10) % 973 - 2)][index % 4]
        pairs.append([-x if draw.getrandbits(1) else x, [0, 1, 2, 3, 4, 6, 15, 320][draw.getrandbits(3)]])
    return pairs


def rounded(x, places):
    """The digits that x prints, rounded on paper."""
    with localcontext() as context:
        context.prec = 800
        printed = Decimal(repr(x))
        if places < -printed.as_tuple().exponent:
            x = float(printed.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
    return x or 0.0


CALLS = {"log_base": "math.log(x[0], base: x[1])", "hypot": "math.hypot(x[0], x[1])"}

REFUSED = {
    "math.asin(1.1)": "x", "math.acos(-1.1)": "x", "math.log(0)": "x", "math.log2(-1)": "x", "math.log10(0.0)": "x",
    "math.log(2, base: 0)": "base", "math.log(2, base: 1)": "base", "math.sqrt(-0.5)": "x",
    "math.degrees(1e308)": "x", "math.hypot(1.7e308, 1e308)": "x", "math.round(1.5, -1)": "places",
    "math.gcd(0, -9223372036854775807 - 1)": "a", "math.lcm(9223372036854775807, 2)": "a",
    "math.factorial(21)": "n", "math.factorialText(5001)": "n",
}
WRONG = [
    ('math.sin("1")', "KS_TYPE"), ("math.log(null)", "KS_TYPE"), ('math.round("2.675", 2)', "KS_TYPE"),
    ("math.round(2.675, 1.5)", "KS_TYPE"), ("math.round(null)", "KS_TYPE"), ("math.gcd(1.5, 2)", "KS_TYPE"),
    ("math.factorial(3.0)", "KS_TYPE"), ("math.root(2)", "KS_PRIVATE"),
]


def check(kscript, app):
    package = shutil.copytree(PACKAGE, app / PACKAGE.name)
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/math": {"path": package.name}}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = app / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(app / "config"))

    def cli(command, *args, refused=None):
        lock = [] if command == "lock" else ["--locked"]
        done = subprocess.run([kscript, command, entry.name, *args, *lock], cwd=app, env=env, capture_output=True, timeout=120)
        doc = json.loads(done.stdout)
        if refused:
            assert done.returncode and doc["diagnostics"][0]["code"] == refused, (entry.read_text(encoding="utf-8"), doc)
        else:
            assert done.returncode == 0, (done.stdout[-600:], done.stderr[-600:])
            return doc["result"]

    def script(source):
        entry.write_text(IMPORT + source + "\n", encoding="utf-8", newline="\n")

    def source(name, given):
        call = CALLS.get(name, f"math.{name}(x)")
        return f"echo '{json.dumps(given)}'->parseJson()->map(fn(x) => {call})->toJson()"

    # The package's own cases and some of the values, in an application without
    # any permission. A program of its own gives the same digits as the VM.
    cases = (package / "src/math.test.kscript").read_text(encoding="utf-8")
    names = re.findall(r"^fn (test\w+)\(\)", cases, re.MULTILINE)
    assert names
    inputs = values()
    calls = [f"{name}()" for name in names] + [source(name, given[::40]) for name, given in inputs.items()]
    script(cases.removeprefix('import "./index.kscript" as math\n') + "\n".join(calls))
    cli("lock")
    package_node = cli("tree", "--why", "kscript/math")
    assert package_node["effectiveGrants"] == [], package_node
    program = app / ("app.exe" if os.name == "nt" else "app")
    cli("build", "--out", program)
    done = subprocess.run([program], cwd=app, env=env, capture_output=True, timeout=60)
    assert done.returncode == 0, done
    assert done.stdout.decode().splitlines() == cli("run")["output"].splitlines()

    for call, argument in REFUSED.items():
        script(f"echo ({call}) catch math.MathError => err.argument")
        assert cli("run")["output"] == argument, call
    script("echo " + next(iter(REFUSED)))
    cli("run", refused="KS_THROW")
    for call, code in WRONG:
        script("echo " + call)
        cli("check", refused=code)

    # A whole logarithm is whole.
    powers = [(float(base**power), base, power) for base in range(2, 40) for power in range(1, 53) if base**power < 2**53]
    script(source("log_base", [power[:2] for power in powers]))
    assert json.loads(cli("run")["output"]) == [power for _, _, power in powers]
    for name, base, whole in (("log2", 2, range(-1074, 1024)), ("log10", 10, range(309))):
        script(source(name, [math.ldexp(1, power) if base == 2 else float(f"1e{power}") for power in whole]))
        assert json.loads(cli("run")["output"]) == list(whole), name

    pairs = roundings()
    script(f"echo '{json.dumps(pairs)}'->parseJson()->map(fn(x) => math.round(x[0], x[1]))->toJson()")
    for pair, result in zip(pairs, json.loads(cli("run")["output"]), strict=True):
        assert repr(result) == repr(rounded(*pair)), (pair, result)

    digest, count = hashlib.sha256(), 0
    print(f"{'':10}{'values':>8}{'error':>8}{'Python':>12}")
    for name, given in inputs.items():
        found = []
        for start in range(0, len(given), 2500):
            script(source(name, given[start:start + 2500]))
            found += json.loads(cli("run")["output"])
        assert len(found) == len(given)
        digest.update(struct.pack(f">{len(found)}d", *found))
        count += len(found)
        exact, other = globals()[name], getattr(math, {"log_base": "log"}.get(name, name), None)
        worst, python = 0, []
        for x, result in zip(given, found):
            x = x if type(x) is list else [x]
            real = exact(*x)
            away = error(result, real)
            assert away <= (ERROR[name] if abs(result) >= sys.float_info.min else TINY), (name, x, result, away)
            worst = max(worst, away)
            python.append((error(other(*x), real) if other else 0, x))
        # A slip in `exact` would show here. Not every system is this close for
        # the hardest angles: Ubuntu is not.
        far = [pair for pair in python if pair[0] > 4]
        assert len(far) * 4 < len(python), (name, far[:3])
        note = f"  {len(far)} above 4, the worst for {max(far)[1]}" if far else ""
        print(f"{name:10}{len(found):8}{worst:8.3f}{max(python)[0]:12.3f}{note}")
    print(f"{len(names)} cases passed on the VM and standalone. {count} values measured, in units in the last place.")
    assert digest.hexdigest() == DIGEST, digest.hexdigest()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        check(str(Path(sys.argv[1]).resolve()), Path(directory).resolve())
