# The signer is pinned in a file

`registry/signer.json` names the signer that releases use, and a release with a changed signer opens a pull request that moves it ([rules](../registry/README.md#the-signer-that-releases-use)).

| Before | Now |
| --- | --- |
| Two repository variables, typed by hand | A reviewed file. The variables stay, and must say the same |
| A digest written into `tools/publisher_key.sh` | Read from the file |

```sh
python3 -B tests/test_signer_pin.py
python3 -B tests/cut_release.py
python3 -B tests/registry.py registry/target/release/kscript-registry
```

Run here: these and the other tests of `quick.yml` that need no network. The signer of `catalog/1364.1`, built from its tag in the image of `tools/debian12.sh` at the runner's paths, is byte for byte the released program (`2bcf1012…`).

## Not run

Nothing on GitHub: the pull request from a workflow token, whether this repository lets Actions open one, and the rebuild on a runner.
