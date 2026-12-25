# kscript/latex

Import the [package](src/index.kscript) as `latex` to turn formulas into web pages, or to check a LaTeX fragment and keep its text.

## Formulas

```kscript
import "kscript/latex" as latex

echo latex.mathml('\frac{1}{2} + \alpha', block: true)
```

It prints MathML, which a browser draws without a script. Write a formula in single quotes, where KScript leaves backslashes and braces alone. [kscript/document](../kscript-document/README.md) puts formulas in web pages, PDF, Word and LaTeX files.

| Call | Gives |
| --- | --- |
| `latex.mathml(source, block)` | The formula as MathML. `block: true` is for one on its own line |
| `latex.math(source)` | The formula as a list of `latex.Node`, for a library that draws it |
| `latex.mathSource(nodes)` | LaTeX again, written from what was read |
| `latex.mathLetter("R", "bb")` | A letter in a font of formulas: `ℝ` |
| `latex.escape(text)` | Text that LaTeX prints as it is |

### What a formula can have

| Part | Commands |
| --- | --- |
| Fractions, roots | `\frac \dfrac \tfrac \cfrac \binom \dbinom \tbinom \sqrt \sqrt[3]` |
| Above, below | `x^2 x_i x' \hat \widehat \bar \vec \dot \ddot \tilde \widetilde \overline \underline` |
| Sums, integrals | `\sum \prod \coprod \int \iint \iiint \oint \bigcup \bigcap \bigoplus \bigotimes`, with `\limits` and `\nolimits` |
| Names | `\sin \cos \tan \log \ln \exp \lim \max \min \det` and the others of LaTeX, `\argmax \argmin \operatorname{name}`, `\bmod \pmod{n}` |
| Rows and columns | `\begin{matrix}`, also `pmatrix bmatrix Bmatrix vmatrix Vmatrix cases aligned align gathered split`, and `array` with a side for each column |
| Brackets that grow | `\left( … \right)` with `( ) [ ] \{ \} \| /`, `\langle \lfloor \lceil` and theirs, or `.` for none |
| Fonts | `\mathrm \mathbf \boldsymbol \bm \mathit \mathsf \mathtt \mathbb \mathcal \mathscr \mathfrak` |
| Words | `\text \textrm \textbf \textit \texttt \textsf \mbox` |
| Spaces | `\, \: \; \! \ ` with a space, `\quad \qquad \enspace ~` |
| Signs | Greek letters and the common signs, as `\alpha` or typed as `α`: `\leq \neq \in \to \infty \partial \cdot \times \pm` and about 150 more in [symbols.kscript](src/symbols.kscript) |

- Rows end with `\\`. Quotes of KScript turn that into a single `\`, so `\ ` with a space ends a row too, and so does the end of a line. In an environment that has `\\`, only that ends a row.
- `\displaystyle` and `\big` are read and left out: sizes come out right by themselves.

### What it refuses

| Error | When |
| --- | --- |
| `latex.MathError`, with `command` and `at` | A command that is not in the list, such as `\input` or `\def`. A missing brace or `\right`. More than 2,000 characters, or 12 levels inside each other. A matrix counts as two |

A formula is data. Nothing in it can define a command, read a file or add a link, and `mathml` escapes every character.

## Check a whole block

`latex.docblock` keeps the text as it is and checks its structure.

````kscript
import "kscript/latex" as latex

let formula: string = ```latex
\[
  \frac{1}{2} + \frac{1}{3} = \frac{5}{6}
\]
```
echo formula
````

The fence label matches the import alias. The compiler resolves the call to `latex.docblock(source: string): string` and checks its types. Only running the expression invokes the package. Braces, quotes and backslashes in the body stay literal. For an existing string, call `latex.check(text)` directly.

### Syntax checks

The scanner makes one pass over at most 8,192 Unicode characters, or with `latex.check(chapter, most: 262144)` over up to 262,144. It returns its input unchanged or fails with `LatexError`. A command or environment name, and the space before a name, has at most 1,000.

- Brace groups, `\(` and `\)`, `\[` and `\]`, and `\begin{name}` and `\end{name}` must close in nesting order. They share a limit of 64 open groups. Environment names take ASCII letters with an optional trailing `*`. Spaces, tabs and line breaks may precede the name's opening brace.
- A backslash introduces an ASCII word or one printable ASCII symbol, including a space. For example, `\{` and `\}` are literal braces. In `\\{`, the first backslash consumes the second, so the brace starts a group. A trailing backslash fails.
- An unescaped `%` starts a comment through the end of the line. `\%` keeps a literal percent sign. The scanner permits tabs, CR and LF and rejects other control characters below U+0020, including in comments.

Checks cover this subset only. The scanner does not expand macros, check command arguments or interpret dollar signs, verbatim passages or changes to TeX syntax. It reads no files, requires no grants and never invokes TeX or a shell. Treat the returned text as untrusted. Passing these checks does not make it safe to compile with TeX.

## Run the locked example

From the repository root, place the [example](../../examples/latex/main.kscript) and its dependency under one project directory.

```sh
project=$(mktemp -d)
cp examples/latex/* "$project/"
cp -R libraries/kscript-latex "$project/"
cd "$project"
kscript check main.kscript --locked
kscript run main.kscript --locked
```

From the repository root, run `python3 -B tests/latex.py /path/to/kscript` to exercise the VM and standalone executable. The standalone build needs Rust and a native linker.
