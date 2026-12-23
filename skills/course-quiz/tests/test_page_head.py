"""En-têtes de page : flèche de retour discrète (icône seule), placée dans la marge à gauche du titre, onglets du cours
(Quizzes / Themes) et, à droite, la pastille jointe « Notes · Course material ».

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
NOTES = (ASSETS / "notes.js").read_text(encoding="utf-8")
NOTES_CSS = (ASSETS / "notes.css").read_text(encoding="utf-8")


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
  addEventListener(type, fn) { this.ls = this.ls || {}; this.ls[type] = fn; }
}
global.Node = FNode;
global.document = { createElement: (t) => new FEl(t), createTextNode: (t) => new FText(t) };
const cls = (n) => n.className.split(/\s+/).filter(Boolean);
const kids = (n) => n.childNodes.filter((k) => k instanceof FEl);
const textOf = (n) => (n instanceof FText ? n.t : n.childNodes.map(textOf).join(""));
const course = { slug: "ma1-x", name: "X <b>", semester: "Ma1", quizzes: [], mastery: {}, notes_count: 5 };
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
const calls = [];
app.CQ.notes = { open: (o) => calls.push(["notes", o]) };            // posés par notes.js et material.js (scripts chargés après app.js)
app.CQ.material = { open: (o) => calls.push(["material", o]) };
for (const tab of ["quiz", "themes", undefined]) {
  const head = app.courseHead(course, tab);
  assert.ok(Array.isArray(head) && head.every((n) => n instanceof FNode), "jamais de valeur vide");
  assert.deepStrictEqual(head.map((n) => cls(n)[0]), ["titlerow", "lede", "tabbar"], String(tab));
  const [row, , bar] = head;
  // flèche (première dans le DOM) + sur-titre + titre
  assert.deepStrictEqual(kids(row).map((n) => n.tag), ["a", "div", "h1"]);
  const [arrow, over, h1] = kids(row);
  assert.deepStrictEqual(cls(arrow), ["back"]);
  assert.strictEqual(arrow.attrs["aria-label"], "Back to Home");
  assert.strictEqual(arrow.attrs.title, "Home");
  assert.strictEqual(arrow.attrs.href, "/");
  assert.deepStrictEqual(cls(over), ["over"]);
  assert.strictEqual(textOf(over), "Ma1 · course");
  assert.deepStrictEqual(cls(h1), ["t"]);
  assert.strictEqual(textOf(h1), "X <b>");
  // à gauche : les deux vues (Quizzes, Themes) ; à droite : un second groupe joint
  assert.deepStrictEqual(kids(bar).map((n) => n.tag), ["nav", "nav"]);
  const [nav, front] = kids(bar);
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
  // Notes · Course material : même taille que les onglets, jamais « sélectionnés », sans lien (boutons)
  assert.deepStrictEqual(cls(front), ["pills", "pills-front"]);
  assert.strictEqual(front.attrs["aria-label"], "Notes and course material");
  const [notes, material] = kids(front);
  assert.deepStrictEqual([notes, material].map((n) => n.tag), ["a", "a"]);
  for (const n of [notes, material]) {
    assert.strictEqual(n.attrs.role, "button");
    assert.strictEqual(n.attrs.tabindex, "0");
    assert.strictEqual(n.attrs.href, undefined, "pas de lien : un bouton");
    assert.ok(!cls(n).includes("on") && n.attrs["aria-current"] === undefined);
  }
  assert.ok(cls(notes).includes("nt-tabnew"));
  assert.strictEqual(textOf(notes), "Notes5");                        // le nombre de notes (cheat sheet comprise) dans une pastille
  assert.strictEqual(kids(notes)[0].attrs["data-notes-count"], "ma1-x");
  assert.strictEqual(textOf(material), "Course material");
  assert.ok(!head.some((n) => /sheet-ico/.test(n.className)), "plus d'icône de feuille");
}
// un clic ouvre la fenêtre / le visualiseur ; Entrée aussi
const hb = app.courseHead(course, "quiz")[2];
const [nt, mt] = kids(kids(hb)[1]);
assert.ok(nt.attrs.title && mt.attrs.title);
const ev = (key) => ({ key, preventDefault() { this.stopped = true; } });
nt.ls.click(ev());
mt.ls.click(ev());
nt.ls.keydown(ev("Enter"));
mt.ls.keydown(ev(" "));
nt.ls.keydown(ev("a"));                                              // une autre touche ne fait rien
assert.deepStrictEqual(calls.slice(-4), [["notes", { slug: "ma1-x" }], ["material", { slug: "ma1-x" }], ["notes", { slug: "ma1-x" }], ["material", { slug: "ma1-x" }]]);
// notes.js / material.js absents (script en erreur) : la pastille n'apparaît pas, le reste de l'en-tête reste intact
delete app.CQ.notes; delete app.CQ.material;
const bare = app.courseHead(course, "quiz")[2];
assert.deepStrictEqual(kids(bare).map((n) => n.tag), ["nav"]);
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
        self.assertIn('titleRow(back("/", "Home"), el("h1", { class: "t" }, c.name),', head)
        # la bannière « archivé » (bouton Restore) vient après : la flèche reste le premier élément focusable (les tests node
        # tournent sans index chargé, donc sans bannière : seul le texte source le garantit)
        self.assertLess(head.index('titleRow(back("/", "Home")'), head.index('class: "blank"'))
        qh = APP[APP.index("function quizHead("):]
        self.assertIn("return [titleRow(backNode, el(\"h1\"", qh[:qh.index("\n}\n")])
        va = APP[APP.index("async function viewAttempt("):]
        self.assertIn("head: () => [titleRow(back(partUrl(", va[:va.index("\n}\n")])

    def test_old_text_back_link_is_gone(self):
        self.assertNotIn("`← ${label}`", APP)
        self.assertEqual(len(re.findall(r'class: "back"', APP)), 1, "un seul producteur de .back : back()")
        self.assertNotIn("← Home", CHEAT)
        self.assertNotIn("← Home", NOTES)

    def test_pages_without_a_title_keep_the_inline_arrow(self):
        """Erreur, « Page not found », cours introuvable : pas de titlerow, la flèche reste seule en tête de page."""
        self.assertIn('pageEl(back("/", "Home"), el("div", { class: "empty" }, "Page not found."))', APP)
        self.assertIn('pageEl(back("/", "Home"), el("div", { class: "empty error" }, `Error: ${err.message}`))', APP)
        self.assertIn('pageEl(back("/", "Home"), el("div", { class: "empty" }, `Course not found: "${slug}".`))', APP)

    def test_quiz_part_tabs_are_untouched(self):
        """Concept / Deep dive : même nav.pills (refreshPills la retrouve en tête de la liste), hors de .tabbar."""
        qh = APP[APP.index("function quizHead("):]
        qh = qh[:qh.index("\n}\n")]
        self.assertIn('el("nav", { class: "pills", "aria-label": "Quiz parts" }, pill("core"), pill("deep"))];', qh)
        self.assertNotIn("tabbar", qh)
        self.assertIn('view.head(st.job).find((n) => n instanceof Element && n.matches("nav.pills"))', APP)
        self.assertIn(".pills { display: inline-flex; border: 1.5px solid var(--ink); border-radius: 999px; overflow: hidden; margin-bottom: 22px; }", CSS)
        self.assertIn(".tabbar .pills { margin-bottom: 0; }", CSS)

    def test_course_head_has_no_sheet_icon_and_the_pill_is_wired(self):
        head = APP[APP.index("function courseHead("):]
        head = head[:head.index("\n}\n")]
        self.assertNotIn("sheet-ico", head)
        self.assertNotIn("SHEET", APP)
        self.assertIn('el("nav", { class: "pills pills-front", "aria-label": "Notes and course material" }', head)
        self.assertIn("CQ.notes.open({ slug: c.slug })", head)
        self.assertIn("CQ.material.open({ slug: c.slug })", head)
        self.assertIn('"data-notes-count": c.slug', head)
        # le repli /c/<slug>/cheatsheet n'est plus une page : retour à la page du cours (notes.js ouvre ensuite la fenêtre)
        fb = APP[APP.index("function viewCheatsheetFallback("):]
        self.assertIn("go(courseUrl(slug), { replace: true })", fb[:fb.index("\n}\n")])
        self.assertNotIn("courseHeader", CHEAT)
        self.assertNotIn("viewSheet(app", CHEAT)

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

    def test_tabbar_and_front_pill_css(self):
        bar = css_block(".tabbar {")
        self.assertIn("display: flex", bar)
        self.assertIn("justify-content: space-between", bar)
        self.assertNotIn("sheet-ico", CSS)
        # le second groupe : trait gris (le même jeton que « Archive course »), un séparateur gris, pas de segment plein
        self.assertIn(".pills.pills-front { border-color: var(--line); }", CSS)
        self.assertIn(".pills-front a + a { border-left: 1.5px solid var(--line); }", CSS)
        self.assertNotRegex(css_block(".pills.pills-front {"), r"background")
        self.assertRegex(CSS, r"@media print \{[^@]*\.tabbar")
        self.assertRegex(CSS, r"\.crs\.on > \.crs-row \{ background: color-mix\(in srgb, var\(--side-accent\) 15%, var\(--side\)\);")
        self.assertNotIn("inset 3px 0 0 var(--side-accent)", CSS)                  # plus de barre à gauche du cours courant

    def test_no_hardcoded_color_and_no_mock_names(self):
        for sel in (".back {", ".back svg {", ".titlerow {", ".tabbar {", ".pills.pills-front {"):
            block = css_block(sel)
            self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", sel)
        for text in (APP, CSS, CHEAT, NOTES, NOTES_CSS):
            self.assertNotRegex(text, r"\bmk-|\bnv-[abc]\b|--mk-")


if __name__ == "__main__":
    unittest.main()
