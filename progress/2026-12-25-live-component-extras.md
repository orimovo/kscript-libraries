# Live components: tall text fields, script events and visitor values

`kscript/component` 0.1.0-rc.16. No compiler change.

| Change | Test |
| --- | --- |
| `<textarea data-grow>` is as tall as its text, and neither the page nor a scrolled box moves while it is measured or drawn again | `tests/live_parts_browser.js` `overlays` |
| `live:send` and `live:drawn` events for scripts of the site, for presses and not for the check of one input | `tests/live_parts_browser.js` `overlays` |
| The `examples/route-groups` lock names rc.16 | `libraries/kscript-routes/tests/plans.py` |
| A popover in a component stays open while it is drawn again | `tests/live_parts_browser.js` `overlays` |
| `.self` and `on:release`, which had no test | `tests/live_parts_browser.js` `events` |
| A component keeps values for a visitor with `kscript/session`. Documented, no new code | `tests/visits.py` |

Run: `python3 -B tests/live.py KSCRIPT --browser`, `python3 -B tests/visits.py KSCRIPT SERVICES`.

Passed with KScript 0.17.0 on macOS arm64, Chromium only. Firefox and WebKit run in CI.
