# Working on KScript libraries

Keep packages independent. Each directory in `libraries/kscript-*` has its own `kscript.json`, entry point and explicit exports. Keep language rules, the data bridge and host permission checks in [kscript-lang](https://github.com/orimovo/kscript-lang). Put protocol behaviour and rendering here.

Check library changes with the KScript VM, application locks and standalone examples. Add negative cases for malformed input and undeclared effects. A package must never run install hooks, fetch code, assume ambient host permissions or interpolate untrusted data as code. Update documentation and review distribution pins when changing shipped packages. Keep KScript components usable without client scripts.
