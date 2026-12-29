# The publisher compares each file before it signs

Each job that builds a published program, and the job that assembles the catalogue, now puts the SHA-256 of its files in a job output. Before `publish` moves or signs anything, it requires the downloaded folders to hold exactly those files with those digests.

Check: `python3 -B tests/test_publish_digests.py` runs the step itself over a changed file, a missing one and an extra one. Not run here: a release.
