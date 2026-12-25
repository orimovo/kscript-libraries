# The merge queue may test four pull requests together

| Change | Where |
| --- | --- |
| `batch_size: 4`, in a queue rule that takes the place of the shared one | `.mergify.yml` |
| The other keys of the shared rule are repeated, with the same conditions | `.mergify.yml` |

## Behaviour

| Point | Effect |
| --- | --- |
| A batch of two or more is tested on a draft pull request | `merge_conditions` asks `ci-ok` of that draft |
| The batch lands as one squash commit for each pull request | Only the last of them is the tree that was tested |
| A lone pull request behind `main` is tested on a draft, not updated on its own branch | One that already holds `main` still merges on its own run |
| Two pull requests of one batch give one package the same new version | The batch can pass, then a run on `main` refuses the version that another run has tagged. Bump it |
| A change to the shared rule in mergify-config | It does not reach this repository |

## Checks

- The file loads as YAML, and only `batch_size` differs from the shared rule.
- Mergify calls the new configuration valid on pull request 226. That says nothing about the plan.

Not verified:

- That the Mergify plan of the organisation has batches. Its pricing page leaves them out of the Open Source plan.
- That the queue waits for `ci-ok` on a batch draft. Mergify documents it. No batch has run here.
- That a same-named rule replaces the whole shared rule. The repeated keys make this not matter.
