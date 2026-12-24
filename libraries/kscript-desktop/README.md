# Desktop windows and dialogs

`kscript/desktop` opens windows with controls that look like the system they run on: macOS, Windows or GNOME, light or dark, with the accent colour of the system. It also shows short dialogs on Linux.

## Open a window

```kscript
import "kscript/desktop" as ui

fn counter(count: int): ui.Element => ui.column([
    ui.text("{count}", size: 32),
    ui.button("Add one", fn() => count + 1, primary),
])

echo ui.window("Counter", 0, counter, width: 320, height: 200)
```

`counter` draws a state. A handler returns the next state, and the window is drawn again. `ui.window` returns the last state when the window closes. When a handler throws, the window closes and the failure is yours to catch.

```sh
kscript run main.kscript --service /absolute/path/to/kscript-desktop
```

Declare the dependency with `"service": true`, as [below](#grant-a-display). The window program is `desktop/` in this repository: `cargo build --release --manifest-path desktop/Cargo.toml`. It reads the font and the colours of the system. It opens no files or links for a script and makes no network connection. It does not reach the clipboard of the system either: copy and paste work inside the window only.

A package that calls `kscript/desktop`, even only to draw, needs `"service": true` too. It can then open windows itself, so grant it as you would the application.

| Element | Use |
| --- | --- |
| `text`, `button`, `spacer` | `button` takes `primary`, `disabled` and `tooltip` |
| `field`, `area` | One line or several. `field` takes `onEnter` |
| `checkbox`, `select`, `slider` | `onChange` takes the new value |
| `column`, `row`, `grid`, `box` | Layout |
| `timer` | Runs `onTick` every so many milliseconds. A slow script gets one tick at a time |

## What a click reaches

A person can click or type just before the script draws again. Each event names what was on the screen: the place, the kind and the label of the element. When something else is there by then, or the element is `disabled`, the event is dropped.

| Case | Do this |
| --- | --- |
| Rows that look the same, such as a Delete button in each | Give each row a `key`, such as `key: item.id` |
| One form that shows one record after another | Give the form the `key` of its record |
| A label that changes while the element is used, such as one with a count in it | Give it a `key`. Without one, typing and dragging end there, and a second press made before the new label showed is dropped |

| Limit | Value |
| --- | --- |
| Elements in a window, with the options of each `select` | 4,096, up to 32 levels deep |
| One drawing, with its text | 1 MiB. ⚠️ A larger one stops the program and cannot be caught |
| Text a person can type into one element | 100,000 characters |
| Title | 256 bytes, without control characters or marks that reverse the text |

Anything else out of bounds is a `Desktop` failure, which `catch Desktop` handles.

⚠️ No field hides what is typed yet. A [hidden](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#hidden-fields) value never reaches a window by itself: it is refused until you call `reveal()`, and then shown as plain text.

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
| Colours | `#rgb`, `#rrggbb`, `#rrggbbaa`, a name, `accent`, or `accent/50` for half strength |
| Properties | `background`, `background-end`, `color`, `border-color`, `border-width`, `border-radius`, `shadow-color`, `shadow-y`, `shadow-blur`, `outline-color`, `outline-width`, `opacity`, `width`, `height`, `min-width`, `padding-x`, `padding-y`, `margin`, `font-size`, `font-weight` |

What a style leaves out stays the system's. An unknown property, state or colour stops the program before a window opens. `frame:` takes the size limits, `titlebar`, `scheme` and `system`, which previews another system's look.

Not there yet: menus, an application icon, and a packaged application. An application has one `--service` program, so a window and the dialogs below cannot be used together.

| System | State |
| --- | --- |
| macOS | Works. A scan of the new program can delay its first start past the five seconds `kscript` waits, which stops the script with `KS_TIMEOUT`. Run it again. After Quit in the menu, `ui.window` returns its state, and no other window can open in that run |
| Windows | Drawn in tests only, not yet tried on a real desktop |
| Linux | ⚠️ Does not open yet. `kscript` starts the program without `DISPLAY` or `WAYLAND_DISPLAY`, so it cannot find the display. Drawn in tests only |

Checks: `python3 -B tests/window.py /path/to/kscript` and `cargo test --manifest-path desktop/Cargo.toml`.

# Short Linux desktop dialogs

The package also provides synchronous plain-text alerts and confirmations through the optional `kscript-services` executable. Each dialog runs on the operator's configured local Linux display. Use the package in a trusted desktop application. Keep it out of web workers.

## Grant a display

Install `kscript/service@rc` followed by `kscript/desktop@rc` with `kscript lib add`. Add `"service": true` to the `kscript/desktop` dependency in the application manifest and run `kscript lib get`. Keep the existing pins. A project using local sibling copies can instead declare these dependencies.

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/service": {"path": "kscript-service"},
    "kscript/desktop": {"path": "kscript-desktop", "service": true}
  }
}
```

Put `kscript-services.json` beside the trusted provider binary in a private directory. Use mode 0600. The provider starts with a cleared environment. Supply the session's actual display number and absolute authority file path for X11.

```json
{"desktop":{"backend":"x11","display":":0","xauthority":"/home/alex/.Xauthority"}}
```

For a Wayland session supply its absolute socket path instead.

```json
{"desktop":{"backend":"wayland","socket":"/run/user/1000/wayland-0"}}
```

X11 requires `/usr/bin/xmessage` and reads all text from a private pipe. Wayland requires `/usr/bin/zenity` with support for plain text and timeouts. Its text occupies one argument and can appear in local process listings. Keep sensitive values out of dialog text. Neither backend uses a shell or accepts a program, display or option from KScript.

## Ask for a decision

Save this as `main.kscript`.

```kscript
import "kscript/desktop" as desktop

let answer = desktop.confirm("Notes", "Save this draft?", seconds: 4)
if answer == desktop.Answer.accepted {
    echo "Save requested"
}
```

```sh
kscript lock main.kscript
kscript run main.kscript --service /absolute/path/to/kscript-services --locked
kscript build main.kscript --out notes --locked
./notes --service /absolute/path/to/kscript-services
```

`desktop.alert` takes the same arguments with a single acknowledgement button. The system window title is always KScript. A nonblank heading and message appear inside the dialog. The UTF-8 limits are 128 bytes for the heading and 2,048 for the message. Only the message allows line feeds. Other control characters are rejected. A dialog lasts 1–4 seconds, defaulting to four, within the five-second service call budget.

Act only on `Answer.accepted`. The other [answers](src/types.kscript) cover cancellation, timeout, a disabled provider operation, invalid text, unavailable display or executable and unexpected replies. Omitting the executable grant raises `KS_GRANT`. The provider returns `unavailable` on other operating systems.

Run `python3 -B tests/delivery.py /path/to/kscript /path/to/kscript-services --x11` on Linux with Rust, Xvfb, xvfb-run, xauth and xmessage installed. This runs the locked VM and standalone dialogs on a private virtual display. The default suite skips native rendering.
