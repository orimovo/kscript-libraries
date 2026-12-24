# Count transit days in UTC

[The itinerary](main.kscript) converts a departure to UTC before adding calendar days. The local departure on 1 March is still 29 February in UTC. The function returns a typed `Itinerary` on success and `null` for an invalid timestamp, a negative transit time or a date outside the [calendar range](../../libraries/kscript-calendar/README.md).

From the repository root, stage the package beside the example and use its checked-in lock.

```sh
app=$(mktemp -d)
cp -R examples/calendar/. libraries/kscript-calendar "$app/"
(cd "$app" && kscript run --locked)
```

Expect three lines.

```text
2024-02-29T18:45:00Z
2024-03-02
Saturday, 2 March 2024
```

Run `python3 -B examples/calendar/check.py "$(command -v kscript)"` to check the example, date boundaries and package tests on the locked VM and standalone. The standalone build needs Rust and a native linker.
