# Markdown: more addresses and your own HTML

| Change | Detail |
| --- | --- |
| ⚠️ Links | Brackets in pairs and `%` codes are now part of a site path or `https` address |
| `anyLinks: true` | Also `http://`, `tel:` and files beside the page |
| `render(keepHtml: true)` | Leaves the HTML of your own text in |
| Refused as before | `//host`, `javascript:`, `data:`, `file:`, user names, control characters, `\`, also written with `%` or entities |

Checked on KScript 0.17.0: `tests/portable.py`, `tests/library_examples.py`, `tests/documents.py`. New cases: [markdown-links](../tests/markdown-links.test.kscript).
