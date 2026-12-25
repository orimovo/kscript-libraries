"""Writes the tables of src/index.kscript on macOS, from the ICU of the system
and the CLDR data of Node:
python3 -B libraries/kscript-country/tools/generate.py

The countries are those of /usr/share/zoneinfo/iso3166.tab, and Kosovo (XK),
which has no code of ISO 3166 yet. ICU gives the three letters and the
currency, Node the names. The telephone codes are those of ITU-T E.164."""

import ctypes
import json
from pathlib import Path
import re
import subprocess

# Telephone code: the countries that use it, the main one first.
CALLING = """
1:US AG AI AS BB BM BS CA DM DO GD GU JM KN KY LC MP MS PR SX TC TT VC VG VI UM
7:RU KZ
20:EG 27:ZA 30:GR 31:NL 32:BE 33:FR 34:ES 36:HU 39:IT VA 40:RO 41:CH 43:AT 44:GB GG IM JE
45:DK 46:SE 47:NO SJ BV 48:PL 49:DE 51:PE 52:MX 53:CU 54:AR 55:BR 56:CL 57:CO 58:VE
60:MY 61:AU CC CX 62:ID 63:PH 64:NZ PN 65:SG 66:TH 81:JP 82:KR 84:VN 86:CN 90:TR 91:IN
92:PK 93:AF 94:LK 95:MM 98:IR
211:SS 212:MA EH 213:DZ 216:TN 218:LY 220:GM 221:SN 222:MR 223:ML 224:GN 225:CI 226:BF
227:NE 228:TG 229:BJ 230:MU 231:LR 232:SL 233:GH 234:NG 235:TD 236:CF 237:CM 238:CV 239:ST
240:GQ 241:GA 242:CG 243:CD 244:AO 245:GW 246:IO 248:SC 249:SD 250:RW 251:ET 252:SO 253:DJ
254:KE 255:TZ 256:UG 257:BI 258:MZ 260:ZM 261:MG 262:RE YT TF 263:ZW 264:NA 265:MW 266:LS
267:BW 268:SZ 269:KM 290:SH 291:ER 297:AW 298:FO 299:GL
350:GI 351:PT 352:LU 353:IE 354:IS 355:AL 356:MT 357:CY 358:FI AX 359:BG 370:LT 371:LV
372:EE 373:MD 374:AM 375:BY 376:AD 377:MC 378:SM 380:UA 381:RS 382:ME 383:XK 385:HR 386:SI
387:BA 389:MK 420:CZ 421:SK 423:LI
500:FK GS 501:BZ 502:GT 503:SV 504:HN 505:NI 506:CR 507:PA 508:PM 509:HT 590:GP BL MF
591:BO 592:GY 593:EC 594:GF 595:PY 596:MQ 597:SR 598:UY 599:CW BQ
670:TL 672:NF AQ HM 673:BN 674:NR 675:PG 676:TO 677:SB 678:VU 679:FJ 680:PW 681:WF 682:CK
683:NU 685:WS 686:KI 687:NC 688:TV 689:PF 690:TK 691:FM 692:MH
850:KP 852:HK 853:MO 855:KH 856:LA 880:BD 886:TW
960:MV 961:LB 962:JO 963:SY 964:IQ 965:KW 966:SA 967:YE 968:OM 970:PS 971:AE 972:IL 973:BH
974:QA 975:BT 976:MN 977:NP 992:TJ 993:TM 994:AZ 995:GE 996:KG 998:UZ
"""
# Codes that no one country has: free phone, satellite and the like.
SHARED = "800 808 870 878 881 882 883 888 979".split()

SCRIPT = """
const given = JSON.parse(process.argv[1]);
const regions = new Intl.DisplayNames(["en"], { type: "region" });
const english = new Intl.DisplayNames(["en"], { type: "language" });
const countries = given.countries.map(code => [code, regions.of(code)]);
const languages = [];
for (const code of given.languages) {
  const name = english.of(code);
  if (name === code) continue;
  let own = null;
  if (Intl.DisplayNames.supportedLocalesOf([code]).length) {
    const found = new Intl.DisplayNames([code], { type: "language" });
    const written = found.of(code);
    if (found.resolvedOptions().locale.split("-")[0] === code && written !== code)
      own = written.charAt(0).toLocaleUpperCase(code) + written.slice(1);
  }
  languages.push([code, name, own]);
}
console.log(JSON.stringify({ countries, languages }));
"""


def icu():
    library = ctypes.CDLL("/usr/lib/libicucore.dylib")
    library.uloc_getISO3Country.restype = ctypes.c_char_p
    library.uloc_getISOLanguages.restype = ctypes.POINTER(ctypes.c_char_p)
    found, at, languages = library.uloc_getISOLanguages(), 0, []
    while found[at]:
        if len(found[at]) == 2:
            languages.append(found[at].decode())
        at += 1
    def three(code):
        return library.uloc_getISO3Country(f"_{code}".encode()).decode()
    def currency(code):
        out, status = (ctypes.c_uint16 * 4)(), ctypes.c_int(0)
        length = library.ucurr_forLocale(f"und_{code}".encode(), out, 4, ctypes.byref(status))
        return "".join(chr(c) for c in out[:length]) if status.value <= 0 and length == 3 else None
    return languages, three, currency


def quoted(value):
    return "null" if value is None else json.dumps(value, ensure_ascii=False)


def main():
    lines = Path("/usr/share/zoneinfo/iso3166.tab").read_text(encoding="utf-8").splitlines()
    codes = sorted([line.split("\t")[0] for line in lines if line and not line.startswith("#")] + ["XK"])
    calling, owners = {}, {}
    for number, text in re.findall(r"(\d+):((?:\s*[A-Z]{2}\b)+)", CALLING):
        owners[number] = text.split()
        for code in text.split():
            calling[code] = number
    assert not set(calling) - set(codes), set(calling) - set(codes)
    languages, three, currency = icu()
    given = json.dumps({"countries": codes, "languages": languages})
    names = json.loads(subprocess.run(["node", "-e", SCRIPT, given], check=True, capture_output=True,
                                      encoding="utf-8").stdout)
    def money(code):
        return None if code == "XXX" else code

    countries = ",\n".join(
        f'    {code}: [{quoted("XKX" if code == "XK" else three(code))}, {quoted(name)}, '
        f'{quoted(money(currency(code)))}, {quoted(calling.get(code))}]' for code, name in names["countries"])
    spoken = ",\n".join(f'    "{code}": [{quoted(name)}, {quoted(own)}]' for code, name, own in names["languages"])
    phones = ",\n".join(f'    "{number}": [{", ".join(quoted(c) for c in owners.get(number, []))}]'
                        for number in sorted([*owners, *SHARED]))
    source = Path(__file__).resolve().parents[1] / "src" / "index.kscript"
    text = source.read_text(encoding="utf-8")
    for name, table in (("countryTable", countries), ("languageTable", spoken), ("callingTable", phones)):
        text, count = re.subn(rf"(fn {name}\(\): map => \{{).*?(\n\}}\n)", lambda m: m[1] + "\n" + table + m[2],
                              text, count=1, flags=re.DOTALL)
        assert count == 1, name
    source.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
