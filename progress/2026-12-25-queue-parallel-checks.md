# The merge queue tests four pull requests at once

| Change | Where |
| --- | --- |
| `max_parallel_checks: 4`, with the shared `batch_size: 1` | `.mergify.yml` |
| `skip_intermediate_results: false`, so each pull request's own check must pass | `.mergify.yml` |

## Behaviour

| Point | Effect |
| --- | --- |
| A queued pull request is tested on a draft with those ahead of it | `ci-ok` is asked of that draft |
| A pull request fails | It leaves the queue, and those behind it are tested again |
| Up to four full runs at once | More runner minutes after a failure |
| Mergify removes `skip_intermediate_results` on 2027-03-31 | Set `max_parallel_checks` back to 1 before then, or in the pull request that removes the line |
| Merges come closer together | An earlier run on `main` fails at `Check release eligibility`, and the catalogue waits for the last run |
| Two pull requests give one package the same new version | Both can pass, then a run on `main` refuses the version. This is so without this change too |

## Checks

- The file loads as YAML.

Not verified:

- That the queue waits for `ci-ok` on a draft. Mergify documents it. No draft has run here.
- That the local `merge_queue` values replace the shared ones. Mergify documents it.
- That the runners take four full runs at once.
