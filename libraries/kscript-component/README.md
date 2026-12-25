# kscript/component

Live pieces of a page, written only in KScript. A component keeps its own values between clicks. You write no store, no route, no token and no JavaScript.

⚠️ Preview. It needs a compiler newer than 0.16.0.

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

component Counter {
    count: int = 0
    action add() => {count: count + 1}
    ```html
    <button on:click={add}>Count is {count}</button>
    ```
}

fn home() => ```html
    <h1>Hello</h1>{Counter()}
```

routes { get("/", home) }
````

Put as many on a page as you like: `{Counter()}{Counter(count: 5)}`. Each keeps its own values.

Add the packages with `kscript lib add`: `kscript/routes`, `kscript/component`, `kscript/view`, `kscript/html` and [the web dependencies](../kscript-web/README.md). Then add this once to `kscript.json`, so that the browser may load the script that `kscript/routes` serves:

```json
{
  "http": {
    "contentSecurityPolicy": ["default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"],
    "cacheControl": ["public, max-age=31536000, immutable"]
  }
}
```

The first line is the text of `component.policy`. It allows no inline script and no other site. Without it every button still works, as a form that loads the page again. The second line lets a browser keep the script. Without it the browser asks for it on each page.

## What you write

| In the markup | What it does |
| --- | --- |
| `on:click={add}` on a button | Runs `action add()` |
| `on:click={remove(item.id)}` | Runs it with values that the page chose |
| `<form on:submit={save}>` | Runs it with what the person typed |
| `bind={title}` inside such a form | One input for the parameter `title` |
| `bind={query}` outside a form | One input for the field `query`. The next press sends it |
| `bind.live={query}` | Draws again 250 ms after the last key, or at once for a select or a tick box |
| `bind.live.500ms={query}` | The same, with another wait |
| `bind.change={query}` | Draws again when the value is complete |
| `bind.blur={title}` | Checks the input when the person leaves it |
| `bind.live={query} bind.address` | Also puts the value in the address of the page, so a link or a reload keeps it |
| `on:click={draw}` | Draws again and does nothing else, for people without JavaScript |
| `{error(title)}` | What is wrong with that input |

An action returns the fields that change. Return nothing to keep them all.

## A button with values

No form and no hidden field for each row.

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

struct Item { id: int, name: string }

fn stock(): list<Item> => [{id: 1, name: "Tea"}, {id: 2, name: "Bread"}]

component Basket {
    gone: list<int> = []
    computed items(): list<Item> => stock()->filter(fn(item) => not (item.id in gone))
    action remove(id: int) => {gone: gone->push(id)}
    ```html
    <ul><k:for item in items()>
    <li data-key="{item.id}">{item.name} <button on:click={remove(item.id)}>Remove {item.name}</button></li>
    </k:for></ul>
    ```
}

fn basket() => ```html
    <h1>Basket</h1>{Basket()}
```

routes { get("/basket", basket) }
````

`data-key` tells the browser which row is which, so the focus stays on the right one. The server runs `remove(1)` only if the page, drawn again for this person, still has that button. Nobody can send `remove(99)`, or press a button that is disabled or hidden from them.

## Search while typing

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

fn books(): list<string> => ["Dune", "Emma", "Ulysses"]

component Search {
    query: string = ""
    computed found(): list<string> => books()->filter(fn(title) => title->lower()->contains(query->lower()))
    ```html
    <label>Search <input type="search" bind.live={query} bind.address></label>
    <button on:click={draw}>Search</button>
    <p role="status">{found().length} found</p>
    <ul><k:for title in found()><li>{title}</li></k:for></ul>
    ```
}

fn search(query: string = "") => ```html
    <h1>Books</h1>{Search(query: query)}
```

routes { get("/search", search) }
````

The page function takes `query` from the address and passes it on, so `/search?query=dune` works as a link.

## A form with typed inputs

The types of the action check the form. A refused form keeps what was typed and says what is wrong beside each input.

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

type Title with [string] { min: 3, max: 20 }
type Seats with [int] { min: 1, max: 10 }
enum Size { small, large }

component Order {
    saved: string = ""
    action add(title: Title, seats: Seats, notes: string, gift: bool, size: Size, tags: list<string>) {
        return {saved: "{title}, {seats} seats, {size}"}
    }
    ```html
    <form on:submit={add}>
    <p><label>Title <input bind.blur={title}></label> {error(title)}</p>
    <p><label>Seats <input type="number" bind={seats}></label> {error(seats)}</p>
    <p><label>Notes <textarea bind={notes}></textarea></label></p>
    <p><label><input type="checkbox" bind={gift}> Gift</label></p>
    <fieldset><legend>Size</legend>
    <label><input type="radio" value="small" bind={size}> Small</label>
    <label><input type="radio" value="large" bind={size}> Large</label> {error(size)}</fieldset>
    <p><label>Tags <select multiple bind={tags}><option value="new">New</option><option value="old">Old</option></select></label></p>
    <button>Save</button>
    </form>
    <p role="status">{saved}</p>
    ```
}

fn order() => ```html
    <h1>Order</h1>{Order()}
```

routes { get("/order", order) }
````

