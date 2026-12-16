# Check a LaTeX document

In [main.kscript](main.kscript), the `latex` fence calls [the imported package](../../libraries/kscript-latex/README.md) to check the document structure at runtime. KScript then sums a typed list of squares and checks that the document contains the expected total. The original braces and backslashes survive unchanged.

Run from the repository root with the matching KScript developer CLI.

```sh
app=$(mktemp -d)
cp -R examples/latex/. libraries/kscript-latex "$app/"
(cd "$app" && kscript check --locked && kscript run --locked)
```

The run prints the article source, including `\sum_{k=1}^{3} k^2 = 14`. This example never invokes TeX. Treat the output as untrusted if you use another program to process it.

Run `python3 -B tests/latex.py "$(command -v kscript)"` for the locked VM and standalone checks, including malformed fences and denied host access. Building the executable needs Rust and a native linker.
