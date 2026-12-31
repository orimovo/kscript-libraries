
# The account tests and a compiler that refuses a site without its address

The coming compiler ends a production `kscript build` of a site with accounts
and no `http.origin` with `KS_ORIGIN`. `tests/signed_in.py` takes that as the
refusal it looks for, and any other failure still fails; where the build works,
the program must refuse at run time as before. `tests/accounts.py` and
`tests/sessions.py` serve no page in the part that stopped, and give their
program an address. Checked with KScript main and with the compiler of
kscript-lang #968 (Linux): `signed_in`, `accounts`, `sessions`, `application`.
