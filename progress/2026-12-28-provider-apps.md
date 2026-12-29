# The provider shows, disconnects and tells the apps (08-066, 08-067)

`services/src/idp/apps.rs`, beside the provider core.

- A signed-in person sees and disconnects only their own apps. The account comes from the session and the form needs its token. An unknown app and somebody else's answer the same. Disconnecting ends the grant, codes and tokens of that app, and they are refused at the next call.
- A deletion only keeps a notice for each app, in the same transaction. A later call sends one, signed, with up to 18 tries over more than seven days.
- The person can have one app asked for their data or subscriptions. Only an app that they let in is asked.
- Only addresses of the settings are called: HTTPS, public addresses, no redirect, no proxy, 1.5 s, 64 KiB.

Check: `cargo test idp::` in services. Not checked: a call over real TLS to another host, so the redirect rule rests on the client setting; PostgreSQL; macOS and Windows.

The library has `connectedApps`, `disconnectApp`, `askApp` and `sendNotice`. tests/oidc_provider.py covers listing and disconnecting over HTTP; `askApp` and `sendNotice` are only compiled there, since no HTTPS app runs in it.
- A person's own deletion is refused while a granted app reports an active subscription, or does not answer.
