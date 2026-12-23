"""Fondation côté navigateur : assets servis, JS valide, ui.js (fonctions pures sous node), coquille app.html.

    python3 -m unittest discover -s tests -p 'test_foundation_assets.py'
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import serve  # noqa: E402

ASSETS = SKILL / "assets"
NODE = shutil.which("node")
MODULE_FILES = ("ui", "navigator", "slides", "cheatsheet", "notes")


def node(*args, stdin=None):
    return subprocess.run([NODE, *args], input=stdin, capture_output=True, text=True, timeout=60)


class TestShellPage(unittest.TestCase):
    def test_app_html_order(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        css = re.findall(r'<link rel="stylesheet" href="([^"]+)"', html)
        self.assertEqual(css, ["/vendor/katex/katex.min.css", "/assets/style.css", "/assets/chat.css", "/assets/ui.css",
                               "/assets/navigator.css", "/assets/slides.css", "/assets/cheatsheet.css", "/assets/notes.css"])
        scripts = re.findall(r'<script defer src="([^"]+)"', html)
        self.assertEqual(scripts, ["/vendor/katex/katex.min.js", "/assets/vendor-markdown-it.js", "/assets/vendor-markdown-mark.js",
                                   "/assets/vendor-prism.js", "/assets/markdown.js", "/assets/app.js", "/assets/ui.js", "/assets/chat.js",
                                   "/assets/navigator.js", "/assets/slides.js", "/assets/cheatsheet.js",
                                   "/assets/material.js", "/assets/notes.js"])

    def test_every_referenced_asset_exists(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        for ref in re.findall(r'(?:href|src)="/assets/([^"]+)"', html):
            self.assertTrue((ASSETS / ref).is_file(), ref)
            self.assertRegex(ref, serve.ASSET_NAME.pattern)
        for name in MODULE_FILES:
            for ext in ("js", "css"):
                self.assertTrue((ASSETS / f"{name}.{ext}").is_file(), f"{name}.{ext}")


class TestQnavLayoutCss(unittest.TestCase):
    """:empty teste le DOM, pas le display : la page ne doit s'élargir à 1260 px que quand la colonne .qnav est vraiment
    affichée. Tant que le repli en une colonne (≤ 1100 px, tiroir de chat ouvert) cache .qnav, la page garde sa largeur
    d'origine (sinon la colonne des questions passe d'environ 920 px à 1180 px à l'ouverture du chat)."""

    def test_wide_page_only_when_qnav_is_displayed(self):
        css = (ASSETS / "style.css").read_text(encoding="utf-8")
        rules = [line for line in css.splitlines() if "has-qnav" in line and "max-width: 1260px" in line]
        self.assertEqual(len(rules), 1, rules)
        self.assertTrue(rules[0].startswith("@media (min-width: 1101px)"), rules[0])    # le repli commence à 1100 px
        self.assertIn("body:not(.chat-open)", rules[0])
        # les deux conditions de repli dont la règle dépend existent bien
        self.assertRegex(css, r"@media \(max-width: 1100px\) \{[^@]*\.qnav \{ display: none; \}")
        chat = (ASSETS / "chat.css").read_text(encoding="utf-8")
        self.assertIn("body.chat-open .qnav { display: none; }", chat)


class TestAssetsServed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QUIZ_QUIET"] = "1"
        cls.tmp = Path(tempfile.mkdtemp())
        cls.server = serve.make_server(cls.tmp, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp)

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body, r.getheader("Content-Type")

    def test_every_js_and_css_of_assets_is_served(self):
        names = sorted(p.name for p in ASSETS.iterdir() if p.is_file() and serve.ASSET_NAME.fullmatch(p.name))
        for expected in ("app.js", "style.css", "chat.js", "chat.css", "ui.js", "ui.css", "navigator.js", "navigator.css",
                         "slides.js", "slides.css", "cheatsheet.js", "cheatsheet.css", "notes.js", "notes.css", "material.js"):
            self.assertIn(expected, names)
        for name in names:
            st, body, ctype = self.get(f"/assets/{name}")
            self.assertEqual(st, 200, name)
            self.assertEqual(ctype, "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8", name)
            self.assertEqual(body, (ASSETS / name).read_bytes(), name)

    def test_nothing_else_is_served(self):
        for path in ("/assets/app.html", "/assets/vendor/katex/katex.min.js", "/assets/chat-workspace", "/assets/chat-workspace/CLAUDE.md"):
            self.assertEqual(self.get(path)[0], 404, path)


@unittest.skipUnless(NODE, "node absent")
class TestJsFiles(unittest.TestCase):
    def test_node_check_every_asset(self):
        for path in sorted(ASSETS.glob("*.js")):
            res = node("--check", str(path))
            self.assertEqual(res.returncode, 0, f"{path.name}: {res.stderr}")


