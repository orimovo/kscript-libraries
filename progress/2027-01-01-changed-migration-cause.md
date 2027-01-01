# The message for a changed migration names a second cause

2027-01-01. kscript-lang takes the closing fence's indentation off a block and drops `\r`. The
checksum of a migration is of its statement text, so a migration that already ran can count as
changed although nobody touched it. The message of `kscript/database` now says so and says how to
give the statement its old text. The refusal stays: the old checksum is not accepted.
`kscript-database` is 0.1.0-rc.10.
