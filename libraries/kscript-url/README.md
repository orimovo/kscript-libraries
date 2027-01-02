# kscript/url

Check and tidy web addresses, domain names and paths. No right is needed.

```kscript
import "kscript/url" as url

let link = url.read("HTTPS://Shop.Example.com:443/a/../books?page=1#top")
if link != null {
    echo link.href                                // https://shop.example.com/books?page=1#top
    echo link.host                                // shop.example.com
    echo link->param("page")                      // 1
    echo link->with(query: {page: 2}).href        // https://shop.example.com/books?page=2#top
    echo link->without(query: ["page"]).href      // https://shop.example.com/books#top
    echo link->join("../about")?.href             // https://shop.example.com/about
}
```

## Addresses

`read(text)` gives a `Url?` with `href`, `scheme`, `host`, `port`, `path`, `query` and `fragment`. A form field stays a `string`: read it, and answer with `form->problem` when the result is `null`.

| Read | Refused, so `null` |
| --- | --- |
| `http`, `https`, `ws`, `wss`, `ftp`, `ftps` | Other schemes, `javascript:` among them, and addresses without `//` |
| Domain names, `bücher.example`, IPv4, `[IPv6]` | A name and password, short or hexadecimal forms of IPv4 |
| Letters outside ASCII in the path, which it escapes | Spaces, backslashes, control characters, a `%` that is no escape, an address above 8,192 characters |

| Call | Gives |
| --- | --- |
| `link->param(name)` | The first value as text, `+` read as a space, or `null` |
| `link->with(query:, fragment:)` | Parameters replaced or added. A list is written once for each item, `null` takes one out. A result above 8,192 characters throws `UrlTooLong` |
| `link->without(query:, fragment:)` | Without these parameters, and without the fragment when `fragment` is true |
| `link->join(text)` | Where a link on that page leads, or `null` |
| `link->withPath(path)` | The same address with another path; query and fragment stay. Give the path as text, not encoded: `%` becomes `%25` |
| `url.parseQuery(text)` | The text of a query as a map: a name once gives its text, more often a list. `null` for a broken escape |

⚠️ A checked address is not a safe one to call: its name can lead to a private machine. Calls go through the origins you allow for [kscript/client](../kscript-client/README.md).

## Domain names

```kscript
import "kscript/url" as url

let books = url.domain("www.Bücher.example")
if books != null {
    echo books.name                               // www.xn--bcher-kva.example
    echo books.unicode                            // www.bücher.example
    echo books.top                                // example
    echo books->isSubdomain("bücher.example")     // true
}
```

| Field or call | Gives |
| --- | --- |
| `name`, `labels`, `top` | The ASCII form, with `xn--` for other letters |
| `unicode` | The form that people read |
| `isSubdomain(of)` | Below, not equal: `badexample.com` is not below `example.com` |

Names are made small, their letters and marks are put together (NFC), and they are compared as punycode.

- `null`: a character that is never seen, a character that a browser writes another way (`¹`, `ﬁ`, `ｅ`), an `xn--` label that spells ASCII or is not in that form, and a mark that starts a label.
- The Thai and Lao vowel am (`ำ`) is written as its two parts, as a browser does.
- ⚠️ No check of right-to-left mixing: a browser refuses some names that are read here.
- `tools/generate.py` writes the Unicode tables at the end of `src/index.kscript`, from Python's data.

## Paths

For paths inside a site or a store, as text with `/`.

```kscript
import "kscript/url" as url

echo url.tidy("//a//b/../c/")                     // /a/c
echo url.under("/files", "a/b.txt")               // /files/a/b.txt
echo url.under("/files", "../secret")             // null
echo url.within("/files-old/a", "/files")         // false
```

| Call | Gives |
| --- | --- |
| `tidy(path)` | Without `//`, `.` and `..`, or `null` when it would leave its start |
| `under(folder, path)` | The path inside the folder, or `null` when it would leave it |
| `within(path, folder)` | Whether it is the folder or inside it |
| `parent(path)`, `segments(path)`, `depth(path)` | The folder, the parts, how many parts |

Give these decoded text. To open files of a computer, use [kscript/io](../kscript-io/README.md), which also checks links.

## The same letter, written two ways

`text->nfc()` puts letters and marks written apart together (Unicode form NFC), so `"e\u{301}"->nfc() == "é"`. There is no NFD, NFKC or NFKD.
