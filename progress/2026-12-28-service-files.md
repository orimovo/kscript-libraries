# Project files and another start program for a local service

Parity row 15-198. `service(..)` of `kscript/run` takes `files:` and
`entrypoint:`. The CLI reads and copies the files, so this needs
orimovo/kscript-lang#611 and works only with `kscript run` on this machine.

Fly and the server provider would have left the two fields out of a deployment
without a word, so they now refuse them. The Docker, Kubernetes and systemd
providers already refuse an unknown field.
