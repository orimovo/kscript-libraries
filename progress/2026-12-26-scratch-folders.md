# A folder for temporary files (05-038)

`kscript/io` 0.5.1: the README shows a folder of one run in `io.app("cache")`, deleted in `finally`. No new call: the reviewed source is unchanged.

Check: `python3 -B tests/app_folders.py /path/to/kscript` (gone after the end and after a failure).

Gap: it needs `--app-data`; a killed run leaves its folder.
