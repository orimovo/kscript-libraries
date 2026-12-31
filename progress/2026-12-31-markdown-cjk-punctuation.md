# kscript/markdown 0.1.0-rc.15: CJK punctuation beside a mark

In rc.14 `**価。**Acme` stayed as typed, and in `**问。**Acme, **b**。` the first
bold did not close, so the rest nested into it. A CJK letter on the far side of a
mark lifted the limit of punctuation, but any other letter did not.

Chinese, Japanese and Korean punctuation now never stops a mark from opening or
closing, whatever is on the other side: the marks `。、・「」『』《》【】（）：；，．！？`
of the list of punctuation, as the other such marks already did. This holds for
`*`, `**`, `***`, `~~` and `==`. ASCII and Western punctuation, also `“”‘’`,
keep the rule of CommonMark, and `_` inside a word stays text.

Checked: `tests/markdown.test.kscript` (the two reported texts and mirrored
cases, failing before) and `tests/markdown-extras.test.kscript` (`==`).
