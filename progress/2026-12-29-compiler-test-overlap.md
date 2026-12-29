# Start the MCP resource scan early

In [Libraries #488](https://github.com/orimovo/kscript-libraries/actions/runs/52530363127)
and [#489](https://github.com/orimovo/kscript-libraries/actions/runs/52533733113)
the macOS compiler checks spent 36 and 31 seconds on the last test after
all the others had finished. Both times it was
`mcp::server::every_listed_resource_can_be_read`.

The compiler job now starts that scan beside the rest on the same runner.
Both Cargo commands share the toolchain, feature set, target directory and
candidate catalogue. Libtest matches the same substring in one invocation
and skips it in the other. Since it contains `mcp::`, every match belongs to
the original suite. The scan keeps a single session and its own temporary
project. Both commands must pass. Its output is replayed after the others
to keep the test names intact.

Run `python3 -B tests/compilers.py` and `python3 -B tests/cut_release.py`
with PyYAML. All 74 checks passed, including either worker failing, and
actionlint passed on the workflow.

On Apple Silicon, build the catalogue as in branch.yml, set KSCRIPT_CATALOG
to its absolute path, CARGO_PROFILE_DEV_DEBUG to 0 and KSCRIPT_TEST_NO_OPT
to 1. From the compiler checkout, compare the command below with the same
command prefixed by `python3 -B ../tools/compiler_tests.py` when the compiler
is checked out under toolchain.

```sh
cargo test --locked --features host,mcp,lsp,debug --test it -- debug:: mcp:: lsp:: process:: connect:: io::
```

One warm pair with compiler a1402f4c and Libraries bf94059 took 26.893 and
23.181 seconds end to end. Both logs contained the same 199 passing names
exactly once. The hosted platforms and cold timing remain to be measured.
