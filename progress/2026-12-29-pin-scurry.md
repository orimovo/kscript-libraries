# Scurry runs from one reviewed commit

Every workflow names Scurry by the full commit of v0.3.0-beta.11 instead of the `latest` tag. The cleanup job runs the cleanup action itself, because the reusable workflow loads it by tag.

Check: `python3 -B tests/cut_release.py`. It requires one full commit everywhere and no reusable Scurry workflow. Not run: the cleanup job, which starts only from main.
