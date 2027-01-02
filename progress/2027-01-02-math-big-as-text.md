# math.Big is text in JSON

`math.Big` names the field that JSON writes and the function that reads it (`json digits read fromText`). Version 0.3.0.

⚠️ `toJson` writes `"123"` and no longer `{"digits":"123"}`. The older form is still read.

Held: needs the kscript-lang release that ships orimovo/kscript-lang#1063.

Check: `kscript test libraries/kscript-math` with that compiler.
