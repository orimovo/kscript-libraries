# The session is checked where its grant is written

`idp.authorize` and `idp.decide` now ask for the session again inside the transaction that keeps the code, the request or the grant. Test: `idp::tests::a_sign_out_during_a_request_leaves_nothing_behind`, on SQLite, the only store of the provider.

Not checked: two processes at once, Windows and macOS.
