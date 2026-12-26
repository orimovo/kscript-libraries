# Ask and print in a terminal

`kscript/terminal` asks the person who runs a script, and prints text with colours. Data can never move the cursor or change a colour, because every control character in it is removed.

```kscript
import "kscript/terminal" as terminal

let name = terminal.ask("What is your name?")
let size = terminal.choose("Which size?", ["small", "large"], default: "small")
if terminal.confirm("Order one {size} tea for {name}?") {
    terminal.print(terminal.style("Ordered", colour: "green"))
}
```

```sh
kscript tea.kscript
```

A script you run yourself needs no flag for this.

## Ask

| Call | Gives back |
| --- | --- |
| `ask(question, default, min = 0)` | A line of text without the spaces around it. `min` is the fewest characters |
| `askInt(question, default, min, max, again)` | A whole number |
| `askNumber(question, default, min, max, again)` | A number such as `2.5` |
| `askEmail(question, default, again)` | An `email` |
| `askAs(question, read, default, again)` | Any type, see below |
| `password(question)` | A `hidden string`. It is not shown while it is typed |
| `confirm(question, default, again)` | True for `y` or `yes`, false for `n` or `no` |
| `choose(question, options, default)` | One option of a numbered menu |
| `chooseMany(question, options, default, min = 0)` | A list of options, for an answer such as `1, 3` |

- An answer that does not fit is asked for again.
- An empty answer means `default`, when you give one.
- The answers can come from a pipe or a file, one on each line: `kscript tea.kscript < answers.txt`. The questions then go to standard error.
- When there is no more input, a question gives its `default` or throws `NoAnswer`. So do 100 answers in a row that do not fit.

- `again:` is your own line for an answer that does not fit: `askInt("How many guests?", min: 1, again: "One guest or more, please.")`.

### A type of your own

`askAs` asks until the answer has the type that you write at the `fn`.

```kscript
import "kscript/terminal" as terminal

type Age with [int] { min: 18, max: 120 }

let age = terminal.askAs("How old are you?", fn(typed): Age => typed->toInt(),
    again: "You must be 18 or older.")
echo "Born in {2026 - age} or so"
```

```text
How old are you? ten
You must be 18 or older.
How old are you? 12
You must be 18 or older.
How old are you? 21
```

| Case | Result |
| --- | --- |
| The answer does not have the type, or the function throws `Validation` | Asked again |
| The line before the next question | The message of the type's rule, when it has one. Else `again:`. Else the message of your `Validation`. Never what was typed |
| Any other failure in the function | Goes on to your script. `typed->toInt()` of a number that is too large, from about 19 digits, is one: the script ends with `KS_OVERFLOW`. `askInt` asks again |
| The function returns `Guest(name: typed, …)` | ⚠️ A wrong field ends the script. Write the record as `{name: typed, …}`. One with a hidden or private field, a function or the bare word of an enum ends it too |
| The function is a named one: `askAs("Age?", readAge)` | ⚠️ A result that breaks its type ends the script. Write `fn(typed): Age => readAge(typed)` and let `readAge` return an `int` |

### A file or a folder

`askAs` asks until the name is there. Run it with `--read .`; names are taken from that folder, and nothing outside it can be picked.

```text
import "kscript/io" as io
import "kscript/terminal" as terminal

fn named(typed: string, folder: bool): string {
    if io.info(typed)?.folder != folder => throw Validation "Nothing has that name"
    return typed
}

let file = terminal.askAs("Which file?", fn(typed): string => named(typed, false))
let reports = terminal.askAs("Which folder?", fn(typed): string => named(typed, true))
```

### Where a question is refused

| Where | Result |
| --- | --- |
| A web server or a test | `KS_ASK`. Nobody is there to answer |
| The handler of a [job](../kscript-job/README.md) | `KS_GRANT` when you build |
| A `parallel` block | `KS_PARALLEL` when you build |
| A package that you import | `KS_GRANT` when you build, unless your `kscript.json` lists `"host": ["ask"]` for it. A package cannot ask for a password in your name |

`interactive()` is true when a person can see a question and answer it.

### Wait for a key

```kscript
import "kscript/terminal" as terminal

echo "Delete the old files? y or n"
if terminal.key() == "y" {
    echo "Deleting"
}
```

| `key()` gives | When |
| --- | --- |
| The character, such as `y` or `é` | A character was pressed |
| `enter`, `space`, `tab`, `escape`, `backspace`, `delete`, `up`, `down`, `left`, `right`, `home`, `end`, `pageup`, `pagedown` | That key was pressed |
| `null` | Nobody types: standard input is piped, or Ctrl-D was pressed |

The same places refuse it as refuse a question. Ctrl-C ends the script as ever.

## Print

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
| `printError(text)` | Prints it on standard error, apart from the result of the script |
| `width()` | How many characters fit on a line. 80 when that is not known |
| `live()` | True when a line that `echo` printed can be drawn again: a terminal, not a file or a pipe, and not `TERM=dumb` |
| `text.shown`, `text.plain` | The text with and without its colours. Write `plain` to a file or a log |

Colours: `black`, `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`, `grey`.

`print` and `printError` leave colours out for a pipe or a file, when `NO_COLOR` is set and with `TERM=dumb`.

⚠️ With 0.1.0-rc.1, `print` always wrote colours. Print `text.shown` with `echo` to have them in a file.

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

Printing needs no permission, for a package as well.

`askAs` and `again:` need 0.1.0-rc.4.

Needs a compiler newer than 0.16.0. An older one rejects this package.
The minimal CLI (`--production`) has no host operations and rejects it too, as it does `kscript/io`.

Check: `python3 -B tests/terminal.py /path/to/kscript`.
