# Which KScript a catalogue works with

The publishing run has a new job, `works-with`, which gives `>=X` or `>X` for the newest KScript release X ([tools/works_with.py](../tools/works_with.py)). The value is printed in the run summary and is an output of the job. The signed package list will carry it.

| Point | Choice |
| --- | --- |
| What is checked | `--verify-libraries` and `check` of an import of each library, with the rights of the signed list |
| Which binary | Built from the release tag. ⚠️ The published 0.22.1 refuses an unsigned catalogue with `KS_CATALOG_SIGNATURE` |
| A check that cannot run | `>X` and a warning. It never fails the run |

```sh
python3 -B tests/works_with.py
python3 -B tools/works_with.py CATALOGUE_FOLDER --release 0.22.1 --kscript BUILT_FROM_THE_TAG
```

Run here: the second command on a catalogue of this tree with 0.22.1 built from its tag answers `>=0.22.1` in 9 seconds.

The tag and the publication wait for the job, as for every job of the run; it can add the few minutes of one build. Not run yet: the job itself. `examples/` is not compiled.

## After the security review

| Finding | Change |
| --- | --- |
| The clone could take a branch with the tag's name | The tag is fetched as `refs/tags/vX` |
| A key with `..` was written outside the temporary folder | Keys and package names of another form stop the check |
| A name with a line break started a new workflow command | Only names and codes of the right form are printed |
| A broken check was quiet | `works-with-alarm.yml` keeps one issue open while the value is `>X`, also for a release started by hand |
| "It never fails the run" was too strong | The README says what stops the release |

`python3 -B tests/works_with.py` covers the alarm with a stand-in for `gh`. Not run: the alarm on GitHub. It starts only after it is on main. `kscript update` must not use the value before that.
- The issue gets one comment for each run, and the alarm warns in its log when it finds no run to read.
