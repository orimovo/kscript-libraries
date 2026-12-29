# NFD, NFKD and NFKC (03-020)

A new package, `kscript/unicode`, with tables made from Unicode 15.1 by its `tools/generate.py`. `nfc` stays in `kscript/url`. A package of its own, so that URL users do not compile 340 KB of tables. No binary change.

Checked against Python's normalisation for all 19,298 code points that have a decomposition or a combining class, and a sample of others. Not measured: long texts; each call reads the tables once, tens of milliseconds.
