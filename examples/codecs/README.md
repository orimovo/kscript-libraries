# Convert query pairs to CSV and back

[The example](main.kscript) decodes repeated keys and an empty value with [kscript/query](../../libraries/kscript-query/README.md), writes a two-column table with [kscript/csv](../../libraries/kscript-csv/README.md) and checks the round trip. Neither package needs a host grant.

The helpers return `null` if either codec fails. Empty input round-trips as an empty string. For form data, pass `form: true` to both helpers so a raw plus sign represents a space and `%2B` represents a literal plus sign.

From the library repository root, stage both packages next to the application to match its checked-in lock.

```sh
app=$(mktemp -d)
cp -R examples/codecs/. "$app/"
cp -R libraries/kscript-csv libraries/kscript-query "$app/"
(
  cd "$app" &&
  kscript check --locked &&
  kscript run --locked &&
  kscript build --out "$app/codecs" --locked &&
  "$app/codecs"
)
```

Both backends should print `tag=tea%2Ccoffee&tag=%E9%9B%AA&note=`. The build needs Rust and a native linker.

Run the example and both packages’ named test suites on the locked VM and standalone with one command. The runner also checks invalid calls, private helpers, absent host grants and lock drift in a temporary directory.

```sh
python3 -B examples/codecs/check.py "$(command -v kscript)"
```
