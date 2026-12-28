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

Put as many on a page as you like: `{Counter()}{Counter(count: 5)}`. Each keeps its own values. One that keeps nothing needs no field.

The [task board](../../examples/board/README.md) uses most of this page: dragging, saving by itself, search, keys and an export.

Add the packages with `kscript lib add`: `kscript/routes`, `kscript/component`, `kscript/view`, `kscript/html` and [the web dependencies](../kscript-web/README.md). There is nothing to set up.

One line in `kscript.json` is worth adding. It lets a browser keep the script, which it otherwise asks for on each page:

```json
{ "http": { "cacheControl": ["public, max-age=31536000, immutable"] } }
```

`kscript/routes` sends a page with a live component under a policy that also allows the scripts and requests of the same site. Inline scripts and other sites stay refused. A page without one keeps the [strict policy](../kscript-http/README.md). ⚠️ A `Content-Security-Policy` in [`headers`](../kscript-http/README.md#for-every-answer) of `kscript.json` replaces both. Give it `script-src 'self'` and `connect-src 'self'`, or the components work without their script.

On such a page the browser runs the scripts of your site, which are the `.js` files of `--public`. A file that you send with `routes.file` or `routes.bytes` is never one of them. ⚠️ So do not copy files of visitors into `--public`.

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

| `on:keydown.escape={close}` | Runs an action [when something happens](#when-something-happens) |
| `drag.card={card.id}`, `on:sort.card={place}` | [Drag and sort](#drag-and-sort) |
| `on:done.Row.add={heard}` | [Hears another component](#components-in-components) |
| `{Sales(year: 2026, later: "Loading sales")}` | Draws that part [when a person gets to it](#parts-that-load-later) |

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

## When something happens

Write `on:EVENT={action}` on any element. The call is checked when you build, like that of a button.

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

component Notes {
    text: string = ""
    open: bool = false
    saved: int = 0
    action save(text: string) => {text: text, saved: saved + 1}
    action show() => {open: true}
    action hide() => {open: false}
    ```html
    <div on:keydown.ctrl.k.page={show} on:keydown.escape.page={hide}>
    <form on:submit={save} on:input.1s={save}>
    <label>Note <textarea bind={text}></textarea></label> <button>Save</button>
    <span hidden data-show="unsent">Not saved yet</span>
    </form>
    <p role="status">Saved {saved} times</p>
    <k:if open><p>Control K opens this, and Escape closes it.</p></k:if>
    </div>
    ```
}

fn notes() => ```html
    <h1>Notes</h1>{Notes()}
```

routes { get("/notes", notes) }
````

| Event | When | Fills |
| --- | --- | --- |
| `keydown`, with keys such as `.enter`, `.escape`, `.up`, `.ctrl.k`, `.shift.tab` | The key is pressed in it. With `.page` anywhere. A field keeps the keys that somebody types in it, and a button or link keeps Enter and Space | `key` |
| `input`, `change` | Something in it is typed or chosen. `input` waits 250 ms | `value` |
| `focus`, `blur` | The focus comes into it, or leaves all of it | |
| `press`, `release` | The pointer goes down or up on it | `x`, `y`, from its top left corner, with what is scrolled away |
| `dblclick` | Two clicks | |
| `close`, `cancel` | A `<dialog>` closes | |
| `load` | It is on the page for the first time. A page that a [link](#go-on-after-an-action) brings is a new one | |
| `visible` | It comes into view, and again when more has come above it and it is still in view. One that failed waits until it comes into view again | |
| `every.5s` | Every 5 seconds, from 1 second | |
| `click` | Only on a `<button>`, so that a keyboard and a page without the script have it too | |

An action that takes `key: string` or `value: string` gets it by that name: `on:keydown={say}`.

| Word | Effect |
| --- | --- |
| `.500ms`, `.2s` | Waits until it has been quiet for that long |
| `.limit.2s` | Runs at once, and then not again for that long |
| `.once` | Runs once for each element |
| `.self` | Not for something inside it |
| `on:input.1s={save}` on a form with `on:submit={save}` | The form saves itself |

`every` stops when its element is no longer drawn. It rests while nobody sees the page and while there is no connection.

## Components in components

Each keeps its own values. A component hears what another has done with `on:done.NAME.ACTION`:

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

component Row {
    id: int
    count: int = 0
    action add(times: int) => {count: count + times}
    ```html
    <button on:click={add(1)}>Row {id} is {count}</button>
    ```
}

component Rows {
    total: int = 0
    action heard(times: int) => {total: total + times}
    ```html
    <ul on:done.Row.add={heard}><k:for id in [1, 2]><li>{Row(id: id)}</li></k:for></ul>
    <p role="status">{total} in all</p>
    ```
}

fn rows() => ```html
    <h1>Rows</h1>{Rows()}
```

routes { get("/rows", rows) }
````

| Rule | Detail |
| --- | --- |
| Which one is heard | Every `Row` inside this component. `on:done.Row.add.page` hears each one on the page |
| What it gets | The inputs of the same name, here `times`. Give others in the call: `heard(times: 1)` |
| A hidden input | Is never told. The build says so |
| When it runs | After the action, for the person who pressed, in the same answer. Not after one that was refused |
| One that hears does not set off others | So two components cannot go round in a circle |
| Rows that move | A component is known by the `id` that it gets, or that of its record. It keeps its values when the list is sorted, and loses them when the record is gone |
| Where it may stand | Not in a form with `on:submit`, and not right inside a `<table>` or `<tr>`: put it in a `<td>` |

## Drag and sort

````kscript
import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

component List {
    order: list<int> = [1, 2, 3]
    action place(item: int, at: int) => {order: order->filter(fn(one) => one != item)->insert(at, item)}
    action erase(item: int) => {order: order->filter(fn(one) => one != item)}
    ```html
    <ol on:sort.card={place}><k:for n in order><li drag.card={n}>Card {n}</li></k:for></ol>
    <p on:drop.card={erase}>Drop a card here to remove it</p>
    ```
}

fn cards() => ```html
    <h1>Cards</h1>{List()}
```

routes { get("/cards", cards) }
````

| Rule | Detail |
| --- | --- |
| `drag.card={n}` | What is dragged, and its value. `card` is a name that you choose |
| `on:sort.card={place}` | Gets `item`, and `at`: its place in the list when the item itself is taken out |
| `on:drop.card={erase}` | Gets `item`, and `x` and `y` in the place if the action takes them. By keyboard that is the middle |
| More than one list | Say which: `on:sort.card={place(column: "done")}` |
| Who may drop what | Only an item that the page shows this person, and only where the page takes it. Else 403 |
| By keyboard | Alt with an arrow key moves the item in its list, or to the next one. A screen reader hears the new place |
| ⚠️ By touch | Phones do not drag. Give each item buttons as well |
| For your style sheet | `data-dragging` on the item, `data-over` on the place, `data-before` and `data-after` where it would land |

## Over the page

A `<dialog>`, and any element with `popover`, is drawn over the whole page wherever it stands, so it can stay in its component. It stays open when the component is drawn again.

```text
<button popovertarget="filters">Filters</button>
<div id="filters" popover><button on:click={clear}>Clear</button></div>
```

For a tool bar or a side panel somewhere else, put a second component there that [hears](#components-in-components) the first with `on:done.NAME.ACTION.page`.

## Parts that load later

`{Sales(year: year, later: "Loading sales")}` puts the text there first. The part, with its arguments, runs when the text comes into view. Without the script the text is a button.

## Go on after an action

| Write in the action | Effect |
| --- | --- |
| `component.unchanged()` | The page stays as it is and nothing is drawn. For an action that changes no value the component shows or keeps |
| `component.go(routes.url(show, id: note.id))` | The browser goes to that page of this site. An address that answers with a file becomes a download. It also works when the action removed what the page shows |
| `component.download("sales.csv", text->toBytes())` | Gives a file of up to 512 KiB. Other letters than `a-z`, `0-9`, `.` and `_` in the name become `-` |

`{component.links()}` once in your layout follows the links of the site without a full load. What has `data-keep` and an `id`, such as a player, goes on. `data-full` on a link loads that page as usual. Write it, or `download`, on a link to a file. A page with other styles or scripts is loaded in full. ⚠️ A page that has the links and no live component keeps the strict policy, so its links load as usual. To change that, list the text of `http.livePolicy` as `contentSecurityPolicy` in `kscript.json`.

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
| `data-show="failed"` | Shown when no good answer came. ⚠️ The action may still have run. There is one already, so write it only to choose the words |
| `data-show="changed"` | Shown when the press was refused, as something had changed. There is one already |
| `data-show="unsent"` | Shown while something in the form, or outside forms, is typed and not yet sent |
| `data-show="offline"` | Shown while the browser has no connection |
| `data-progress` on `<progress>` | Counts the bytes of a file |
| `aria-busy="true"` | On the component and the pressed button while a press is on its way |
| `data-keep` | Nothing in this element is changed by an update |
| `data-grow` on a `<textarea>` | It is as tall as what is in it, in every browser |
| `autofocus` | An input that an action brings in gets the focus |
| `data-error` on the text of `{error(name)}` | For your style sheet. The input gets `aria-invalid` and `aria-describedby` |

The focus, the text in other inputs, scroll places and open `<details>` stay as they are. A second press waits for the first, and the script never sends one again by itself. When the page of a press is gone, such as that of a removed note, the browser loads the address again.

## Your own scripts

A script from `--public` can listen. Both events start at the component and reach `document`. A check of one input, from `bind.blur` or `bind.live` in a form, runs no action and sends neither.

| Event | When | `event.detail` |
| --- | --- | --- |
| `live:send` | A press is about to be sent | `id` of the component and `call`: the action with its arguments, such as `add` or `say {"what":"hi"}`. Empty for a bound input outside a form |
| `live:drawn` | The answer is in place, or none came | `id`, `call` and `status`, which is `undefined` without an answer |

```text
document.addEventListener("live:drawn", event => {
    if (event.detail.status !== 200) console.warn("not done", event.detail.call);
});
```

To run an action from your script, give its button an `id` and call `click()` on it. Keep a widget that your script draws in an element with `data-keep`.

## What the server does

A press posts to the page itself. The [page function](../kscript-routes/README.md) runs again, with its guards, for the person who asks.

| Rule | Reason |
| --- | --- |
| The page function runs twice for each press, and up to four times | Once to see what the page offers, once to draw the result. Once more for files over 1 MiB, for a component that [hears another](#components-in-components), or for an item dragged from a component further down. Keep changes in actions, never in the page function |
| Only fields that changed travel, signed, in the page | What the page passed in is read again each time |
| What the page passed in and an action reads must still be the same | Else 409. `Row(id: 1)` never removes the row that took its place. Name the field that says which record it is `id`, or let its name end in `Id` |
| The text is bound to the component, the page and the person | A person is a cookie whose name ends in `session`, `sessionid`, `sessid`, `sid`, `auth`, `token` or `guest`, that of `kscript/auth` or `kscript/session`, or the `Authorization` header |
| ⚠️ Give your session cookie one of those names | Only such a cookie, or the `Authorization` header, binds a page to a person |
| ⚠️ A page with a form never sends `Referrer-Policy: no-referrer` | The browser then posts `Origin: null` and the application answers 403, with or without the client |
| ⚠️ A cookie of those names that changes with every page | Every press is then refused. Keep its value for the session |
| At most 16 KiB for each component, for 12 hours | Keep an id in a field, and read the rest when the page is drawn |
| ⚠️ A page of at most 1 MiB, with at most 256 changed components | A larger page is a 500. Show long lists in parts. Above 256, the others start again |
| ⚠️ The text is signed, not secret | A person can read a changed field in the source of the page |
| A `hidden` field, a `private` one and a model that is not `exposed` never travel | The build says so, and names the field |
| ⚠️ Pass a revision for a change that may happen once, as the [issue tracker](../../examples/issues-web/README.md) does | A page holds for 12 hours, and each press is checked against the data of that moment |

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

Buttons and forms work as plain forms. Typing, dragging and the other events need the script, so give what matters a button too. A press loads the page again with the new values. The components around the pressed one keep theirs, and others on the page start again. On a site without TLS that is not `localhost`, a browser hides where a plain form comes from, so it is refused.

The script is [one file](client/component.js) without dependencies, 26.0 kB as sent before compression. [Another](client/more.js) of 7.3 kB comes only on a page with `drag`, `data-drop` or `component.links()`. `kscript/routes` serves both under addresses that name their contents.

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

## Keep for this visitor

A field stays for one page. To find a value again at the next visit, pass the request in and keep it with [kscript/session](../kscript-session/README.md), which needs its rights and the service provider.

````kscript
import "kscript/component" as component
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/session" as session
import "kscript/view" as view

fn kept(request: http.Request): string => session.get(request, "filter") ?? "none"

component Filter {
    request: http.Request
    action choose(filter: string) { session.put(request, "filter", filter) }
    ```html
    <form on:submit={choose}><label>Filter <input bind={filter}></label> <button>Keep</button></form>
    <p>Kept: {kept(request)}</p>
    ```
}

fn home(request: http.Request) => ```html
    <h1>Books</h1>{Filter(request: request)}
```

routes { get("/", home) }
````

## Text as it is made

`<p data-stream="/answer/7"></p>` opens a `kscript/socket` route of this site and adds each message to the element as text. A redraw leaves what has arrived while the address is the same. It works on a page that holds a live component. The program takes the socket with `socket.receive()` and `socket.accept`, listing the site in `origins`, and sends the pieces with `socket.send`.

