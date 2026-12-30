"""Small scanner fixtures. Run from the repository with unittest discover -s ci."""

import json
import tempfile
import unittest
from pathlib import Path

from compare import compare, prepare, scripts_in


class Comparison(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.reports = Path(temp.name) / "reports"
        self.reports.mkdir()
        self.target = {
            "Target": "requirements.txt",
            "Packages": [
                {"Name": "demo", "Version": "1"},
                {"Name": "app", "Version": "2"},
            ],
        }
        self.npm = {
            "Target": "package-lock.json",
            "Packages": [{"Name": "@org/tool", "Version": "3"}],
        }
        self.targets = [self.target, self.npm]
        self.paths = [
            "example.py",
            "app.js",
            "lib.ts",
            "Widget.svelte.inline0.ts",
            "Widget.svelte.inline1.ts",
        ]
        for side in ("base", "merge"):
            tree = self.reports.parent / side
            tree.mkdir()
            (tree / "example.py").write_text("pass")
            (tree / "requirements-dev.lock").write_text(
                "demo==1 ; sys_platform == 'win32'\n"
            )
            (tree / "requirements.lock").write_text("app==2\n")
            frontend = tree / "frontend"
            frontend.mkdir()
            (frontend / "package.json").write_text("{}")
            lock = {
                "packages": {
                    "": {},
                    "node_modules/@org/tool": {"version": "3", "dev": True},
                }
            }
            (frontend / "package-lock.json").write_text(json.dumps(lock))
            (tree / "app.js").write_text("alert(1)")
            (tree / "lib.ts").write_text("const x: number = 1")
            (tree / "Widget.svelte").write_text(
                '<script module>const a = 1</script><script lang="ts">const b: number = 2</script>'
            )
            prepare(tree, tree)
            self.assertEqual((tree / self.paths[-1]).read_text(), "const b: number = 2")
            self.assertEqual(
                (tree / "requirements.txt").read_text(), "app==2\ndemo==1\n"
            )
            self.write(side + "-Gitleaks", [])
            self.write(side + "-Trivy", {"Results": self.targets})
            self.write(
                side + "-Semgrep",
                {"errors": [], "results": [], "paths": {"scanned": self.paths}},
            )
        self.write("history", [])

    def write(self, name, data):
        (self.reports / f"{name}.json").write_text(json.dumps(data))

    def test_compare(self):
        self.assertEqual(compare(self.reports), 0)
        self.target["Vulnerabilities"] = [
            {"PkgName": "demo", "InstalledVersion": "1", "Severity": "HIGH", "VulnerabilityID": "example"}
        ]
        self.write("merge-Trivy", {"Results": self.targets})
        self.assertEqual(compare(self.reports), 1)
        self.write("base-Trivy", {"Results": self.targets})
        self.assertEqual(compare(self.reports), 0)
        self.write("history", [{"RuleID": "rule", "File": "example.py"}])
        self.assertEqual(compare(self.reports), 1)

    def test_different_match_same_rule(self):
        item = {
            "check_id": "rule",
            "path": "example.py",
            "extra": {"severity": "ERROR"},
            "start": {"offset": 0},
            "end": {"offset": 4},
        }
        for side in ("base", "merge"):
            self.write(
                side + "-Semgrep",
                {"errors": [], "results": [item], "paths": {"scanned": self.paths}},
            )
        (self.reports.parent / "merge" / "example.py").write_text("exit")
        self.assertEqual(compare(self.reports), 1)

    def test_missing_coverage(self):
        for missing in self.paths:
            paths = [p for p in self.paths if p != missing]
            self.write(
                "merge-Semgrep",
                {"errors": [], "results": [], "paths": {"scanned": paths}},
            )
            with self.assertRaisesRegex(ValueError, "source scan"):
                compare(self.reports)
        for target in self.targets:
            package = target["Packages"].pop()
            self.write("merge-Trivy", {"Results": self.targets})
            with self.assertRaisesRegex(ValueError, "dependency scan"):
                compare(self.reports)
            target["Packages"].append(package)

    def test_incomplete_script(self):
        tree = self.reports.parent / "merge"
        (tree / "Widget.svelte").write_text("<script>broken")
        with self.assertRaisesRegex(ValueError, "Svelte"):
            prepare(tree, tree)

    def test_development_finding_reaches_production(self):
        self.target["Vulnerabilities"] = [
            {"PkgName": "demo", "InstalledVersion": "1", "Severity": "HIGH", "VulnerabilityID": "example"}
        ]
        for side in ("base", "merge"):
            self.write(side + "-Trivy", {"Results": self.targets})
        (self.reports.parent / "merge/requirements.lock").write_text("app==2\ndemo==1\n")
        self.assertEqual(compare(self.reports), 1)

    def test_quoted_attribute_and_script_body(self):
        tree = self.reports.parent / "merge"
        (tree / "Widget.svelte").write_text(
            '<script data-label="a > b">if (a < b) f()</script>'
        )
        self.assertEqual([body for _, body in scripts_in(tree)], ["if (a < b) f()"])
