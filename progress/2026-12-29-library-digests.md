# The library files are compared before the catalogue is signed

Each library build and `catalog` now put the SHA-256 of their files in a job output. `catalog` requires the downloaded builds to be exactly those files, and `programs` does the same for the catalogue it takes from `catalog`. A new library with a build needs an output in `ci-build.yml`; without one its files count as extra.

Check: `python3 -B tests/test_publish_digests.py`. Not run here: a release.
