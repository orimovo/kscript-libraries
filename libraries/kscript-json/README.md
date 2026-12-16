# kscript/json

Use `json.quote(value)` to encode one string, including its surrounding double quotes. It escapes quotes, backslashes and every ASCII control character from U+0000 to U+001F. All other Unicode characters are preserved. The encoded string must fit the runtime limit of 1 MiB. This package has no dependencies or host grants.

```kscript
import "kscript/json" as json

let title = 'Lunch with "Jo"'
echo '{"title":' + json.quote(title) + '}'
```

Keep JSON punctuation fixed. Quote every string key and value. The result is JSON data. If embedding data in HTML, handle the HTML context separately. This package does not parse JSON.

Run `kscript test libraries/kscript-json` for string and size checks. The [OpenAPI tests](../../tests/openapi.py) parse exported JSON on the locked VM and standalone runtime.
