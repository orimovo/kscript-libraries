# Reuse test hosts across a runtime catalogue pin change

Libraries #487 discovered kscript-lang fd66e13b in Preflight (job
162505542421) and 5962d6df on main (162510866813). The only compiler
difference was the root catalogue.json. The compiler's catalogue tool
uses that pin at runtime. Its Cargo build, generated sources and embedded
guides do not read it. Libraries still checks out the verified compiler
and tests against the current catalogue.

Only the package, cost and desktop test host keys can ignore changes
to the regular pin file. Review the Cargo recipes, included build modules,
generated sources and file embeds before refreshing PIN_RECIPE in
tools/pr_host.py. A changed recipe or failed scan keeps the pin in the
key. Links and submodules still require the exact compiler commit.
Signing, publication and the main-only host seed policy are unchanged.

The pin-change regression failed before the fix. Running compiler_inputs()
with toolchain at each of the two revisions gave matching inputs. An older
compiler at f4a61eed kept the pin in the key. Run python3 -B on
tests/test_pr_host.py, tests/test_pr_native.py, tests/compilers.py and
tests/cut_release.py with PyYAML installed. All passed locally.
Hosted timing and actual reuse still require matching runs.
