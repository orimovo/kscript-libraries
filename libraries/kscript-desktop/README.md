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

`counter` draws a state. A handler returns the next state, and the window is drawn again. `ui.window` returns the last state when the window closes.

```sh
kscript run main.kscript --service /absolute/path/to/kscript-desktop
```

Declare the dependency with `"service": true`, as [below](#grant-a-display). The window program is `desktop/` in this repository: `cargo build --release --manifest-path desktop/Cargo.toml`. It reads the font of the system and makes no network connection.

| Element | Use |
| --- | --- |
| `text`, `button`, `spacer` | `button` takes `primary`, `disabled` and `tooltip` |
| `field`, `area` | One line or several. `field` takes `onEnter` |
| `checkbox`, `select`, `slider` | `onChange` takes the new value |
| `column`, `row`, `grid`, `box` | Layout |
| `timer` | Runs `onTick` every so many milliseconds. A slow script gets one tick at a time |

Give the rows of a list a `key`, such as `key: item.id`. A click made just before the list changed is then dropped instead of reaching the row that moved up.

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

Not there yet: menus, an application icon, and a packaged application. An application has one `--service` program, so a window and the dialogs below cannot be used together. Windows and Linux are drawn in tests only, not yet tried on a real desktop.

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
