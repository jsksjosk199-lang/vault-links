import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from vault_links import Finding, new_findings, parse_note, scan


ROOT = Path(__file__).resolve().parents[1]


class VaultTests(unittest.TestCase):
    def test_demo_and_baseline(self):
        current = list(scan(ROOT / "examples" / "current", []))
        previous = list(scan(ROOT / "examples" / "previous", []))
        items = list(new_findings(current, previous))
        self.assertEqual([(item.line, item.code) for item in items],
                         [(4, "AMBIGUOUS_TARGET"), (5, "MISSING_HEADING"), (7, "BARE_ALIAS")])
        self.assertEqual(items[0].candidates, ("Guides/Reference.md", "Notes/Reference.md"))

    def test_fence_comments_frontmatter_and_inline_code_are_ignored(self):
        text = (
            "---\naliases: [one, 'three, four', \x22Séven\x22]\n"
            "metadata: '[[hidden]]'\n---\n"
            "~~~bash\n[[hidden]]\n~~~\n"
            "\x60[[hidden]]\x60 [[visible\\|label]] %% [[hidden]]\n"
            "[[hidden]] %% [[Example#^item]]\n"
        )
        note = parse_note(text)
        self.assertEqual(note.aliases, {"one", "three, four", "séven"})
        self.assertEqual(note.links, [(8, "visible"), (9, "Example#^item")])

    def test_relative_attachments_block_and_heading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "notes").mkdir()
            (root / "map.png").write_bytes(b"fixture")
            (root / "Root.md").write_text("Heading\n=======\nDraft. ^draft\n", encoding="utf-8")
            (root / "notes" / "Input.md").write_text(
                "[[../Root#Heading]][[../Root#^draft]][[../map.png]][[../../Root]]\n"
                "#### Local\n[[#Local]][[../Root#^missing]]\n",
                encoding="utf-8",
            )
            self.assertEqual([item.code for item in scan(root, [])], ["MISSING_TARGET", "MISSING_BLOCK"])

    def test_multiset_baseline_preserves_duplicate_new_occurrences(self):
        baseline = [Finding("note.md", 1, "Missing", "MISSING_TARGET")]
        findings = baseline + [Finding("note.md", 3, "missing", "MISSING_TARGET")]
        self.assertEqual(list(new_findings(findings, baseline)), findings[1:])

    def test_cli_returns_json_and_nonzero(self):
        result = subprocess.run(
            [sys.executable, "vault_links.py", "examples/current", "--baseline", "examples/previous",
             "--format", "json"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["pre_existing_count"], 1)
        self.assertEqual(len(payload["findings"]), 3)


if __name__ == "__main__":
    unittest.main()
