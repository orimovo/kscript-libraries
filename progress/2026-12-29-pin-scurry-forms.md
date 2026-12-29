# The Scurry pin check reads every line that names Scurry

Each such line in `.github` must be a plain `uses:` with the full commit, or a checkout with `repository:` and `ref:`. A reference written any other way now fails.

Check: `python3 -B tests/cut_release.py`.
