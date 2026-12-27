# Nine package tests also run in KScript

27 December 2026. No library changes. The Python tests stay and CI still runs
them. The KScript ones are not in CI until the service list change (#317) merges.

In `tests/kscript/`: mask, router, i18n, latex, collection_helpers, debug, the
calendar and codecs example checks, and the earlier graph trial.

Checked with KScript 0.18.0 on Linux: each KScript test passes and reports the
same case counts as its Python test. 272 faults were planted in copies of the
libraries (guards and throws removed, comparisons swapped, private functions
exported, a grant added to the manifest, a README example changed). Python and
KScript gave the same verdict on all of them: both failed 171 and both passed
101. A fault that both pass is one that neither test sees. At most 30 source
faults were sampled for each test.

Not checked: macOS and Windows. `run.sh` is bash.
