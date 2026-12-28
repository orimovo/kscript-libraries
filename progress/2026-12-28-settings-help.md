# Say what to do when the provider has no settings file

Parity row 10-057, the help texts. `kscript-services` answers
`settings_missing` or `settings_open`. The ORM, the queue and the schedule now
say what that means and what to do, where they gave the code or said that the
database did not answer.

`tests/storage.py` runs a read without a settings file. The messages of the
queue and the schedule have no test of their own. `kscript/sql` returns the code
in `ok: false`, as before.
