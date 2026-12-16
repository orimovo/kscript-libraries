# kscript/latex

Import the [package](src/index.kscript) as `latex` to check the structure of small LaTeX fragments and keep the original text.

````kscript
import "kscript/latex" as latex

let formula: string = ```latex
\[
  \frac{1}{2} + \frac{1}{3} = \frac{5}{6}
\]
```
echo formula
````

The fence label matches the import alias. The compiler resolves the call to `latex.docblock(source: string): string` and checks its types. Only running the expression invokes the package. Braces, quotes and backslashes in the body stay literal. For an existing string, call `latex.docblock(text)` directly.

## Syntax checks

The scanner makes one pass over at most 8,192 Unicode characters. It returns its input unchanged or fails with `LatexError`.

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
