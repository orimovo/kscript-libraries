# Services on Fly (15-045, part)

`kscript/fly` 0.4.0 deploys what `provide(..)` names, each as a Fly app of its own with a volume and no public address. See [the README](../providers/kscript-fly/README.md#services-beside-the-application). `kscript/run` accepts `flyctl deploy` steps without a public address.

Checked: `tests/destinations.py` and `providers/kscript-fly/tests/plans.py`. The images were started with Docker with their own user and a volume owned by root. Nothing was deployed to Fly, so the private network, the secret files and the volumes there are not verified.

Still open: rustFs on Fly, and changing a password.
