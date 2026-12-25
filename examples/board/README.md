# Task board

Three columns of tasks in a database. Drag a task, or use its buttons. Everything on the page is one of three [live components](../../libraries/kscript-component/README.md), without a line of JavaScript.

| File | Holds |
| --- | --- |
| `model.kscript` | The `Task` table, and how a task moves |
| `board.kscript` | `Board`, `Card` and `Figures`, and the pages around them |
| `main.kscript` | The routes |
| `migrate.kscript` | Makes the table |

| On the page | In `board.kscript` |
| --- | --- |
| Drag a task to another place or column | `drag.task={task.id}` and `on:sort.task={place(column: column)}` |
| Drop it on the last line to remove it | `on:drop.task={erase}` |
| A task that you opened saves itself | `on:submit={save} on:input.1s={save}`, and `data-show="unsent"` |
| Escape closes it, Control K starts a new one | `on:keydown.escape={close}`, `on:keydown.ctrl.k.page={start}` |
| It stays open when the board changes | `Card(id: task.id, …)` is known by its ID |
| The board counts what a card does | `on:done.Card.send={heard}` |
| What others change appears | `on:every.30s={draw}` |
| Search while typing, also as a link | `bind.live={query} bind.address` |
| The figures are read when you scroll to them | `Figures(later: "Show the figures")` |
| Export | `component.download(…)` |
| Links without a full load | `component.links()` |

Without scripts, and on a phone, the buttons do the same.

⚠️ There is no sign-in: whoever can open the page can change every task. Put the routes in a `group("/", use: auth.signedIn)` of [kscript/auth](../../libraries/kscript-auth/README.md), and add the owner to each condition, before you put it on the internet.

⚠️ When two people move tasks at the same moment, the last one decides the order.

## Run it

It needs a `kscript` newer than 0.16.0 and the optional [service provider](../../services/README.md), with `{"database": "/path/to/board.db"}` in its `kscript-services.json`. Copy the packages that [kscript.json](kscript.json) names from [libraries](../../libraries) beside the application. Then:

```sh
kscript lock migrate.kscript
kscript run migrate.kscript --service /path/to/kscript-services --locked
kscript lock main.kscript
kscript serve main.kscript --service /path/to/kscript-services --public public --locked
```

The check does this, and uses the board as a visitor does:

```sh
python3 -B tests/board.py /path/to/kscript /path/to/kscript-services
```

Add `--browser` for Chromium with the mouse, the keyboard and scripts off. It needs Node with Playwright.
