# ai.fake answers from a function

28 December. Parity row 11-039 of kscript-lang.

`ai.answers` is a function of `kscript/ai` that returns null. A test replaces it with `test.replace`, and each question is then worked out by that function: the library adds the answer to the script of the provider just before it asks. `kscript-services` 0.1.0-rc.55 has the operation that adds one answer, under the same check as the script: it is refused where a real model is set up.

It needs three things that are not all released: a compiler that lets `test.replace` take `ai.answers` (kscript-lang, after 0.18.0), `replace` and `calls` in `kscript/test` (pull request 351) and the provider above. `tests/ai.py` uses a stand-in with those two functions until then.

Checked: `python3 -B tests/ai.py` with the compiler of the matching kscript-lang branch and the provider built from this change. Not run: the newest released KScript, macOS, Windows.
