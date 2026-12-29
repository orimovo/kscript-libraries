# CI: companions, server logs and the web app on pull requests

- A pull request that changes `services/` also runs the service and registry tests on macOS and Windows.
- A failed companions job prints the last 200 lines of the PostgreSQL and Redis server logs.
- Pull requests run `tests/web.py`. `tests/catalog.py` already compared the starter lock with the sources; this also finds a lock that no longer fits a manifest.

Check: the workflows run on the pull request itself. No new permission or secret.
