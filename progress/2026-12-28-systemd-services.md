# Services under systemd (15-045, part)

`kscript/systemd` 0.4.0 runs what `provide(..)` names beside the application, each as a container unit. See [the README](../providers/kscript-systemd/README.md#services-beside-the-application).

Checked: `providers/kscript-systemd/tests/check.py`, and `tests/destinations.py`, where the plan and the receiver take every service that `provide` knows. A container limit such as `64m` is accepted, as `provide(environment.mailpit)` writes it. By hand with Docker, all eight services started with the receiver's arguments on the application's own network, became ready, and could not be reached from a container on the default network. Not run under a real systemd, and the application was not connected to them there.

Still open: changing a password other than the database password. See [the change of the database password](2026-12-28-systemd-password.md).
