"""Writes the currency table of src/index.kscript from the CLDR data of Node.
Run from any folder: python3 -B libraries/kscript-money/tools/generate.py

CODES are the currencies that a `money` value of KScript can hold, with the
decimal places it gives them. Add here what the language adds."""

from pathlib import Path
import re
import subprocess
import json

CODES = """AED AUD BHD BRL BTN CAD CHF CLP CNY CZK DKK EUR GBP HKD INR JOD JPY KRW KWD MXN
NOK NZD OMR PLN SEK SGD THB TND USD VND XAF XAG XAU XCD XDR XOF XPF ZAR""".split()
NONE = "CLP JPY KRW VND XAF XAG XAU XDR XOF XPF".split()
THREE = "BHD JOD KWD OMR TND".split()

SCRIPT = """
const codes = JSON.parse(process.argv[1]);
const names = new Intl.DisplayNames(["en"], { type: "currency" });
console.log(JSON.stringify(codes.map(code => [code, names.of(code),
  new Intl.NumberFormat("en", { style: "currency", currency: code })
    .formatToParts(1).find(part => part.type === "currency").value])));
"""
rows = json.loads(subprocess.run(["node", "-e", SCRIPT, json.dumps(CODES)], check=True,
                                 capture_output=True, encoding="utf-8").stdout)
table = "".join(f'    "{code}": ["{name}", "{symbol}", {0 if code in NONE else 3 if code in THREE else 2}],\n'
                for code, name, symbol in rows)
source = Path(__file__).resolve().parents[1] / "src" / "index.kscript"
text = source.read_text(encoding="utf-8")
text, count = re.subn(r"(fn table\(\): map => \{).*?(\n\})", lambda m: m[1] + "\n" + table.rstrip(",\n") + m[2], text, flags=re.DOTALL)
assert count == 1, "the table was not found"
source.write_text(text, encoding="utf-8", newline="\n")
