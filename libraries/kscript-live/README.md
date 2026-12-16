# Server-rendered form actions

Add `kscript/live` and `kscript/html` alongside [the web dependencies](../kscript-web/README.md). Map GET and POST for the same path. Each interaction submits an ordinary HTML form and renders a complete response without JavaScript.

```kscript
import "kscript/live" as live
import "kscript/web" as web

export fn render(title: string, token: string, error: string = ""): string {
    let field = live.field("title", "Title", title, error)
    return live.form("save", token, [field], "Save")
}

export fn save(ctx: web.Context, token: string): web.Validation {
    return live.submit(ctx, "save", token, [web.rule("title", maxLength: 80)])
}
```

The application authenticates the session, checks access to the resource and supplies a separate CSRF token from trusted session state. Generate it with `crypto.randomToken()` from `kscript/crypto` or another source of 32 random bytes encoded as 64 lowercase hexadecimal characters. Keep the expected token on the server. Never put login credentials in the form or trust a token supplied by the request as the expected value.

`live.form` posts to the current page. The action name is a fixed identifier, never a URL or executable expression. Labels, values, field errors and submit text are HTML-escaped. Use up to 126 unique text fields and 65,536 characters of display data. The [web input limits](../kscript-web/README.md) apply to the encoded submission including both hidden fields.

`live.submit` checks the route, method, browser fetch context when present, action name and CSRF token, then validates the remaining fields. Perform a write only when `result.ok` is true. Render the updated state or use `result.errors` to show errors beside each input. Requests can be replayed while a token is valid. For one-time actions, consume a token or enforce an idempotency key in the same transaction as the write.

The [integration example](../../tests/webstack-site.kscript) uses one temporary session and a create-only file for the saved title. Run `python3 -B tests/webstack.py /path/to/kscript /path/to/kscript-services` to exercise both backends.