| Control | Type |
| --- | --- |
| Text, `textarea`, `type="email"`, `type="date"` and the like | `string`, `int`, `float`, or a type with rules |
| `type="number"` | `int` or `float`. An `int?` left blank is `null` |
| One tick box | `bool` |
| Tick boxes with a `value`, or `select multiple` | `list<string>`, `list<int>` or a list of an enum |
| Radio buttons or a `select` | An enum, `string` or `int`. Only a value that the page offers is taken |
| `type="file"`, with `multiple` for a list | `http.Upload` or `list<http.Upload>` |
| `type="password"` | `string`, only in a form. It is never sent back to the page, and neither is what was typed into an input of a `hidden` type |

The build refuses a control that does not fit its type, and names the one that does.

## Files

```text
struct Photo with [http.Upload] { rule size <= 3000000 }

action add(photo: Photo) { let kept = photo->save(photo.name) ... }

<form on:submit={add} data-drop>
<label>Photo <input type="file" bind={photo} accept="image/*"></label> {error(photo)}
<button>Send</button> <progress hidden data-show="busy" data-progress max="100" aria-label="Sent"></progress>
</form>
```

The rule on `size` sets how much the server takes, for this form only. `data-drop` also takes files that are dropped on the form. Choose the folder with `--write`, as for [any upload](../kscript-routes/README.md).

## What the person sees

| Mark | Effect |
| --- | --- |
| `data-show="busy"` | Shown while a press is on its way. The section also has `aria-busy` |
| `data-show="failed"` | Shown when the press did not arrive. There is one already, so write it only to choose the words |
| `data-show="changed"` | Shown when the press was refused, as something had changed. There is one already |
| `data-progress` on `<progress>` | Counts the bytes of a file |
| `data-error` on the text of `{error(name)}` | For your style sheet. The input gets `aria-invalid` and `aria-describedby` |

The focus, the text in other inputs, scroll places and open `<details>` stay as they are. A second press waits for the first, and nothing is ever sent twice.

## What the server does

A press posts to the page itself. The [page function](../kscript-routes/README.md) runs again, with its guards, for the person who asks.

| Rule | Reason |
| --- | --- |
| The page function runs twice for each press, and three times for files over 1 MiB | Once to see what the page offers, once to draw the result. Keep changes in actions, never in the page function |
| Only fields that changed travel, signed, in the page | What the page passed in is read again each time |
| What the page passed in and an action reads must still be the same | Else 409. `Row(id: 1)` never removes the row that took its place. Name the field that says which record it is `id`, or let its name end in `Id` |
| The text is bound to the component, the page and the person | A person is a cookie whose name ends in `session`, `sessionid`, `sessid`, `sid`, `auth`, `token` or `guest`, that of `kscript/auth`, or the `Authorization` header |
| ⚠️ With a session cookie of another name, a page is not bound to a person | Somebody who has a copy of it can press it, with their own rights. The cookie of `kscript/session` is one of these, because a press may be what starts it |
| ⚠️ A page with a form never sends `Referrer-Policy: no-referrer` | The browser then posts `Origin: null` and the application answers 403, with or without the client |
| ⚠️ A cookie of those names that changes with every page | Every press is then refused. Keep its value for the session |
| At most 16 KiB for each component, for 12 hours | Keep an id in a field, and read the rest when the page is drawn |
| ⚠️ The text is signed, not secret | A person can read a changed field in the source of the page |
| A `hidden` field, a `private` one and a model that is not `exposed` never travel | The build says so, and names the field |
| ⚠️ Inside the 12 hours a page can be sent again | It is checked against the data of that moment. Pass a revision for a change that may happen once, as the [issue tracker](../../examples/issues-web/README.md) does |

The key is made at each start. With more than one process, or to keep pages open over a restart, set `KSCRIPT_SECRET` to at least 32 random bytes. A short one stops the start.

| Answer | When |
| --- | --- |
| 200 | It ran. The page is drawn with fresh data |
| 422 | An input is wrong. Nothing changed |
| 403 | The page does not offer that press to this person, or the action threw `Forbidden` |
| 409 | The page is too old, of another person, no longer has the component or now shows another record there |
| 400 | One text of a plain form is over 8,192 bytes as sent, or there are over 512 inputs. A letter outside ASCII counts 6 bytes or more |
| 413 | The files are larger than the form takes |

## Without JavaScript

Everything above works as plain forms, apart from typing, leaving and dropping, which need the script. A press loads the page again with the new values. Values of other components on the page start again. On a site without TLS that is not `localhost`, a browser hides where a plain form comes from, so it is refused.

The script is [one file](client/component.js) without dependencies, 15,642 bytes as sent. `kscript/routes` serves it under an address that names its contents.

## Test a component

`Counter.apply` runs an action and returns the next values. `Counter.view` draws them. Neither needs a server.

````kscript
import "kscript/component" as component
import "kscript/view" as view

component Counter {
    count: int = 0
    action add() => {count: count + 1}
    ```html
    <button on:click={add}>Count is {count}</button>
    ```
}

let now: Counter = {count: 1}
let next = Counter.apply(now, Counter.Action.add, {})
echo next.count
````

A component can also say how it looks in a [terminal](../kscript-terminal/README.md) or a [window](../kscript-desktop/README.md).
