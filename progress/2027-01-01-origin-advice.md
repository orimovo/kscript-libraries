# The advice after adding `http.origin` names both commands (kscript/auth 0.1.0-rc.30)

For a line without a path, `kscript lock` refuses a changed manifest ("Project
manifest changed ... run lib get again") until `kscript lib get` has run. The
sign-in message, the auth README and the issues starter said only `kscript
lock`, which went in a circle. They name `kscript lib get`, then `kscript lock`.
Seen with KScript 0.24.0-rc.1 on a full-stack starter.
