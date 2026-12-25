# Test pages, forms, sign-in and queued jobs

| Change | Detail |
| --- | --- |
| [kscript/test-app 0.1.5](../libraries/kscript-test-app/README.md) | `reply->press(button, fields)` fills and sends a form as a browser does, also of a live component. `reply->element(selector)` and `->elements` read text, classes and attributes. The reader of pages moved to `src/page.kscript` |
| Sign in as somebody | By pressing the buttons of the app's own sign-in page. No new right and nothing in kscript/auth |
| [kscript/job](../libraries/kscript-job/README.md#see-what-the-code-queued) | The docs show `collect` after a real `->dispatch` with `kscript test --service FILE --temp-data` |

Run: `python3 -B tests/test_app.py KSCRIPT [SERVICE]`. With the service it signs in and reads a queued job.

Not tried: Linux and Windows, and buttons that only the browser script acts on (no script runs).
