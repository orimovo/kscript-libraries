# Serve a greeting in two languages

The [handler](main.kscript) uses `kscript/i18n` to select English at `/` or French at `/fr`. It removes the locale prefix before matching the method and path with `kscript/router`. The route name selects a message. The [page component](_components/page.kscript) escapes the translated text, including the optional `X-Name` header, with `kscript/html`.

From the repository root, copy the app and its four packages into a temporary directory. Use a host-enabled CLI and the supplied lock.

```sh
app=$(mktemp -d)
cp -R examples/localized/. "$app/"
cp -R libraries/kscript-html libraries/kscript-http libraries/kscript-i18n libraries/kscript-router "$app/"
cd "$app"
kscript check main.kscript --locked
kscript run main.kscript --serve --listen 127.0.0.1:8080 --locked
```

In a second terminal, try both languages and a missing page.

```sh
curl -i http://127.0.0.1:8080/
curl -i -H 'X-Name: Jo & <friends>' http://127.0.0.1:8080/fr
curl -i http://127.0.0.1:8080/fr/missing
```

Look for `Hello, Ada!`, `Bienvenue, Jo &amp; &lt;friends&gt; !` and a 404 response. Press Ctrl+C to stop the server.

Run `python3 -B tests/localized.py /absolute/path/to/kscript` from the repository root to test both the locked VM and a standalone executable on loopback. The build needs Rust and a native linker.