UI_NODE = r"""
const assert = require("assert");
const ui = require(process.argv[1]);

// ---- placeMenu : borné au viewport, rabattu de l'autre côté du pointeur
assert.deepStrictEqual(ui.placeMenu(10, 10, 200, 100, 1000, 800), { left: 10, top: 10, maxHeight: null });
assert.deepStrictEqual(ui.placeMenu(950, 10, 200, 100, 1000, 800), { left: 750, top: 10, maxHeight: null });
assert.deepStrictEqual(ui.placeMenu(10, 780, 200, 100, 1000, 800), { left: 10, top: 680, maxHeight: null });
// coin bas droit : rabattu de l'autre côté du pointeur, puis borné à 8 px des bords
assert.deepStrictEqual(ui.placeMenu(995, 795, 200, 100, 1000, 800), { left: 792, top: 692, maxHeight: null });
assert.deepStrictEqual(ui.placeMenu(-50, -50, 200, 100, 1000, 800), { left: 8, top: 8, maxHeight: null });
assert.deepStrictEqual(ui.placeMenu(5, 5, 300, 2000, 200, 600), { left: 8, top: 8, maxHeight: 584 });
// jamais hors de [margin, vw - w - margin] quand ça tient
for (const [x, y] of [[0, 0], [1, 799], [999, 1], [500, 500], [1000, 800]]) {
  const p = ui.placeMenu(x, y, 220, 180, 1000, 800);
  assert.ok(p.left >= 8 && p.left + 220 <= 1000 - 8, `x=${x} left=${p.left}`);
  assert.ok(p.top >= 8 && p.top + 180 <= 800 - 8, `y=${y} top=${p.top}`);
}

// ---- mergeItems : ordre des fournisseurs, séparateurs entre groupes, items invalides ignorés
const A = { label: "A", onSelect() {} }, B = { label: "B" }, C = { label: "C", danger: true };
assert.deepStrictEqual(ui.mergeItems([[A], [B, C]]), [A, { separator: true }, B, C]);
assert.deepStrictEqual(ui.mergeItems([null, [], undefined, [A], [{ label: "" }, 3, null, "x"], [B]]), [A, { separator: true }, B]);
assert.deepStrictEqual(ui.mergeItems([[{ separator: true }, A, { separator: true }, { separator: true }, B, { separator: true }]]), [A, { separator: true }, B]);
assert.deepStrictEqual(ui.mergeItems([[{ separator: true }]]), []);
assert.deepStrictEqual(ui.mergeItems("n'importe quoi"), []);
assert.deepStrictEqual(ui.mergeItems([]), []);

// ---- decideMenu : menu natif conservé sauf cas précis
const copy = { label: "Copy", onSelect() {} };
const F = { label: "Delete…", force: true, danger: true };
const d = (o) => ui.decideMenu({ copyItem: copy, ...o });
// champ de saisie : toujours natif, même avec sélection et item forcé
assert.deepStrictEqual(d({ isField: true, selection: "abc", groups: [[A, F]] }), { show: false, items: [] });
// aucun item : natif, même avec une sélection
assert.deepStrictEqual(d({ selection: "abc", groups: [] }), { show: false, items: [] });
assert.deepStrictEqual(d({ selection: "abc", groups: [null, []] }), { show: false, items: [] });
assert.deepStrictEqual(d({ selection: "abc", groups: [[{ separator: true }]] }), { show: false, items: [] });
// items mais ni sélection ni force : natif
assert.deepStrictEqual(d({ selection: "", groups: [[A]] }), { show: false, items: [] });
assert.deepStrictEqual(d({ selection: "  \n ", groups: [[A]] }), { show: false, items: [] });
// sélection non vide : items + séparateur + Copy
assert.deepStrictEqual(d({ selection: "abc", groups: [[A]] }), { show: true, items: [A, { separator: true }, copy] });
assert.deepStrictEqual(d({ selection: "abc", groups: [[A], [B]] }), { show: true, items: [A, { separator: true }, B, { separator: true }, copy] });
// item forcé sans sélection : menu sans Copy
assert.deepStrictEqual(d({ selection: "", groups: [[F]] }), { show: true, items: [F] });
// item forcé avec sélection : Copy en plus
assert.deepStrictEqual(d({ selection: "x", groups: [[F]] }), { show: true, items: [F, { separator: true }, copy] });
// sans copyItem fourni : pas de Copy
assert.deepStrictEqual(ui.decideMenu({ selection: "x", groups: [[A]] }), { show: true, items: [A] });
process.stdout.write("ok");
"""


@unittest.skipUnless(NODE, "node absent")
class TestUiPure(unittest.TestCase):
    def test_pure_functions(self):
        res = node("-e", UI_NODE, str(ASSETS / "ui.js"))
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_loading_without_dom_is_harmless(self):
        """ui.js se charge sous node (pas de window) sans effet de bord ni exception."""
        res = node("-e", "const m = require(process.argv[1]); process.stdout.write(Object.keys(m).sort().join());", str(ASSETS / "ui.js"))
        self.assertEqual((res.returncode, res.stdout), (0, "clamp,decideMenu,mergeItems,placeMenu,tidyItems"), res.stderr)


