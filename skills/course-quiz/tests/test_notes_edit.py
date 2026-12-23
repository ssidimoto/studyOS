"""« Edit here » (sélection → position dans le Markdown), fenêtres réglables et position gardée : fonctions pures sous node, avec le
vrai md() d'app.js, et câblage par le texte des sources. La sélection, le défilement et le glisser ne sont pas vérifiés ici."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
ASSETS = SKILL / "assets"
NODE = shutil.which("node")

# md() et ses voisins sont pris dans app.js ; le texte affiché = le HTML sans balises, entités décodées, formules → \u0002
PRELUDE = r"""
const fs = require('fs');
const app = fs.readFileSync('assets/app.js', 'utf8');
const cut = (from, to) => app.slice(app.indexOf(from), app.indexOf(to, app.indexOf(from)));
const {md, mdInline, esc} = new Function(cut('const esc = ', '\n') + '\n' + cut('function tex(', '\n}\n') + '\n}\n'
  + cut('function md(src)', '\nconst mdEl') + '\nreturn {md, mdInline, esc};')();
const n = require('./assets/notes.js'), sh = require('./assets/cheatsheet.js');
const shown = (src) => sh.sheetToHtml(src, {md, mdInline, esc}).html.replace(/<code class="tex">[\s\S]*?<\/code>/g, '\u0002')
  .replace(/<[^>]+>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&').replace(/\s+/g, '');
"""

SAMPLE = """## Price #
- **Value**: the axis is *price*, not price of $V - P$ *(W04 · B6)*
  - ==a **nested** price== and `code * here` costs \\$5 & <more>
1) first

Plain price line
second line with snake_case and 2 * 3 * 4

| a | b |
|---|---|
| x \\| y | **z** |

```
**literal**
```
$$
\\sum x
$$
"""


def run(script):
    res = subprocess.run([NODE, "-e", PRELUDE + script], cwd=SKILL, capture_output=True, text=True, timeout=60)
    if res.returncode:
        raise AssertionError(res.stderr[-1800:])
    return json.loads(res.stdout)


@unittest.skipUnless(NODE, "node absent")
class TestSourcePosition(unittest.TestCase):
    def test_projection_equals_what_the_renderer_shows(self):
        got = run(f"const s = {json.dumps(SAMPLE)}; console.log(JSON.stringify([n.projectMarkdown(s).text, shown(s)]))")
        self.assertEqual(got[0], got[1])

    def test_repeated_word_bold_and_formula(self):
        got = run(f"""const s = {json.dumps(SAMPLE)}, all = shown(s);
          const at = (i, word) => {{ const [a, b] = n.sourceRange(s, all.slice(0, i), word); return [a, s.slice(a, b)]; }};
          const second = all.indexOf('price', all.indexOf('price') + 1);
          console.log(JSON.stringify([at(second, 'price'), at(all.indexOf('nested'), 'nested'), at(all.indexOf('\\u0002'), '\\u0002'), s.indexOf('price of')]))""")
        self.assertEqual(got[0], [got[3], "price"])                    # la 2e occurrence dans la puce, pas la première
        self.assertEqual(got[1][1], "nested")
        self.assertEqual(got[2][1], "$V - P$")

    def test_selection_that_the_source_does_not_contain_still_lands_nearby(self):
        got = run("console.log(JSON.stringify([n.sourceRange('- abc', 'ab', 'zzz'), n.sourceRange('- abc', 'abcdef', 'q')]))")
        self.assertEqual(got, [[4, 4], [5, 5]])

    @unittest.skipUnless(os.environ.get("CQ_REAL_NOTES"), "CQ_REAL_NOTES=<racine EPFL> pour vérifier les vraies notes (lecture seule)")
    def test_real_notes(self):
        root = Path(os.environ["CQ_REAL_NOTES"])
        files = [str(p) for pat in ("*/*/quizzes/cheatsheet.md", "*/*/quizzes/notes/*.md") for p in root.glob(pat)]
        got = run(f"""console.log(JSON.stringify({json.dumps(files)}.map((f) => {{ const s = fs.readFileSync(f, 'utf8').replace(/\\r\\n?/g, '\\n');
          const a = n.projectMarkdown(s).text, b = shown(s); let i = 0; while (i < a.length && a[i] === b[i]) i++;
          return [f, a === b, a.slice(i - 20, i + 40), b.slice(i - 20, i + 40), a.length]; }})))""")
        print([(Path(x[0]).name, x[4]) for x in got])
        self.assertEqual([x[:4] for x in got if not x[1]], [])


class TestWiring(unittest.TestCase):
    def test_edit_full_screen_and_new_tab(self):
        ui, notes, material = ((ASSETS / f).read_text(encoding="utf-8") for f in ("ui.js", "notes.js", "material.js"))
        self.assertIn("contextMenu: { register }, frame, standalone", ui)
        for text in ("startEdit(sel.edit)", "data-edit", "?window=notes&note=", 'key: "notes"'):
            self.assertIn(text, notes)
        for text in ('key: "material"', "?window=material&deck=", "posKey(st.deck)", "frame.setFull(false)"):
            self.assertIn(text, material)



class TestSlideArrows(unittest.TestCase):
    def test_left_and_right_change_page_from_anywhere_in_the_window(self):
        src = (Path(__file__).resolve().parent.parent / "assets" / "material.js").read_text(encoding="utf-8")
        self.assertIn('jump(current() + (e.key === "ArrowRight" ? 1 : -1));', src)
        self.assertIn('modal.dialog.addEventListener("keydown", viewer.onKey);', src)
        self.assertIn('close: () => modal.close("action")', src)                     # « nouvel onglet » ferme la fenêtre
        self.assertIn("full, tab, more));", src)
        self.assertIn("scroller.scrollLeft = (scroller.scrollWidth - scroller.clientWidth) / 2;", src)
        css = (Path(__file__).resolve().parent.parent / "assets" / "slides.css").read_text(encoding="utf-8")
        self.assertIn(".sl-page { position: relative; margin: 0 auto;", css)

if __name__ == "__main__":
    unittest.main()
