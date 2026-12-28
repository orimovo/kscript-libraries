# Services under systemd (15-045, part)

`kscript/systemd` 0.4.0 runs what `provide(..)` names beside the application, each as a container unit. See [the README](../providers/kscript-systemd/README.md#services-beside-the-application).

Checked: `providers/kscript-systemd/tests/check.py`, and by hand with Docker: PostgreSQL and Redis from their `provide` settings started with the receiver's arguments, were ready, asked for the password and listened on this machine only. Not run under a real systemd.

Still open: Fly takes no service, and no password changes by itself.
