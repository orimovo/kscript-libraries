# The sign-in provider has a page that warns before an app is disconnected

`kscript/oidc-provider` 0.1.0-rc.4 adds `disconnectPage(app, csrf, action)`. It says that a running subscription is not checked and that the app is not told of a later deletion, then posts to `disconnectApp`. Disconnecting itself is unchanged.

Check: `python3 -B tests/oidc_provider.py KSCRIPT SERVICE`.
