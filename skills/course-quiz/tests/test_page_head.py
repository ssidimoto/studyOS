"""En-têtes de page : flèche de retour discrète (icône seule), placée dans la marge à gauche du titre, onglets du cours
(Quizzes / Themes) et cheat sheet en icône de feuille.

Les fonctions d'app.js (back, titleRow, courseHead) sont exécutées sous node avec un faux DOM minimal et sérialisées en HTML ;
la mise en page (marge, grille, focus) ne se voit que dans un navigateur : le CSS est contrôlé par son texte.

    python3 -m unittest discover -s tests -p 'test_page_head.py'
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
ASSETS = SKILL / "assets"
APP_JS = ASSETS / "app.js"
NODE = shutil.which("node")
APP = APP_JS.read_text(encoding="utf-8")
CSS = (ASSETS / "style.css").read_text(encoding="utf-8")
CHAT_CSS = (ASSETS / "chat.css").read_text(encoding="utf-8")
CHEAT = (ASSETS / "cheatsheet.js").read_text(encoding="utf-8")


def run_node(script):
    return subprocess.run([NODE, "-e", script, str(APP_JS)], capture_output=True, text=True, timeout=60)


def css_block(selector_start, text=CSS):
    """Le texte de la première règle dont le sélecteur commence par `selector_start` (jusqu'à l'accolade fermante)."""
    i = text.index(selector_start)
    return text[i:text.index("}", i) + 1]


HARNESS = r"""
const assert = require("assert");
const app = require(process.argv[1]);
class FNode {}
class FText extends FNode { constructor(t) { super(); this.t = String(t); } }
class FEl extends FNode {
  constructor(tag) { super(); this.tag = tag; this.attrs = {}; this.childNodes = []; this.className = ""; this.innerHTML = null; }
  append(...kids) { for (const k of kids) this.childNodes.push(k instanceof FNode ? k : new FText(k)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener() {}
}
global.Node = FNode;
global.document = { createElement: (t) => new FEl(t), createTextNode: (t) => new FText(t) };
const cls = (n) => n.className.split(/\s+/).filter(Boolean);
const kids = (n) => n.childNodes.filter((k) => k instanceof FEl);
const textOf = (n) => (n instanceof FText ? n.t : n.childNodes.map(textOf).join(""));
const course = { slug: "ma1-x", name: "X <b>", semester: "Ma1", quizzes: [], mastery: {} };
"""

BACK_AND_TITLEROW = HARNESS + r"""
// ---- back() : une flèche seule ; le libellé n'est que l'infobulle et le nom accessible
const label = 'Theme: <i>"Risk"</i> & co';
const { back, titleRow } = app.CQ.h;                              // exposées aux modules (cheat sheet)
const a = back("/c/ma1-x", label);
assert.strictEqual(a.tag, "a");
assert.deepStrictEqual(cls(a), ["back"]);
assert.strictEqual(a.attrs.href, "/c/ma1-x");
assert.strictEqual(a.attrs["aria-label"], `Back to ${label}`);
assert.strictEqual(a.attrs.title, label);
assert.deepStrictEqual(a.childNodes, [], "aucun texte visible (ni « ← », ni libellé)");
assert.ok(/^<svg\b[^>]*aria-hidden="true"/.test(a.innerHTML) && a.innerHTML.endsWith("</svg>"), a.innerHTML);
assert.ok(!a.innerHTML.includes("Theme") && !a.innerHTML.includes("<i>"), "le libellé n'entre jamais dans le HTML de l'icône");
assert.strictEqual(typeof back, "function");
assert.strictEqual(typeof titleRow, "function");

// ---- titleRow() : la flèche d'abord dans le DOM, puis le sur-titre, puis le titre
const h1 = new FEl("h1"); h1.className = "t";
const over = new FEl("div"); over.className = "over";
let row = titleRow(a, h1, over);
assert.strictEqual(row.tag, "div");
assert.deepStrictEqual(cls(row), ["titlerow"]);
assert.deepStrictEqual(row.childNodes, [a, over, h1]);
row = titleRow(a, h1);                                       // sans sur-titre : pas de nœud vide
assert.deepStrictEqual(row.childNodes, [a, h1]);
"""

COURSE_HEAD = HARNESS + r"""
for (const tab of ["quiz", "themes", "cheatsheet", undefined]) {
  const head = app.courseHead(course, tab);
  assert.ok(Array.isArray(head) && head.every((n) => n instanceof FNode), "jamais de valeur vide");
  assert.deepStrictEqual(head.map((n) => cls(n)[0]), ["titlerow", "lede", "tabbar"], String(tab));
  const [row, , bar] = head;
  // flèche (première dans le DOM) + sur-titre + titre
  assert.deepStrictEqual(kids(row).map((n) => n.tag), ["a", "div", "h1"]);
  const [arrow, over, h1] = kids(row);
  assert.deepStrictEqual(cls(arrow), ["back"]);
  // la cheat sheet est une sous-page du cours : sa flèche revient à la page du cours, pas à l'accueil
  const [backLabel, backTitle, backHref] = tab === "cheatsheet" ? ["Back to X <b>", "X <b>", "/c/ma1-x"] : ["Back to Home", "Home", "/"];
  assert.strictEqual(arrow.attrs["aria-label"], backLabel, String(tab));
  assert.strictEqual(arrow.attrs.title, backTitle, String(tab));
  assert.strictEqual(arrow.attrs.href, backHref, String(tab));
  assert.deepStrictEqual(cls(over), ["over"]);
  assert.strictEqual(textOf(over), "Ma1 · course");
  assert.deepStrictEqual(cls(h1), ["t"]);
  assert.strictEqual(textOf(h1), "X <b>");
  // onglets : seulement Quizzes et Themes ; la feuille est une icône à droite
  assert.deepStrictEqual(kids(bar).map((n) => n.tag), ["nav", "a"]);
  const [nav, sheet] = kids(bar);
  assert.deepStrictEqual(cls(nav), ["pills"]);
  assert.strictEqual(nav.attrs["aria-label"], "Course sections");
  const tabs = kids(nav);
  assert.deepStrictEqual(tabs.map(textOf), ["Quizzes", "Themes"]);
  assert.deepStrictEqual(tabs.map((n) => n.attrs.href), ["/c/ma1-x", "/c/ma1-x/themes"]);
  const onTab = { quiz: 0, themes: 1 }[tab];
  tabs.forEach((n, i) => {
    assert.strictEqual(cls(n).includes("on"), i === onTab, `${tab} : onglet ${i}`);
    assert.strictEqual(n.attrs["aria-current"], i === onTab ? "page" : undefined);
  });
  // icône de la cheat sheet : nom accessible, même route, « active » seulement sur sa page
  assert.strictEqual(sheet.attrs.href, "/c/ma1-x/cheatsheet");
  assert.strictEqual(sheet.attrs.title, "Cheat sheet");
  assert.strictEqual(sheet.attrs["aria-label"], "Cheat sheet");
  assert.ok(cls(sheet).includes("sheet-ico"));
  assert.deepStrictEqual(sheet.childNodes, [], "icône seule : aucun texte");
  assert.ok(/^<svg\b[^>]*aria-hidden="true"/.test(sheet.innerHTML), sheet.innerHTML);
  assert.strictEqual(cls(sheet).includes("on"), tab === "cheatsheet");
  assert.strictEqual(sheet.attrs["aria-current"], tab === "cheatsheet" ? "page" : undefined);
}
"""


@unittest.skipUnless(NODE, "node absent")
class TestPageHeadRender(unittest.TestCase):
    def test_back_and_title_row(self):
        res = run_node(BACK_AND_TITLEROW + 'process.stdout.write("ok");')
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_course_head(self):
        res = run_node(COURSE_HEAD + 'process.stdout.write("ok");')
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)


class TestPageHeadSource(unittest.TestCase):
    """Ce que seul un navigateur montre (marge, grille, focus) et le câblage des autres pages."""

    def test_every_header_with_a_title_uses_the_title_row(self):
        # courseHead, quizHead et l'en-tête d'une tentative passent par titleRow ; la flèche n'est plus un nœud à part
        head = APP[APP.index("function courseHead("):]
        head = head[:head.index("\n}\n")]
        self.assertIn('titleRow(tab === "cheatsheet" ? back(courseUrl(c.slug), c.name) : back("/", "Home"), el("h1", { class: "t" }, c.name),', head)
        # la bannière « archivé » (bouton Restore) vient après : la flèche reste le premier élément focusable (les tests node
        # tournent sans index chargé, donc sans bannière : seul le texte source le garantit)
        self.assertLess(head.index('titleRow(tab === "cheatsheet"'), head.index('class: "blank"'))
        qh = APP[APP.index("function quizHead("):]
        self.assertIn("return [titleRow(backNode, el(\"h1\"", qh[:qh.index("\n}\n")])
        va = APP[APP.index("async function viewAttempt("):]
        self.assertIn("head: () => [titleRow(back(partUrl(", va[:va.index("\n}\n")])

    def test_old_text_back_link_is_gone(self):
        self.assertNotIn("`← ${label}`", APP)
        self.assertEqual(len(re.findall(r'class: "back"', APP)), 1, "un seul producteur de .back : back()")
        self.assertNotIn("← Home", CHEAT)
        self.assertNotIn('class: "back", href: "/" }, "←', CHEAT)

    def test_pages_without_a_title_keep_the_inline_arrow(self):
        """Erreur, « Page not found », cours introuvable : pas de titlerow, la flèche reste seule en tête de page."""
        self.assertIn('pageEl(back("/", "Home"), el("div", { class: "empty" }, "Page not found."))', APP)
        self.assertIn('pageEl(back("/", "Home"), el("div", { class: "empty error" }, `Error: ${err.message}`))', APP)
        self.assertIn('pageEl(back("/", "Home"), el("div", { class: "empty" }, `Course not found: "${slug}".`))', APP)
        self.assertIn('backLink("/", "Home"),\n      el("div", { class: "empty" }, `Course not found: "${slug}".`)', CHEAT)

    def test_quiz_part_tabs_are_untouched(self):
        """Concept / Deep dive : même nav.pills (refreshPills la retrouve en tête de la liste), hors de .tabbar."""
        qh = APP[APP.index("function quizHead("):]
        qh = qh[:qh.index("\n}\n")]
        self.assertIn('el("nav", { class: "pills", "aria-label": "Quiz parts" }, pill("core"), pill("deep"))];', qh)
        self.assertNotIn("tabbar", qh)
        self.assertIn('view.head(st.job).find((n) => n instanceof Element && n.matches("nav.pills"))', APP)
        self.assertIn(".pills { display: inline-flex; border: 1.5px solid var(--ink); border-radius: 999px; overflow: hidden; margin-bottom: 22px; }", CSS)
        self.assertIn(".tabbar .pills { margin-bottom: 0; }", CSS)

    def test_cheatsheet_page_uses_the_same_header(self):
        self.assertIn('compact(CQ.h.courseHead(c, "cheatsheet"))', CHEAT)
        fallback = CHEAT[CHEAT.index("function courseHeader("):CHEAT.index("async function viewSheet(")]
        self.assertIn("backLink(", fallback)
        self.assertIn("backLink(CQ.nav.courseUrl(c.slug), c.name)", fallback, "retour à la page du cours, pas à l'accueil")
        self.assertNotIn('"Cheat sheet")', fallback.replace('title: "Cheat sheet"', "").replace('"aria-label": "Cheat sheet"', ""),
                         "plus d'onglet « Cheat sheet » : seulement l'icône")
        self.assertIn('class: "sheet-ico on"', fallback)

    def test_back_css(self):
        back = css_block(".back {")
        for want in ("width: 30px", "height: 30px", "border-radius: 50%", "color: var(--faint)", "background: transparent", "border: 0"):
            self.assertIn(want, back)
        self.assertRegex(CSS, r"\.back:hover, \.back:focus-visible \{ color: var\(--ink\); background: var\(--soft\); \}")
        self.assertNotIn("outline: none", back)                        # l'anneau de focus global (:focus-visible) reste

    def test_title_row_css_margin_placement(self):
        # sans marge utilisable la flèche est en ligne ; large : dans la marge de 38 px, hors tiroir de chat
        self.assertRegex(CSS, r"@media \(min-width: 1101px\) \{\s*body:not\(\.chat-open\) \.titlerow \{[^}]*0 minmax\(0, 1fr\)")
        self.assertIn("margin: 14px 0 0 -38px", css_block("  body:not(.chat-open) .titlerow > .back {"))
        # chat ouvert : chat.css ramène le remplissage de .page à 22 px de 641 à 1240 px, la marge n'existe qu'au-delà
        self.assertRegex(CHAT_CSS, r"@media \(min-width: 641px\) and \(max-width: 1240px\) \{[^@]*body\.chat-open \.page \{ padding-left: 22px")
        self.assertRegex(CSS, r"@media \(min-width: 1241px\) \{\s*body\.chat-open \.titlerow \{")
        # la marge est un remplissage de .page (40 px) : au moins 38 px sinon la flèche sortirait de la page
        self.assertRegex(CSS, r"\.page \{[^}]*padding: 26px 40px 90px")
        # la marge basse du titre est portée par le bloc (espacement inchangé avec ce qui suit)
        self.assertIn(".titlerow > h1.t { grid-area: title; margin-bottom: 0; }", CSS)
        self.assertIn("margin-bottom: 12px", css_block(".titlerow {"))

    def test_tabbar_and_sheet_icon_css(self):
        bar = css_block(".tabbar {")
        self.assertIn("display: flex", bar)
        self.assertIn("justify-content: space-between", bar)
        ico = css_block(".sheet-ico {")
        for want in ("width: 38px", "height: 38px", "color: var(--mut)", "border: 1.5px solid var(--line)"):
            self.assertIn(want, ico)
        self.assertIn(".sheet-ico:hover, .sheet-ico:focus-visible { color: var(--ink); border-color: var(--ink); }", CSS)
        self.assertIn(".sheet-ico.on { background: var(--ink); border-color: var(--ink); color: var(--on-ink); }", CSS)
        self.assertRegex(CSS, r"@media \(prefers-reduced-motion: reduce\) \{ \.back, \.sheet-ico \{ transition: none; \} \}")
        self.assertRegex(CSS, r"@media print \{[^@]*\.tabbar")

    def test_no_hardcoded_color_and_no_mock_names(self):
        for sel in (".back {", ".back svg {", ".titlerow {", ".tabbar {", ".sheet-ico {", ".sheet-ico svg {", ".sheet-ico.on {"):
            block = css_block(sel)
            self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", sel)
        for text in (APP, CSS, CHEAT):
            self.assertNotRegex(text, r"\bmk-")


if __name__ == "__main__":
    unittest.main()
