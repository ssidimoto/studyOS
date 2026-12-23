"""markdown.js (markdown-it + Prism) : ce qui est rendu, ce qui ne doit jamais l'être, et la position source des nouvelles syntaxes."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

JS = r"""
const {create} = require('./assets/markdown.js');
const {md, mdInline} = create({tex: (t, d) => `<m${d ? "D" : ""}>${t}</m>`});
const n = require('./assets/notes.js');
"""


@unittest.skipUnless(NODE, "node absent")
class TestMarkdown(unittest.TestCase):
    def run_js(self, script):
        res = subprocess.run([NODE, "-e", JS + script], cwd=SKILL, capture_output=True, text=True, timeout=60)
        if res.returncode:
            raise AssertionError(res.stderr[-1500:])
        return json.loads(res.stdout)

    def render(self, *sources):
        return self.run_js(f"console.log(JSON.stringify({json.dumps(sources)}.map(md)))")

    def test_nothing_dangerous_gets_through(self):
        for html in self.render("<script>x</script>", "![i](http://e/x.png)", "[x](javascript:alert(1))", '[a](http://e "$y$")',
                                "<img src=x onerror=y>", "```a\"onmouseover=\"x\ny\n```"):
            self.assertNotIn("<script", html)
            self.assertNotIn("<img", html)
            self.assertNotIn('href="javascript', html)
            self.assertNotIn('"onmouseover="', html)
            self.assertNotIn('title="<', html)

    def test_math_keeps_its_delimiters(self):
        table, code, fence, open_fence, money = self.render("| $P(A|B)$ | b |\n|---|---|", "`$a$`", "```\n$a$\n```", "```py\n$a$", "\\$5 and $x$")
        self.assertIn("<th><m>P(A|B)</m></th>", table)
        for html in (code, fence, open_fence):
            self.assertIn("$a$", html)
            self.assertNotIn("<m>", html)
        self.assertEqual(money, "<p>$5 and <m>x</m></p>")

    def test_code_is_coloured_and_unknown_languages_are_escaped(self):
        c, other = self.render("```cuda\nint x;\n```", "```brainfog\n<b>\n```")
        self.assertIn('data-lang="cuda"', c)
        self.assertIn('<span class="token keyword">int</span>', c)
        self.assertIn("&lt;b&gt;", other)

    def test_a_multiplication_is_not_italic(self):
        got, = self.render("4.7*11.2 and 7.8*4.1, *real* and a**b**c")
        self.assertEqual(got, "<p>4.7*11.2 and 7.8*4.1, <em>real</em> and a<strong>b</strong>c</p>")

    def test_internal_links_reach_their_heading(self):
        html, = self.render("[a](#0-setup-and-toy-data) [b](http://e)")
        self.assertIn('<a href="#0-setup-and-toy-data" class="md-anchor">', html)
        self.assertIn('<a href="http://e" target="_blank"', html)
        got = self.run_js("""const m = require('./assets/markdown.js');
          const pairs = [['#0-setup-and-toy-data', '0. Setup and toy data'], ['#8-regression-statsmodels', '8. Regression (statsmodels)'],
            ['#4-group-aggregate-combine-reshape', '4. Group, aggregate, combine, reshape'], ['#Traps%20and%20Discuss%20answers', 'Traps and Discuss answers']];
          console.log(JSON.stringify(pairs.map(([h, t]) => m.anchorKey(h) === m.slug(t))))""")
        self.assertEqual(got, [True] * 4)

    def test_a_list_keeps_its_first_number(self):
        got = self.run_js("""const sh = require('./assets/cheatsheet.js');
          console.log(JSON.stringify(sh.sheetToHtml('0. zero\\n1. one', {md, mdInline, esc: String}).html))""")
        self.assertEqual(got, '<ol start="0"><li>zero</li><li>one</li></ol>')

    def test_one_line_text_never_becomes_a_block(self):
        got = self.run_js("console.log(JSON.stringify(['> 5%', '# of users', '---', '0. Setup'].map(mdInline)))")
        self.assertEqual(got, ["&gt; 5%", "# of users", "---", "0. Setup"])

    def test_edit_here_finds_the_source_through_the_new_syntax(self):
        for source, before, picked in (("> quoted word", "quoted", "word"), ("see [the docs](http://e/a) now", "seethedocs", "now"),
                                       ("a ~~old~~ new", "aold", "new"), ("_it_ then __bold__ end", "itthenbold", "end"),
                                       ("a \\* b", "a*", "b"), ("> ```c\n> int x;\n> ```", "int", "x;"), ("a\n\n---\n\nz", "a", "z"),
                                       ("| `a \\| b` | end |\n|---|---|", "a|b", "end")):
            with self.subTest(source=source):
                a, b = self.run_js(f"console.log(JSON.stringify(n.sourceRange({json.dumps(source)}, {json.dumps(before)}, {json.dumps(picked)})))")
                self.assertEqual(source[a:b], picked)


if __name__ == "__main__":
    unittest.main()
