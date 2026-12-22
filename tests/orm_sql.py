"""Check that kscript/orm's editor SQL templates match the SQL it builds.

Run `python3 -B tests/orm_sql.py`. Offline, no database. Each `<verb>Sql`
constant must name an exported verb, stay inside the editor's closed template
grammar and begin with a clause the verb's body really emits.
"""

from pathlib import Path
import re
import unittest

SOURCE = (Path(__file__).resolve().parents[1] / "libraries/kscript-orm/src/index.kscript").read_text()
PLAIN = re.compile(r"^[A-Za-z0-9 _,.*()=<>!?]*$")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\??[A-Za-z0-9 _,.*()=<>!?]*\}")
# Where the runtime builds each clause, by the verb that contributes it.
EMITS = {"model": "FROM", "where": "WHERE", "find": "WHERE", "findBy": "WHERE", "page": "LIMIT", "rows": "LIMIT"}


def templates():
    return dict(re.findall(r"^export const (\w+)Sql: string = '([^'\n]*)'$", SOURCE, re.M))


def body(verb):
    start = re.search(rf"^export fn {verb}\(", SOURCE, re.M).start()
    end = SOURCE.find("\n}\n", start)
    return SOURCE[start:end]


class TemplateTests(unittest.TestCase):
    def test_every_template_names_an_exported_verb(self):
        found = templates()
        self.assertEqual(set(found), set(EMITS))
        for verb in found:
            self.assertIsNotNone(re.search(rf"^export fn {verb}\(", SOURCE, re.M), verb)

    def test_templates_stay_in_the_editor_grammar(self):
        for verb, text in templates().items():
            outside = PLACEHOLDER.sub("", text)
            self.assertLessEqual(len(text), 256, verb)
            self.assertRegex(outside, PLAIN, verb)
            self.assertNotIn("{", outside, verb)

    def test_placeholders_are_declared_parameters(self):
        for verb, text in templates().items():
            header = body(verb).split("{", 1)[0]
            # The editor fills `{match}` from the named model fields.
            for name in set(PLACEHOLDER.findall(text)) - {"match"}:
                self.assertIn(f"{name}:", header, f"{verb}: {name}")

    def test_each_template_starts_with_a_clause_the_verb_emits(self):
        # `rows` reads through `page`, and conditions are built in one place.
        sources = dict.fromkeys(EMITS, SOURCE) | {"page": body("page"), "rows": body("page")}
        for verb, text in templates().items():
            keyword = EMITS[verb]
            self.assertTrue(text.startswith(keyword + " "), verb)
            self.assertIn(keyword, sources[verb], verb)


if __name__ == "__main__":
    unittest.main()
