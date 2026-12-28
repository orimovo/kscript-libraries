# The first mistakes of a setup have a name (10-057, part)

Without `kscript-services.json`, or with one that others can open, the provider answers each request with `settings_missing` or `settings_open` in place of ending. From `kscript-services` 0.1.0-rc.53.

Release note: from `kscript-services` 0.1.0-rc.53, `kscript/sql` returns `ok: false` with `settings_missing` or `settings_open` here, where it threw before. A script that does not look at `ok` now goes on.

Once the file is made and closed to others, the provider ends at the next request, and the host starts one that reads it. That one request fails.

Still open: the help texts of the compiler and `kscript/sql` (they add to built programs, so they wait for the size budget), and installing the provider beside `kscript` (kscript-lang #579).
