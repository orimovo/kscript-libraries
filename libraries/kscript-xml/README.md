# kscript/xml

This pure KScript library reads and writes small XML data trees. It needs no host permissions and never evaluates markup. With `kscript-xml/` beside your application, add `"kscript/xml": {"path": "kscript-xml"}` to the dependencies in `kscript.json`. Lock the application with `kscript lock main.kscript`.

```kscript
import "kscript/xml" as xml

let book = xml.read('<book id="7">Tea &amp; <b>coffee</b></book>')
assert(book.attributes.id == "7")
assert(book.children[0] == "Tea & ")
assert(book.children[1].name == "b")
assert(xml.read(xml.write(book)) == book)

let item = {name: "item", attributes: {id: "8"}, children: ["A < B"]}
echo xml.write(item)
```

## Accepted data

- One root element, optionally surrounded by XML whitespace. Element and attribute names match `[A-Za-z_][A-Za-z0-9_.-]*`. Attribute names must be unique. Single and double quotes are accepted.
- Each element has exactly three fields. `name` is a string, `attributes` maps names to strings, and `children` is an ordered list of elements and nonempty text strings. Combine adjacent text strings before writing.
- Unicode text may include tabs and line feeds. Reading converts CRLF and CR to LF, then replaces tabs and line feeds in attributes with spaces. Supply already normalized values when writing.
- Only `&amp;`, `&lt;`, `&gt;`, `&quot;` and `&apos;` are decoded, once. Writing escapes all five characters, orders attributes by key, uses double quotes and emits empty elements as `<name/>`.
- The reader rejects declarations, DTDs, processing instructions, comments, CDATA, namespaces, numeric references and custom entities. It never resolves external resources.
- Input and serialized output each have a limit of 8,192 Unicode characters. Escaping may exceed the output limit even when the input fits. Each element allows 32 attributes and 128 children. The root counts as level 1 of 16.
- Malformed documents, unsupported syntax, invalid tree shapes and exceeded bounds fail an assertion (`KS_ASSERT`).

Run `python3 -B tests/xml.py /path/to/kscript` from the library repository to check a locked application in the VM and as a standalone executable.
