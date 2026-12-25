"""tests/library_examples.py with made-up packages and a made-up kscript."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import library_examples as examples


def case(package, name, passed=True, code=None, file="a.test.kscript"):
    found = {"file": f"/tmp/x/libraries/{package}/src/{file}", "name": name, "passed": passed}
    return found if passed else {**found, "diagnostic": {"code": code}}


def answer(cases, code=None):
    failed = sum(not one["passed"] for one in cases)
    document = {"result": {"cases": cases, "passed": len(cases) - failed, "failed": failed}}
    return subprocess.CompletedProcess([], 1 if failed else 0, json.dumps(document) if code is None else code, "")


class CarriesOn(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.libraries = Path(folder.name) / "libraries"
        self.answers, self.asked = {}, []
        for name in ("kscript-a", "kscript-b", "kscript-c"):
            (self.libraries / name / "src").mkdir(parents=True)
            (self.libraries / name / "kscript.json").write_text(json.dumps({"name": name}), encoding="utf-8")
            (self.libraries / name / "src/a.test.kscript").write_text("", encoding="utf-8")
            self.answers[name] = answer([case(name, "works")])

    def run_it(self, serves=None):
        """The exit status, and the cases that the last line gives the compiler's check."""
        def kscript(command, **options):
            name = Path(command[2]).name
            self.asked.append(name)
            found = self.answers[name]
            if isinstance(found, BaseException):
                raise found
            return found

        argv, served, ran = ["library_examples.py", "kscript"], {}, examples.served
        if serves:
            program = self.libraries.parent / "kscript-services"
            program.write_text("", encoding="utf-8")
            argv, served = [*argv, str(program)], {"kscript-b": 1}
            ran = mock.Mock(side_effect=serves)
        said = io.StringIO()
        context = json.dumps({"result": {"version": "1.0.0"}})
        with mock.patch.object(examples, "LIBRARIES", self.libraries), mock.patch.object(examples, "SERVED", served), \
                mock.patch.object(examples, "served", ran), mock.patch.object(examples.sys, "argv", argv), \
                mock.patch.object(examples.subprocess, "check_output", return_value=context), \
                mock.patch.object(examples.subprocess, "run", kscript), contextlib.redirect_stdout(said):
            status = examples.main()
        listed = [line.removeprefix(examples.CASES) for line in said.getvalue().splitlines()
                  if line.startswith(examples.CASES)]
        return status, json.loads(listed[-1]) if listed else []

    def cases(self):
        status, listed = self.run_it()
        self.assertEqual(status, 1)
        self.assertEqual(self.asked, ["kscript-a", "kscript-b", "kscript-c"])
        return {(one["file"].split("libraries/")[1], one["diagnostic"]["code"]) for one in listed}

    def test_passing_packages(self):
        status, listed = self.run_it()
        self.assertFalse(status)
        self.assertEqual(listed, [])

    def test_every_bad_package_is_named(self):
        self.answers["kscript-a"] = answer([case("kscript-a", "works"), case("kscript-a", "one", False, "KS_TYPE")])
        self.answers["kscript-c"] = answer([case("kscript-c", "two", False, "KS_SYNTAX")])
        self.assertEqual(self.cases(), {("kscript-a/src/a.test.kscript", "KS_TYPE"),
                                        ("kscript-c/src/a.test.kscript", "KS_SYNTAX")})

    def test_a_package_that_gives_no_result_does_not_end_the_run(self):
        self.answers["kscript-a"] = answer([], code="not JSON")
        self.answers["kscript-b"] = subprocess.TimeoutExpired("kscript", 120)
        self.assertEqual(self.cases(), {("kscript-a/", None), ("kscript-b/", None)})

    def test_a_test_file_that_did_not_run_is_a_failure(self):
        (self.libraries / "kscript-b/src/other.test.kscript").write_text("", encoding="utf-8")
        self.assertEqual(self.cases(), {("kscript-b/other.test.kscript", None)})

    def test_a_package_that_newly_asks_the_service_is_a_failure(self):
        self.answers["kscript-b"] = answer([case("kscript-b", "example:send", False, "KS_GRANT")])
        self.assertEqual({name for name, code in self.cases()},
                         {"kscript-b/", "kscript-b/src/a.test.kscript"})

    def test_a_red_test_does_not_hide_what_fails_with_the_service(self):
        self.answers["kscript-b"] = answer([case("kscript-b", "one", False, "KS_TYPE"),
                                            case("kscript-b", "example:send", False, "KS_GRANT")])
        broken = examples.problem("kscript-b", "send with the service", code="KS_HOST")
        for serves, found in (([(0, [broken], answer([]))], "send with the service"),
                              (ValueError("not JSON"), "no readable result: ValueError")):
            with self.subTest(found):
                status, listed = self.run_it(serves)
                self.assertEqual(status, 1)
                self.assertEqual({one["name"] for one in listed}, {"one", found})


if __name__ == "__main__":
    unittest.main()
