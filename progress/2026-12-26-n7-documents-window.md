# N7: citations (A25) and the window (A26)

| Rows | Change | Test |
| --- | --- | --- |
| 12-042 | `document.bibtex`, `cite`, `references`; `markdown(sources:)` reads `[@key]` and `[@a; @b]` | `tests/documents-citations.test.kscript` |
| 13-048 | Two choices of a list may share a label: the window program sends the place too | `tests/window.py`, `desktop/tests/view.rs` |
| 13-070 | Emoji are drawn, in colour | `desktop/tests/view.rs` |

| Limit | Value |
| --- | --- |
| BibTeX text | 200,000 characters |
| Sources of a document | 1,000 |
| Keys of one citation | 20 |
| Characters of authors in one entry | 8,000 |

`settled` writes each citation as words and fills the list, so PDF, Word and the other formats need no change. Not read: page numbers in a citation, and other citation styles. `md.html` leaves `[@key]` as typed.

Checked on macOS: `tests/documents.py`, `tests/window.py`, the README examples of `document`, `desktop/tests/view.rs`. Not tried on Linux or Windows.
