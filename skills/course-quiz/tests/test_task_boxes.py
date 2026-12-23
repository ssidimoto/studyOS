"""Cases à cocher des notes : repérage, écriture, rendu et blocs de code dans une puce (sous node)."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
NOTE = "- [ ] one\n  ```\n  - [ ] code\n  cd x\n  ```\n- [x] two\n\n| Done | Day |\n|:-:|---|\n| ☐ | Thu |\n| ☑ | [ ] not alone |\n"


def run(body):
    script = ("const c = require('./assets/cheatsheet.js'), n = require('./assets/notes.js');"
              "const {md, mdInline} = require('./assets/markdown.js').create({tex: (s) => s});"
              f"const s = {json.dumps(NOTE)}; {body}")
    res = subprocess.run([NODE, "-e", script], cwd=SKILL, capture_output=True, text=True, timeout=60)
    if res.returncode:
        raise AssertionError(res.stderr[-1800:])
    return json.loads(res.stdout)


@unittest.skipUnless(NODE, "node absent")
class TestTaskBoxes(unittest.TestCase):
    def test_boxes_are_found_outside_code_blocks(self):
        got = run("console.log(JSON.stringify(c.findTasks(s).map((t) => [t.mark, t.done])))")
        self.assertEqual(got, [["[ ]", False], ["[x]", True], ["☐", False], ["☑", True]])

    def test_setting_a_box_changes_that_box_only(self):
        got = run("""const out = c.findTasks(s).map((t, i) => { const on = c.setTask(s, i, !t.done);
            return [on.length === s.length, [...on].filter((ch, k) => ch !== s[k]).length, c.setTask(on, i, t.done) === s]; });
          console.log(JSON.stringify([out, c.setTask(s, 99, true) === s, c.setTask('- [ ] a\\r\\n- [ ] b', 1, true)]))""")
        self.assertEqual(got, [[[True, 1, True]] * 4, True, "- [ ] a\r\n- [x] b"])

    def test_render_has_clickable_boxes_and_a_real_code_block_in_the_item(self):
        html = run("console.log(JSON.stringify(c.sheetToHtml(s, {md, mdInline, esc: String}).html))")
        for i in range(4):
            self.assertIn(f'data-task="{i}"', html)
        self.assertEqual(html.count('type="checkbox"'), 4)
        self.assertEqual(html.count(" checked"), 2)
        self.assertNotIn("disabled", html)
        self.assertEqual(html.count('<li class="md-taskitem">'), 2)
        self.assertRegex(html, r'one<pre class="md-code cs-code">')
        self.assertIn("- [ ] code", html)

    def test_projection_does_not_count_box_markers_as_text(self):
        got = run("console.log(JSON.stringify(n.projectMarkdown('- [ ] a\\n\\n| ☐ | b |').text))")
        self.assertEqual(got, "ab")

    def test_preview_line_keeps_formulas_and_shows_boxes(self):
        notes = [r"$$\frac{1}{2}$$", "$$\n\\frac{1}{2}\n$$", "- [ ] **Install** [it](a/b.md)", "## Title\n- [x] done", "| a | b |\n|---|---|", "", "cost \\$5"]
        got = run(f"console.log(JSON.stringify({json.dumps(notes)}.map((markdown) => n.snippetMd({{ markdown }}))))")
        self.assertEqual(got, [r"$\frac{1}{2}$", r"$\frac{1}{2}$", "☐ **Install** it", "☑ done", "a · b", "Empty note", "cost \\$5"])


if __name__ == "__main__":
    unittest.main()
