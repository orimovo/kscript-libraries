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
EMITS = {"model": "FROM", "where": "WHERE", "find": "WHERE", "findBy": "WHERE", "page": "LIMIT", "rows": "LIMIT",
         "paginate": "LIMIT", "orderBy": "ORDER BY", "latest": "ORDER BY", "oldest": "ORDER BY",
         "count": "SELECT", "sum": "SELECT", "average": "SELECT", "min": "SELECT", "max": "SELECT"}
# The SQL function each figure asks the database for.
FIGURES = {"count": "COUNT", "sum": "SUM", "average": "AVG", "min": "MIN", "max": "MAX"}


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
                self.assertRegex(header, rf"\b{name}\??:", f"{verb}: {name}")

    def test_each_figure_names_the_function_it_uses(self):
        for verb, function in FIGURES.items():
            line = SOURCE[re.search(rf"^export fn {verb}\(", SOURCE, re.M).start():].split("\n", 1)[0]
            self.assertIn(function, line, verb)
            self.assertIn(f"{function}(", templates()[verb], verb)

    def test_each_template_starts_with_a_clause_the_verb_emits(self):
        # `rows` and `paginate` read through `page`. Conditions, orders and
        # figures are each built in one place.
        sources = dict.fromkeys(EMITS, SOURCE) | {"page": body("page"), "rows": body("page"), "paginate": body("page")}
        for verb, text in templates().items():
            keyword = EMITS[verb]
            self.assertTrue(text.startswith(keyword + " "), verb)
            self.assertIn(keyword, sources[verb], verb)


if __name__ == "__main__":
    unittest.main()
