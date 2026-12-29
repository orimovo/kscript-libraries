# The crowded upload test no longer races the host's time limit

`tests/file_uploads.py` held forms that sent no body and then asked for up to 30 seconds whether one more was refused. The host cuts such a form off after five seconds and frees its place, so a busy runner that lost those seconds got `200` to the end (publish run 52466423193, macOS). The test now asks for four seconds and then holds new forms. The host is unchanged.

Check: a six second pause before the first request made the old test fail with `200` and passes now. The whole file passed on Linux with every core busy. Not run here: macOS, Windows.
