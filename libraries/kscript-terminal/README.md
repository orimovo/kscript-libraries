# Terminal text

`kscript/terminal` prints text with colours. Data can never move the cursor or change a colour, because every control character in it is removed.

```kscript
import "kscript/terminal" as terminal

let title = terminal.style("Pancakes", colour: "green", bold)
let steps = ["Whisk", "Fry"]->map(fn(step) => terminal.text("- {step}"))

terminal.print(terminal.lines([title, terminal.lines(steps)]))
```

| Write | Meaning |
| --- | --- |
| `text(value)` | Plain text |
| `style(value, …)` | `colour`, `background`, `bold`, `dim`, `italic`, `underline` |
| `row(parts, gap)` | Next to each other, with a space between |
| `lines(parts)` | Below each other |
| `print(text)` | Prints it |
| `text.shown`, `text.plain` | The text with and without its colours. Write `plain` to a file or a log |

Colours: `black`, `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`, `grey`.

⚠️ `print` cannot tell yet whether a person is watching, so it also writes colours into a pipe or a file.

## Draw a component

A [component](../kscript-component/README.md) can say how it looks in a terminal, beside its `html`. This needs a `kscript` with `look`, newer than 0.16.0.

```text
component RecipeCard {
    title: string
    likes: int

    look terminal => terminal.row([
        terminal.style(title, bold),
        terminal.text("{likes} likes"),
    ])
}

let card: RecipeCard = {title: "Pancakes", likes: 3}
terminal.print(RecipeCard.terminal(card))
```

It needs no permission. Check: `python3 -B tests/terminal.py /path/to/kscript`.