APP_NODE = r"""
const assert = require("assert");
const app = require(process.argv[1]);
const { CQ } = app;
// CQ.nav : posé avant le routage, sans accès à NAV tant que rien n'est chargé
assert.deepStrictEqual(Object.keys(CQ.nav).sort(), ["cheatsheetUrl", "courseOfQuiz", "courseUrl", "findCourse", "get", "go", "partUrl",
  "quizUrl", "reload", "reroute", "setCur", "setNotesCount", "themesUrl"]);
assert.strictEqual(CQ.nav.get(), null);
assert.strictEqual(CQ.nav.findCourse("ma1-x"), null);
assert.strictEqual(CQ.nav.courseOfQuiz("q"), null);
assert.strictEqual(CQ.nav.courseUrl("a b"), "/c/a%20b");
assert.strictEqual(CQ.nav.themesUrl("s", "t"), "/c/s/themes/t");
assert.strictEqual(CQ.nav.themesUrl("s"), "/c/s/themes");
assert.strictEqual(CQ.nav.cheatsheetUrl("s"), "/c/s/cheatsheet");
assert.strictEqual(CQ.nav.quizUrl("id@x"), "/q/id%40x");
assert.strictEqual(CQ.nav.partUrl("q1", "deep", { retake: true }), "/q/q1/deep?retake");
assert.strictEqual(CQ.nav.partUrl("q1", "core"), "/q/q1/concept");
// CQ.h : aides ajoutées pour les modules
for (const k of ["partUrl", "courseUrl", "ptsLabel", "shortTitle", "rubricOf", "isAnswered", "el", "api", "md", "mdEl", "toast"]) {
  assert.strictEqual(typeof CQ.h[k], "function", k);
}
assert.strictEqual(CQ.h.ptsLabel(1), "1 pt");
assert.strictEqual(CQ.h.ptsLabel(2.5), "2.5 pts");
assert.strictEqual(CQ.h.courseUrl("x"), "/c/x");
assert.strictEqual(CQ.h.shortTitle("Corporate Strategy — Week 4: Competitive Strategy"), "Competitive Strategy");
assert.deepStrictEqual(CQ.h.rubricOf({ type: "open", answer: { rubric: [{ id: "r1" }] } }), [{ id: "r1" }]);
assert.deepStrictEqual(CQ.h.rubricOf({ type: "tf", answer: { justify: { rubric: [{ id: "r2" }] } } }), [{ id: "r2" }]);
assert.deepStrictEqual(CQ.h.rubricOf({ type: "single" }), []);
// answeredIds (pur) : base du payload de take:update
const qs = [{ id: "A1", type: "single" }, { id: "A2", type: "multi" }, { id: "A3", type: "tf" }, { id: "A4", type: "numeric" },
  { id: "A5", type: "open" }, { id: "A6", type: "open" }];
const answers = { A1: { choice: "a" }, A2: { choices: [] }, A3: { value: false }, A4: { raw: "  " }, A5: { text: "x" }, ZZ: { choice: "a" } };
assert.deepStrictEqual([...app.answeredIds(qs, answers)], ["A1", "A3", "A5"]);
assert.deepStrictEqual([...app.answeredIds(qs, null)], []);
assert.deepStrictEqual([...app.answeredIds(null, answers)], []);
// émission d'événements : un handler en erreur n'arrête pas les autres (contrat existant, requis par take:update)
const seen = [];
const quiet = console.error; console.error = () => {};
CQ.on("take:update", () => { throw new Error("boom"); }).on("take:update", (p) => seen.push(p.part));
CQ.emit("take:update", { part: "core" });
console.error = quiet;
assert.deepStrictEqual(seen, ["core"]);
process.stdout.write("ok");
"""

APP_SRC = (ASSETS / "app.js").read_text(encoding="utf-8")


@unittest.skipUnless(NODE, "node absent")
class TestAppHooks(unittest.TestCase):
    def test_node_api(self):
        res = node("-e", APP_NODE, str(ASSETS / "app.js"))
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_structure_hooks_are_in_place(self):
        """Contrôles de texte sur app.js (le comportement réel est vérifié dans le navigateur, cf. schema.md)."""
        for needle in ('class: `page take part-${k} has-qnav`', 'class: "page attempt has-qnav"',
                       'el("div", { class: "qlayout" }, el("div", { class: "qmain" }',
                       'el("aside", { class: "qnav", id: "qnav", "aria-label": "Quiz navigation" })',
                       'CQ.emit("take:update", { quiz, part: k, questions, answered, draft })',
                       'CQ.emit("results:update", { attempt: st.data.attempt, quiz, questions, job: st.job })',
                       '"data-quiz-id": q.id', "notesCount(c)", "CQ.notes.open({ slug: c.slug })", "setCur(cur)"):
            self.assertIn(needle, APP_SRC)
        self.assertEqual(APP_SRC.count('"data-quiz-id": q.id'), 2)             # billet .tk et .qitem
        self.assertEqual(APP_SRC.count("notify();"), 4)                         # initial, refreshCard, apply, launch


if __name__ == "__main__":
    unittest.main()
