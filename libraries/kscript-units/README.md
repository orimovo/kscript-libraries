# kscript/units

Convert a value between units. No right is needed.

```kscript
import "kscript/units" as units

echo units.convert(12, "in", "cm")                // 30.48
echo units.convert(100, "C", "F")                 // 212.0
echo units.convert(1, "GiB", "MB")                // 1073.741824
```

| Kind | Units |
| --- | --- |
| `length` | `mm cm m km in ft yd mi nmi` |
| `mass` | `mg g kg t oz lb st` |
| `volume` | `ml cl l m3 tsp tbsp floz cup pt qt gal` (US), `ukfloz ukpt ukgal` |
| `area` | `mm2 cm2 m2 ha km2 in2 ft2 yd2 ac mi2` |
| `speed` | `m/s km/h mph kn` |
| `time` | `ms s min h d wk` |
| `data` | `B kB MB GB TB` (thousands), `KiB MiB GiB TiB` (1,024) |
| `temperature` | `C F K` |

| Call | Gives |
| --- | --- |
| `convert(value, from, to)` | A `float` of at most 12 digits. `UnknownUnit` for a name that is not there, `UnitKind` for two kinds |
| `names(kind)` | The units of one kind |

Names keep their capitals. For a length of time, the language has `duration`.
