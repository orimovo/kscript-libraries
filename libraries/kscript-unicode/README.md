# kscript/unicode

The Unicode forms that `text->nfc()` of [kscript/url](../kscript-url/README.md) does not give.

```kscript
import "kscript/unicode" { nfkc }

echo "ﬁle ²"->nfkc()
```

| Method | Gives |
| --- | --- |
| `text->nfd()` | Letters apart from their marks |
| `text->nfkd()` | NFD, with look-alikes written one way: `ﬁ` as `fi` |
| `text->nfkc()` | NFKD with letters and marks put together again |

Each call reads the tables, so give it a whole text rather than one letter at a time.
