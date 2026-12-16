# Short Linux desktop dialogs

`kscript/desktop` provides synchronous plain-text alerts and confirmations through the optional `kscript-services` executable. Each dialog runs on the operator's configured local Linux display. Use the package in a trusted desktop application. Keep it out of web workers.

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
