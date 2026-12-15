# Convert query pairs to CSV and back

[The example](main.kscript) decodes repeated keys and an empty value with [kscript/query](../../libraries/kscript-query/README.md), writes a two-column table with [kscript/csv](../../libraries/kscript-csv/README.md) and checks the round trip. Neither package has dependencies or needs a host grant.

Use a KScript build with `utf8Bytes`, `utf8Text` and `divFloor`. From the library repository root, stage both packages next to the application to match its checked-in lock.

```sh
app=$(mktemp -d)
cp -R examples/codecs/. "$app/"
cp -R libraries/kscript-csv libraries/kscript-query "$app/"
(
  cd "$app" &&
  kscript check main.kscript --locked &&
  kscript run main.kscript --locked &&
  kscript build main.kscript --out "$app/codecs" --locked &&
  "$app/codecs"
)
```

Both backends should print `tag=tea%2Ccoffee&tag=%E9%9B%AA&note=`. The build needs Rust and a native linker.

Run the example and both packages’ named test suites on the locked VM and standalone with one command. The runner also checks invalid calls, private helpers, absent host grants and lock drift in a temporary directory.

```sh
python3 -B examples/codecs/check.py /absolute/path/to/kscript
```
