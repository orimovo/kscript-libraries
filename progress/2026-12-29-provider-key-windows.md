# The provider key on Windows is for its owner alone

`new-key` on Windows now leaves the new file to the user that ran it, before the key is written. The service says at start when anyone else than that user, SYSTEM or Administrators can read `keyFile` or `previousKeyFile`, and still starts. It asks `icacls` and `whoami` of the system.

Check: `cargo test acl::` in services. The parser cases run everywhere; the case with real files runs on Windows only and was type-checked there, not run.
