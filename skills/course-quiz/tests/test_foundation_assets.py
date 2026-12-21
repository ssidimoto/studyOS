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
MODULE_FILES = ("ui", "navigator", "slides", "cheatsheet")


def node(*args, stdin=None):
    return subprocess.run([NODE, *args], input=stdin, capture_output=True, text=True, timeout=60)


class TestShellPage(unittest.TestCase):
    def test_app_html_order(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        css = re.findall(r'<link rel="stylesheet" href="([^"]+)"', html)
        self.assertEqual(css, ["/vendor/katex/katex.min.css", "/assets/style.css", "/assets/chat.css", "/assets/ui.css",
                               "/assets/navigator.css", "/assets/slides.css", "/assets/cheatsheet.css"])
        scripts = re.findall(r'<script defer src="([^"]+)"', html)
        self.assertEqual(scripts, ["/vendor/katex/katex.min.js", "/assets/app.js", "/assets/ui.js", "/assets/chat.js",
                                   "/assets/navigator.js", "/assets/slides.js", "/assets/cheatsheet.js"])

    def test_every_referenced_asset_exists(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        for ref in re.findall(r'(?:href|src)="/assets/([^"]+)"', html):
            self.assertTrue((ASSETS / ref).is_file(), ref)
            self.assertRegex(ref, serve.ASSET_NAME.pattern)
        for name in MODULE_FILES:
            for ext in ("js", "css"):
                self.assertTrue((ASSETS / f"{name}.{ext}").is_file(), f"{name}.{ext}")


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
                         "slides.js", "slides.css", "cheatsheet.js", "cheatsheet.css"):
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


if __name__ == "__main__":
    unittest.main()
