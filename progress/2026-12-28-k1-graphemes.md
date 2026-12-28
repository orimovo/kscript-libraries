# `text->graphemes()` (parity row 03-006)

28 December, branch `feat/k1-language`. kscript/collections 0.3.0.

Gives the characters as a reader sees them: combining accents, variation selectors, skin tones, joined emoji, tag sequences, flag pairs and CR LF stay together. It is a simplified rule, not the whole of UAX 29: Hangul jamo and the marks of Indic scripts outside the listed ranges still split.

Ran: `kscript test src/collections.test.kscript`, 11 passed.
