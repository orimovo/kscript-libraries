# Change the database password (15-045, part)

`kscript/systemd` 0.5.0 takes `action: "rotate"`, which changes the password of the one database beside the application. The old password stays until the application is healthy with the new one. See [the README](../providers/kscript-systemd/README.md#change-the-database-password).

Checked: `providers/kscript-systemd/tests/check.py`, with a failed health check, a refused change and both places where it can stop half way. With Docker, PostgreSQL, MySQL and MariaDB took the new password over the network, refused the old one and did not log it. Not run under a real systemd.
