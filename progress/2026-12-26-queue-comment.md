# The merge queue tests one pull request at a time again

Mergify's pull request #235 removed `skip_intermediate_results`. With four checks that let a pull request merge on the pass of one behind it, so `max_parallel_checks` is 1.

| Queue | Tests at once | A pull request merges when |
| --- | --- | --- |
| Before #235 | Up to four | Its own `ci-ok` passed |
| After #235 | Up to four | Its own passed, or that of one behind it |
| Now | One | Its own `ci-ok` passed |

Not verified: the effect of the removal is from the text of #235. No queue run has used the new number.
