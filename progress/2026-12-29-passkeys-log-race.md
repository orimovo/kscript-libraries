# A passkey test that failed when SQLite removed its log

`tests/passkeys.py` listed the database files and then read them. SQLite can remove `-wal` and `-shm` in between, which failed a service test with `FileNotFoundError`.

The log is now read before the database, so what a checkpoint moves is still looked at. Only those two files may be gone.

Check: `python3 -m py_compile tests/passkeys.py`. The test itself needs the service tests of CI.
