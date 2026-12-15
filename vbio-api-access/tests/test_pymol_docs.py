from __future__ import annotations

import re
import shlex
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from pymol_support import SKILL_DIR, parser_commands

import pymol_ctl

SKILL_ROOT = SKILL_DIR.parent
REFERENCES = ["analysis.md", "figures.md", "palettes.md", "selections.md", "troubleshooting.md", "viewing.md", "workflows.md"]
CLIENT = re.compile(r"python3 (?:<skill>/|pymol/)scripts/pymol_ctl\.py")


def docs() -> list[Path]:
    return [SKILL_DIR / "SKILL.md", *sorted((SKILL_DIR / "references").glob("*.md")), SKILL_ROOT / "README.md", SKILL_ROOT / "README_zh.md"]


def documented_commands() -> list[tuple[Path, int, str]]:
    found = []
    for path in docs():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = CLIENT.match(line.strip())
            if match:
                found.append((path, number, shlex.split(line.strip()[match.end():].rstrip("`"))))
    return found


class SkillFileTests(unittest.TestCase):
    def text(self) -> str:
        return (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")

    def test_the_frontmatter_carries_the_portable_fields_only(self) -> None:
        match = re.match(r"---\n(.*?)\n---\n", self.text(), re.S)
        fields = dict(line.split(":", 1) for line in match.group(1).splitlines() if not line.startswith(" "))
        self.assertEqual({name.strip() for name in fields}, {"name", "description", "license", "metadata"})
        self.assertEqual(fields["name"].strip(), SKILL_DIR.name)
        self.assertLessEqual(len(fields["description"].strip()), 500)
        self.assertNotIn(": ", fields["description"], "an unquoted colon breaks the YAML frontmatter")
        for word in ("Use when", "Not for"):
            self.assertIn(word, fields["description"])
        self.assertNotIn("<", match.group(1).splitlines()[2])
        self.assertIn('  version: "', match.group(1))

    def test_the_entry_point_is_short_and_routes_to_every_reference(self) -> None:
        text = self.text()
        self.assertLess(len(text.splitlines()), 150)
        self.assertEqual(sorted(path.name for path in (SKILL_DIR / "references").glob("*.md")), REFERENCES)
        self.assertEqual(sorted(set(re.findall(r"\]\(references/([a-z]+\.md)\)", text))), REFERENCES)
        self.assertLess(text.index("## Start with the current request"), text.index("## Commands"))
        self.assertIn("## Rules learned from running PyMOL", text)

    def test_every_command_has_a_home_in_the_entry_point(self) -> None:
        text = self.text()
        self.assertEqual([command for command in parser_commands() if f"`{command}`" not in text], [])


class ReferenceTests(unittest.TestCase):
    def test_references_link_one_level_deep_and_never_to_each_other(self) -> None:
        for path in (SKILL_DIR / "references").glob("*.md"):
            for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                if target.startswith(("http:", "https:", "#")):
                    continue
                with self.subTest(doc=path.name, target=target):
                    self.assertFalse(target.startswith("references/"), f"{path.name} links to another reference")
                    self.assertTrue((path.parent / target.split("#")[0]).exists(), f"{path.name}: {target} does not exist")
                    self.assertLessEqual(target.count("/"), 1, f"{path.name}: {target} is nested")

    def test_reference_files_are_short_enough_to_load_whole(self) -> None:
        for path in (SKILL_DIR / "references").glob("*.md"):
            with self.subTest(doc=path.name):
                self.assertLess(len(path.read_text(encoding="utf-8").splitlines()), 150)

    def test_the_readmes_list_every_command_group(self) -> None:
        for name in ("README.md", "README_zh.md"):
            text = (SKILL_ROOT / name).read_text(encoding="utf-8")
            with self.subTest(doc=name):
                for command in ("select", "inspect", "render", "style", "measure", "edit", "sequence"):
                    self.assertIn(command, text)
                self.assertIn("troubleshooting", (SKILL_ROOT / "README.md").read_text(encoding="utf-8"))
                self.assertNotIn("compatibility", text.split("## PyMOL", 1)[1])
                for target in re.findall(r"\]\((README[a-z_]*\.md)\)", text):
                    self.assertTrue((SKILL_ROOT / target).is_file(), f"{name}: {target}")


class DocumentedCommandTests(unittest.TestCase):
    def test_every_documented_command_parses(self) -> None:
        commands = documented_commands()
        self.assertGreater(len(commands), 120)
        parser = pymol_ctl.build_parser()
        for path, number, argv in commands:
            with self.subTest(doc=path.name, line=number, command=" ".join(argv)):
                try:
                    with redirect_stderr(StringIO()), redirect_stdout(StringIO()):
                        parser.parse_args(argv)
                except SystemExit:
                    self.fail(f"{path.name}:{number}: {' '.join(argv)}")

    def test_the_client_is_always_reached_through_its_scripts_directory(self) -> None:
        for path in docs():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                for match in re.finditer(r"pymol_ctl\.py", line):
                    with self.subTest(doc=path.name, line=number):
                        self.assertTrue(line[:match.start()].endswith("scripts/"), line)


if __name__ == "__main__":
    unittest.main()
