# A 201 says where the new thing is

`http.respond(.., 201, location: path)` and `routes.json(person, 201, location: path)` send a `Location`, checked as that of a redirect. Every other status that is no redirect refuses it, and `withHeader("Location", ..)` stays refused (gap row C-62 of kscript-lang). `kscript/http` 0.3.0-rc.19, which kscript-lang has to trust by its digest first, and `kscript/routes` 0.6.0-rc.31.

Checked: `tests/http_answers.py` on Linux with a build that trusts it, VM and built.
