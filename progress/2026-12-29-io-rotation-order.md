# A rotation never reuses an older name (01-078)

In 0.5.4 and 0.5.5 two rotations of files with one time of change could give a new old file a name that was freed, and then delete it before an older one. In 0.5.6 the new name sorts after every old one. tests/io_files.py has a case that does not depend on speed.

It needs the kscript-lang digest of 0.5.6. Run on Linux only.
