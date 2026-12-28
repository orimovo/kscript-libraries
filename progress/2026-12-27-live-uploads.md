Windows job 161374808213 failed the final directory assertion after a rejected live upload.
The original assertion omitted filenames, so a delayed temporary file remains a hypothesis.
Keep the exact set of saved files. Allow at most two seconds for the host's numeric staging
files to disappear. Report all names on failure. Unexpected uploads and missing files fail
immediately. The three cleanup tests and both local live runtimes passed on macOS ARM.
Run python3 -B tests/test_upload_cleanup.py and python3 -B tests/live.py /path/to/kscript.
