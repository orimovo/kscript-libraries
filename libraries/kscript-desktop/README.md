# Desktop windows

`kscript/desktop` opens windows with controls that look like the system they run on: macOS, Windows or GNOME, light or dark, with the accent colour of the system.

## Open a window

```kscript
import "kscript/desktop" as ui

fn counter(count: int): ui.Element => ui.column([
    ui.title("Counter: {count}"),
    ui.text("{count}", size: 32, align: "center"),
    ui.button("Add one", fn() => count + 1, primary),
    ui.timer(1s, fn() => count + 1),
])

echo ui.window("Counter", 0, counter, width: 320, height: 200)
```

```sh
kscript lib add kscript/desktop@rc
kscript counter.kscript
```

`counter` draws a state. A handler returns the next state, and the window is drawn again. `ui.window` returns the last state when the window closes, so this prints the last count. A window stays open as long as the person wants: waiting costs no steps and has no time limit.

⚠️ `kscript counter.kscript` finds the window program in the library release. No release has one yet. Until then build it from this repository and name it:

```sh
cargo build --release --manifest-path desktop/Cargo.toml
kscript counter.kscript --service desktop=/absolute/path/to/kscript-desktop
```

## Save a file, and open a second window

```kscript
import "kscript/desktop" as ui
import "kscript/io" as io

fn title(name: string): ui.Element => ui.column([
    ui.field("Title", name, onLeave: fn(text) => text),
    ui.row([ui.button("Cancel", fn() => ui.close("")), ui.button("Add", fn() => ui.close(name), primary)]),
])

fn add(notes: list<string>): list<string> {
    let name = ui.window("New note", "", title, width: 260, height: 120)
    if name == "" => return notes
    let next = notes->push(name)
    io.replaceText("notes.txt", next->join("\n"))
    return next
}

fn view(notes: list<string>): ui.Element => ui.column([
    ui.row([
        ui.button("New note", fn() => add(notes)),
        ui.button("Clear", fn() => ui.confirm("Remove all notes?", yes: "Remove") ? notes->slice(0, 0) : notes),
    ]),
    ui.column([ui.list(notes.length, fn(at) => ui.text(notes[at]))], scroll),
])

let none: list<string> = []
ui.window("Notes", none, view)
```

```sh
kscript notes.kscript --edit notes
```

| Call | What it does |
| --- | --- |
| `ui.window` in a handler | Opens over the window it came from, which waits below. Returns the last state. Up to 8 stand on each other |
| `ui.close(state)` | Closes the window whose handler calls it, with this state |
| `ui.confirm(question)` | True for yes. False for no, Escape or a closed window |
| `ui.alert(message)` | Waits until the person has read it |

A view only draws: a window it tries to open is refused.

## Menus

```kscript fragment
ui.menu("File", [
    ui.item("New", add, keys: "mod+n"),
    ui.item("Save", save, keys: "mod+s", disabled: notes.length == 0),
    ui.line(),
    ui.menu("Recent", recent->map(fn(name) => ui.item(name, fn() => open(name)))),
])
```

It stands anywhere in the view and takes no room there.

| Part | Rule |
| --- | --- |
| Where it shows | macOS: the menu bar of the system. Windows: the bar of the window. Linux, and a second window on Windows: a bar inside the window |
| `keys` | `mod` (Cmd on macOS, Ctrl elsewhere), `alt` and `shift`, then a letter, a digit or a key such as `f5`. They work while a person types |
| Refused | The same keys twice, a key that does not exist, and keys of text fields or the system such as `mod+c` and `mod+q` |
| `ui.menu(title, items, app)` | The items stand in the menu with the name of the app on macOS, and in an ordinary menu elsewhere |
| Edit, and About of a packaged app | There without a word from you |

## Make an app

```sh
kscript build --app
```

