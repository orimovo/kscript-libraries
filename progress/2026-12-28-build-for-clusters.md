# Fly and Kubernetes build and push their image (15-051, part)

`kscript/fly` 0.5.0 and `kscript/kubernetes` 0.5.0 take `build:` in a `kscript/run` environment, with the settings of `kscript/server` 0.7.0, and deploy the digest of what the same plan pushed. See their READMEs.

Release note: `kscript/fly` and `kscript/kubernetes` now need `kscript/server`, also without `build:`. A project that names its libraries by path gets `KS_IMPORT` until it adds it.

Checked: `tests/destinations.py`, which runs each plan against stand-in programs, and the plan tests of the three providers. Nothing was built, pushed or deployed for real.

Still open: `kscript/systemd` runs a program that was copied to the server before.
