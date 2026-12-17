"""compiler_range.py must agree with kscript-lang's Version::satisfies.

compiler_range_cases.txt lines are VERSION|RANGE|RESULT. The results were
produced by src/version.rs in kscript-lang (true, false or error).
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import compiler_range  # noqa: E402


class CompilerRange(unittest.TestCase):
    def test_matches_the_compiler(self):
        for line in (ROOT / "tests/compiler_range_cases.txt").read_text().strip("\n").split("\n"):
            version, rest = line.split("|", 1)
            range_, expected = rest.rsplit("|", 1)
            with self.subTest(line):
                try:
                    result = str(compiler_range.satisfies(version, range_)).lower()
                except ValueError:
                    result = "error"
                self.assertEqual(result, expected)

    def test_rejects_non_strings_and_long_ranges(self):
        # 86 euro signs: 258 UTF-8 bytes, under 256 characters.
        for bad in (None, 1, ">=0.1.0 " * 40, ">=0.1.0 " + "€" * 86):
            with self.assertRaises(ValueError):
                compiler_range.satisfies("0.4.0", bad)


if __name__ == "__main__":
    unittest.main()
