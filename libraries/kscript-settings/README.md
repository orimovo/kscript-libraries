# Settings of an application

`kscript/settings` gives a program its settings as one typed value. Each value comes from the environment, a `.env` file, `kscript.json` or a default in the source.

```kscript
import "kscript/settings" as settings

settings App {
    name: string = "Shop"
    port: int = 8080
    databaseUrl: hidden string?
}

echo "{App.name} listens on {App.port}"
echo App
echo settings.environment() ?? "no environment"
```

`App.port` is an `int`. `echo App` shows every value, and `<hidden>` for a secret.

## Fields

| Write | Meaning |
| --- | --- |
| `port: int = 8080` | May be left out |
| `replyTo: email?` | May be left out, and is then `null` |
| `databaseUrl: hidden string` | Required, and secret |
| `mail: Mail` | A group, with an interface `Mail { from: email, name: string = "Shop" }` |

A field is any type that text can give (`string`, `int`, `bool`, `duration`, `email`, your own `type` or `enum`), or a group of them. The interface of a group holds its defaults. A list or a map comes from `kscript.json` only, so write `tags: list<string>?` when it may be left out.

Only the files of your application declare settings. A library takes a value as a parameter. Write `export settings App { .. }` to use one block in several files.

## Give a value

`databaseUrl` is the variable `DATABASE_URL`, and `mail.from` is `MAIL_FROM`. The first source with a value wins.

| | Source | For |
| --- | --- | --- |
| 1 | `env(set: {..})` of the environment | One environment in `environments.kscript` |
| 2 | A variable of the shell, with `--read-env DATABASE_URL` | Servers |
| 3 | `.env.NAME` | One environment, on your machine |
| 4 | `.env` | Your machine |
| 5 | `config({..})` of the environment | One environment in `environments.kscript` |
| 6 | `"environments": {"staging": {"settings": {..}}}` in `kscript.json` | One environment |
| 7 | `"settings": {..}` in `kscript.json` | Everyone |
| 8 | The default in the source | |

```json
{
  "schemaVersion": 1,
  "settings": { "port": 8080, "mail": { "from": "shop@example.com" } },
  "environments": {
    "local": { "default": true },
    "staging": { "settings": { "port": 8081 } }
  }
}
```

A secret belongs in `.env.NAME` or the environment of the server. `kscript.json`, `config` and `env(set:)` refuse one, because other people read those files.

Two blocks that need the same names take a prefix. This one reads `MAIL_HOST`, and `"mail": {"host": ..}` in `kscript.json`.

```kscript
import "kscript/settings" as settings

settings Mail(prefix: "mail") {
    host: string = "localhost"
    port: int = 25
}

echo "{Mail.host}:{Mail.port}"
```

## When a value is missing or wrong

The program names every problem before it starts. `kscript env` shows each setting and where it comes from, without a secret.

```sh
kscript env main.kscript
kscript env main.kscript --env staging
```

| Call | Gives back |
| --- | --- |
| `environment()` | The name of the environment, or `null` |
| `sources(App)` | For each setting `field`, `variable` and `from`, such as `.env.local`. Never a value |
| `override(App, {..})` | Other values for one test |

`Invalid` is the error, with `problems`: a list of `field`, `variable`, `reason` (`missing` or `invalid`) and `from`.

## Tests

`kscript test` reads the defaults, `kscript.json` and `.env.test`. It reads no other `.env` file, so a test gives the same answer everywhere. Change a value for one test, also a secret one.

```text
fn testTakesAnotherPort() {
    settings.override(App, {port: 9000, databaseUrl: "sqlite://test"})
    assert(App.port == 9000)
}
```

## A program of its own

```sh
kscript build main.kscript --env production --out shop
DATABASE_URL=.. ./shop --read-env DATABASE_URL
```

`shop` holds the values of `kscript.json` and the name `production`. It reads no `.env` file.

`kscript deploy --env production --plan` lists the names that go along and the ones that the server must have. See [kscript/run](../kscript-run/README.md#values-of-a-deployed-app).