This makes `Notes.app`, or a folder with `Notes.exe` or the Linux program `Notes`. A person opens it with a double click and needs no KScript. Its name, icon and rights are under `app` in `kscript.json`. The [guide](https://github.com/orimovo/kscript-lang/blob/main/docs/desktop.md#make-an-app-to-open-with-a-double-click) has the settings, who grants what, and what the person sees the first time.

## Who may do what

| Who | Can do |
| --- | --- |
| A handler you write | What the run was given, such as `--edit notes` or `--exec`, and what your program was given for a database or an HTTP client |
| `kscript/desktop` itself | Show its window. It has no right to files, programs or the network |
| The window program | Draw, and tell what was clicked and typed. It gets no address, file or setting of yours |
| Another library that calls your handlers | Nothing, until you set `"handlers": true` for it in `kscript.json` |

⚠️ `kscript/queue`, `kscript/job` and `kscript/schedule` hold functions of their own that reach a service. Beside a window they need `"service": true` for `kscript/desktop`, and the build says so.

## When something fails

| Where | What happens |
| --- | --- |
| A handler, or a drawing after the first | The window says what went wrong and keeps the state it had. The terminal gets the whole report. The next event that works takes the message away |
| The first drawing | `ui.window` throws, as there is nothing to show |
| A handler that never ends | It stops after 50,000,000 steps. If the person closes the window meanwhile, the window goes at once, and the program ends when the handler takes 30 seconds more |
| No memory left, or a limit of the whole run such as `--deadline` | The program ends |

## Elements

| Element | Use |
| --- | --- |
| `text` | `size`, `bold`, `align: "center"`. It wraps, or ends in dots with `wrap: false` |
| `button` | `primary`, `disabled`, `tooltip` |
| `field`, `area` | `onChange` gets every letter. `onLeave` gets the trimmed text once the person leaves the field or presses Enter. `field` has `onEnter` too |
| `number` | `min`, `max` and `step`. The handler only gets numbers that fit, and the field says what is wrong with others. A whole `step` gives an `int` |
| `select` | Takes texts, or `ui.choice(label, value)`. Two choices may share a label |
| `checkbox`, `slider` | `onChange` takes the new value |
| `box` | A background, a border or padding around one element. With `onClick` all of it is a button |
| `tip(element, text)` | Words that show when the pointer rests on any element |
| `title` | The title of the window. Draws nothing |
| `timer(1s, onTick)` | From 16ms. A slow script gets one tick at a time. It rests while another window is open over it |
| `spacer` | Room between two elements |

## Layout

```kscript
import "kscript/desktop" as ui

struct Order { size: string = "m", count: int = 1 }

fn view(order: Order): ui.Element => ui.column([
    ui.row([ui.button("Tea", fn() => order), ui.button("Coffee", fn() => order), ui.button("Milk", fn() => order)], wrap),
    ui.select("Size", [ui.choice("Small", "s"), ui.choice("Medium", "m")], order.size, fn(size) => order->set("size", size)),
    ui.number("Count", order.count, fn(count: int) => order->set("count", count), min: 1, max: 99),
    ui.column([ui.list(100000, fn(at) => ui.text("Row {at + 1}"))], scroll),
    ui.tip(ui.text("Free delivery", style: {color: "seagreen"}), "From ten orders"),
], align: "stretch")

ui.window("Order", Order(), view)
```

| Part | What it does |
| --- | --- |
| `column`, `row` | `align:` is `start`, `center`, `end` or `stretch`, across the direction they go |
| `row(..., wrap)` | Goes on below where it is full. It cannot stretch |
| `column(..., scroll)` | Takes the height that is left, or its own `height`, and scrolls inside |
| `list(count, row, height:)` | Asks only for the rows near the screen. Every row has the same height |
| `grid(columns, ...)` | Equal columns |

Every element takes `width`, `margin`, `paddingX`, `paddingY` and `background` in its `style`.

## What a click reaches

A person can click or type just before the script draws again. Each event names what was on the screen: the place, the kind and the label of the element. When something else is there by then, or the element is `disabled`, the event is dropped.

| Case | Do this |
| --- | --- |
| Rows that look the same, such as a Delete button in each | Give each row a `key`, such as `key: item.id` |
| One form that shows one record after another | Give the form the `key` of its record |
| A label that changes while the element is used, such as one with a count in it | Give it a `key`. Without one, typing and dragging end there, and a second press made before the new label showed is dropped |

| Limit | Value |
| --- | --- |
| Elements in a window, with the options of each `select` | 4,096, up to 32 levels deep. More is an error in the window. Use `ui.list` |
| One drawing, with its text | 1 MiB |
| Text a person can type into one element | 100,000 characters |
| Title | 256 bytes, without control characters or marks that reverse the text |
| Icon | A PNG of up to 256 KB |

⚠️ No field hides what is typed yet. A [hidden](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#hidden-fields) value never reaches a window by itself: it is refused until you call `reveal()`, and then shown as plain text.

## Arabic, Hebrew and other text from the right

Write it like any text. It is drawn in reading order, Arabic letters are joined, and numbers and Latin words inside it keep their direction. A `ui.text` or a field that starts with such a letter stands at the right, unless you give `align`. The computer needs a font with those letters.

⚠️ The window itself is not mirrored: rows, check boxes and sliders stay left to right. In a field, a selection over both directions can highlight the wrong part, though copying gives the right text.

## The window itself

```kscript fragment
ui.window("Player", state, view, width: 400, height: 90,
    frame: {titlebar: "border", taskbar: false, icon: io.readBytes("icon.png"), scheme: "dark", minWidth: 300})
```

| `frame` | Value |
| --- | --- |
| `titlebar` | `system`, `border` for the edge without a title bar, or `none`. Without a title bar the empty parts of the window move it |
| `taskbar` | `false` leaves it out of the taskbar on Windows. On macOS, on the first window of a program, it leaves the program out of the Dock and the task switcher. Linux ignores it |
| `icon` | A PNG for the window. macOS shows it in the dock |
| `scheme`, `system` | `light` or `dark`, and the look of another system |
| `minWidth`, `minHeight`, `maxWidth`, `maxHeight`, `resizable`, `minimizable`, `maximizable` | What the person can change |

A window opens in the middle of the screen, and a second one over the first.

## Draw a component

A [component](../kscript-component/README.md) can say how it looks in a window, beside its `html`. This needs a `kscript` with `look`, newer than 0.16.0.

```text
component Counter {
    count: int = 0
    action add() => {count: count + 1}

    look ui => ui.button("Add one ({count})", add)
}

component Pair {
    left: Counter
    right: Counter
    fn keepLeft(next: Counter) => {left: next}
    fn keepRight(next: Counter) => {right: next}

    look ui => ui.row([
        ui.nest(Counter.ui(left), keepLeft),
        ui.nest(Counter.ui(right), keepRight),
    ])
}

ui.window("Counters", {left: {count: 0}, right: {count: 0}}, Pair.ui)
```

`ui.nest(element, keep)` puts one look inside another. `keep` takes the next state of the inner component and returns the next state around it.

## Style it

A `ui` block changes every element of a kind, or a variant of it:

````kscript fragment
let theme = ```ui
button { border-radius: 12px; }
button.danger { background: red; color: white; }
button.danger:hover { background: #b3261e; }
box.card { background: accent/10; padding-x: 16; padding-y: 12; }
```

ui.window("Notes", notes, view, styles: theme)
ui.button("Delete", remove, variant: "danger")
ui.text("Notes", style: {size: 22, weight: "bold"})   // one element only
````

| Part | Accepted |
| --- | --- |
| States | `hover`, `pressed`, `focus`, `disabled`, `selected` |
| Colours | `#rgb`, `#rrggbb`, `#rrggbbaa`, every colour name of the web, `transparent`, `accent`, or `accent/50` for half strength |
| Properties | `background`, `background-end`, `color`, `border-color`, `border-width`, `border-radius`, `shadow-color`, `shadow-y`, `shadow-blur`, `outline-color`, `outline-width`, `opacity`, `width`, `height`, `min-width`, `padding-x`, `padding-y`, `margin`, `font-size`, `font-weight` (`light`, `regular`, `medium`, `bold`), `text-align` |

`window { background: #101418; padding-x: 20; }` styles the window itself. What a style leaves out stays the system's. An unknown property, state or colour stops the program before a window opens.

## State

| System | State |
| --- | --- |
| macOS | Tried with real windows |
| Linux | Tried with real windows on a private X11 display in the branch run. Not yet tried by hand, nor on Wayland |
| Windows | Drawn in tests. No real window has been opened yet: the branch run of 24 December had no OpenGL 2 |

Not there yet: dialogs to choose a file, a packaged app signed by its maker, an icon beside the clock, notifications, pictures, drag and drop, and text from right to left.

The window program is `desktop/` in this repository. It reads the fonts and the colours of the system, and the clipboard when a person copies or pastes. It opens no files or links for a script and makes no network connection.

| Check | What it covers |
| --- | --- |
| `python3 -B tests/window.py KSCRIPT` | Every window rule, with a stand-in for the window program |
| `python3 -B tests/window.py KSCRIPT SERVICES` | A window with a database and an HTTP client |
| `python3 -B tests/window_program.py KSCRIPT WINDOW_PROGRAM` | Real windows, for two seconds. On Linux also the clipboard, and a computer without a screen |
| `python3 -B tests/app_program.py KSCRIPT WINDOW_PROGRAM` | A packaged app: built, looked into with the tools of the system, opened, and broken. `--shell` opens it as a double click does |
| `python3 -B tests/desktop_samples.py KSCRIPT [WINDOW_PROGRAM]` | The [samples](../../examples/desktop/README.md), and what `kscript make` writes |
| `python3 -B tests/desktop_editor.py KSCRIPT` | What the editor offers and says |
| `cargo test --manifest-path desktop/Cargo.toml` | Drawing, layout and events, without a screen |
