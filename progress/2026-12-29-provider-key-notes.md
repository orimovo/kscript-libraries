# The sign-in provider says when it cannot check a key

On Windows the service now writes a line at start when it cannot find out who can read a key file, as it does when others can. The README says to run `new-key` as the account that the service runs as. `kscript/oidc-provider` 0.1.0-rc.3.

Check: `cargo test --locked --manifest-path services/Cargo.toml acl`. Not run here: Windows.
