# The systemd unit reads only what the application reads

`kscript/systemd` 0.5.1. Rule: a root password goes only to its database ([run](../libraries/kscript-run/README.md)).

The application's unit no longer names `DATABASE_ROOT_PASSWORD` in `--read-env`, and takes it out of its environment with `UnsetEnvironment=`. A server that is set up already needs [these steps](../providers/kscript-systemd/README.md#a-server-set-up-before-051).

| Command | Result |
| --- | --- |
| `python3 -B providers/kscript-systemd/tests/check.py KSCRIPT` | Passes. The new check of the printed MySQL and MariaDB units fails with the old receiver |
| `python3 -B tests/destinations.py KSCRIPT` | Passes, with the services that `provide(..)` plans |

Not run on a server with systemd or a real database: the unit text is checked, and the steps for a set-up server are untested.
