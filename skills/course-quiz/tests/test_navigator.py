"""Navigateur de questions (demande 8) : assets branchés, fonctions pures sous node (navState…), pas de collision de noms
globaux avec app.js / ui.js, chargement sans DOM, garde-fous CSS (repli, tiroir de chat).

    python3 -m unittest discover -s tests -p 'test_navigator.py'

Le comportement dans le navigateur (pastilles, défilement, mise à jour en direct, repli) est vérifié à la main et par
l'essai de bout en bout sur le bac à sable (schema.md, « Navigateur de questions »).
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
ASSETS = SKILL / "assets"
NODE = shutil.which("node")


def node(*args):
    return subprocess.run([NODE, *args], capture_output=True, text=True, timeout=60)


class TestNavigatorAssets(unittest.TestCase):
    def test_files_exist_and_are_loaded_by_the_shell(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        self.assertIn('<link rel="stylesheet" href="/assets/navigator.css">', html)
        self.assertIn('<script defer src="/assets/navigator.js"></script>', html)
        scripts = re.findall(r'<script defer src="/assets/([^"]+)"', html)
        self.assertLess(scripts.index("app.js"), scripts.index("navigator.js"))      # navigator.js lit window.CQ
        for name in ("navigator.js", "navigator.css"):
            self.assertTrue((ASSETS / name).is_file(), name)

    def test_the_foundation_stub_was_replaced(self):
        js = (ASSETS / "navigator.js").read_text(encoding="utf-8")
        for needle in ("function navState", 'CQ.on("take:update"', 'CQ.on("results:update"', "IntersectionObserver", "module.exports"):
            self.assertIn(needle, js)
        css = (ASSETS / "navigator.css").read_text(encoding="utf-8")
        self.assertIn(".qn-pill", css)

    def test_whole_file_is_one_iife(self):
        """app.js et chat.js déclarent des const globales (el, fmt, tone…) : navigator.js n'en déclare aucune (tout est dans
        une IIFE, comme ui.js), sinon la page entière casse (« already declared »). Voir aussi le test vm plus bas."""
        lines = [ln for ln in (ASSETS / "navigator.js").read_text(encoding="utf-8").splitlines() if ln.strip()]
        code = [ln for ln in lines if not ln.startswith(("/*", "   ", " */", "//"))]
        self.assertEqual(code[0], '"use strict";')
        self.assertEqual(code[1], "(() => {")
        self.assertEqual(code[-1], "})();")


class TestNavigatorCss(unittest.TestCase):
    CSS = (ASSETS / "navigator.css").read_text(encoding="utf-8")

    def test_chat_open_hides_the_column_at_every_width(self):
        """Sous 1100 px la colonne est réaffichée en bandeau (spécificité 0,3,0) : la règle du tiroir de chat ouvert doit
        être plus spécifique que celle de chat.css (0,2,1) et que ce bandeau, sinon elle recouvre le chat."""
        self.assertIn("body.chat-open .qlayout > .qnav { display: none; }", self.CSS)

    def test_narrow_banner_is_inside_the_1100_media_query(self):
        m = re.search(r"@media \(max-width: 1100px\) \{(.*?)\n\}\n", self.CSS, re.S)
        self.assertIsNotNone(m)
        block = m.group(1)
        self.assertIn(".qlayout > .qnav:not(:empty) { display: block;", block)
        self.assertIn("position: sticky", block)
        self.assertIn(".qn.open .qn-body { display: block; }", block)
        self.assertIn(".qn-toggle { display: inline-flex;", block)

    def test_toggle_is_hidden_on_the_desktop_column(self):
        self.assertRegex(self.CSS, r"\n\.qn-toggle \{ display: none;")

    def test_reduced_motion_and_print(self):
        self.assertRegex(self.CSS, r"@media \(prefers-reduced-motion: reduce\) \{[^@]*\.qn-pill\.live::after \{ animation: none; \}")
        self.assertRegex(self.CSS, r"@media print \{\s*\.qnav \{ display: none !important; \}")

    def test_every_tone_has_a_color(self):
        for tone in ("todo", "answered", "full", "partial", "zero", "pending"):
            self.assertIn(f'.qn [data-tone="{tone}"]', self.CSS, tone)
        self.assertIn('.qn-pill[data-tone="none"] { border-style: dashed; }', self.CSS)       # sans réponse : contour tireté
        self.assertIn('.qn-pill[aria-current="location"]', self.CSS)

    def test_white_on_the_partial_pill_keeps_aa_contrast_in_light_theme(self):
        """Le blanc de la pastille ambre (clair) n'avait que 4,37:1 avec 90 % d'ambre, 3,64 sans mélange : WCAG AA = 4,5:1."""
        style = (ASSETS / "style.css").read_text(encoding="utf-8")
        root = style[:style.index("@media (prefers-color-scheme: dark)")]
        def color(name):
            h = re.search(rf"--{name}:\s*#([0-9a-fA-F]{{3,6}})\b", root).group(1)
            return "#" + ("".join(c * 2 for c in h) if len(h) == 3 else h)

        amber, on_ink = color("amber"), color("on-ink")
        base = self.CSS[:self.CSS.index("@media (prefers-color-scheme: dark)", self.CSS.index('data-tone="partial"'))]
        pct = int(re.search(r'\[data-tone="partial"\] \{ --tc: color-mix\(in srgb, var\(--mid\) (\d+)%, #000\)', base).group(1))

        def lum(hexcolor):
            chans = [int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in chans]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        mixed = "#" + "".join(f"{round(int(amber[i:i + 2], 16) * pct / 100):02x}" for i in (1, 3, 5))
        hi, lo = sorted((lum(on_ink), lum(mixed)), reverse=True)
        self.assertGreaterEqual((hi + 0.05) / (lo + 0.05), 4.5, f"{pct} % d'ambre {amber} → {mixed}")

    def test_narrow_layout_stretches_the_main_column(self):
        """style.css pose `align-items: start` sur la grille ; la colonne du bandeau (≤ 1100 px) ne l'avait pas réinitialisé : .qmain devenait
        « shrink-to-fit », prenait la largeur du plus long élément insécable (pastille de slides, tableau, formule) et débordait à
        droite de l'écran, sous le tiroir de chat. En colonne, `stretch` borne .qmain à la largeur disponible."""
        block = re.search(r"@media \(max-width: 1100px\) \{(.*?)\n\}\n", self.CSS, re.S).group(1)
        rule = re.search(r"\.qlayout:has\(> \.qnav:not\(:empty\)\) \{([^}]*)\}", block).group(1)
        self.assertIn("flex-direction: column", rule)
        self.assertIn("align-items: stretch", rule)
        self.assertRegex(block, r"scroll-padding-top: \d+px")      # le bandeau collant ne cache pas l'élément qui prend le focus

    def test_pulse_does_not_fade_the_pill_itself(self):
        """Avant : opacity 1 → .45 sur la pastille, donc son contour et son chiffre passaient sous le contraste minimal ; maintenant un halo
        (pseudo-élément) pulse et la pastille garde une opacité de 1."""
        self.assertRegex(self.CSS, r"\.qn-pill\.live::after \{[^}]*animation: qn-halo")
        self.assertRegex(self.CSS, r"@keyframes qn-halo \{ 50% \{ opacity: \.65; \} \}")
        self.assertNotRegex(self.CSS, r"@keyframes qn-pulse")
        self.assertNotRegex(self.CSS, r"\.qn-pill\.live \{[^}]*animation:")

    def test_secondary_text_keeps_aa_contrast_on_both_surfaces(self):
        """Le gris secondaire clair (#7c7568) n'avait que 4,19:1 sur le papier et 3,91:1 sur les fonds `soft` : WCAG AA = 4,5:1 (texte < 18 px).
        Tous les `--mut` doivent passer, en clair comme en sombre, sur --paper, --card et --soft."""
        style = (ASSETS / "style.css").read_text(encoding="utf-8")
        light = style[:style.index("@media (prefers-color-scheme: dark)")]
        dark = style[style.index("@media (prefers-color-scheme: dark)"):]

        def var(block, name):
            return "#" + re.search(rf"--{name}:\s*#([0-9a-fA-F]{{6}})\b", block).group(1)

        def lum(h):
            lin = [(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4) for c in (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        def ratio(a, b):
            hi, lo = sorted((lum(a), lum(b)), reverse=True)
            return (hi + 0.05) / (lo + 0.05)

        for name, block in (("clair", light), ("sombre", dark)):
            for surface in ("paper", "card", "soft"):
                self.assertGreaterEqual(ratio(var(block, "mut"), var(block, surface)), 4.5, f"--mut sur --{surface} ({name})")
        # les titres de section de la barre de questions utilisent --mut (ils étaient en --faint, 2,2:1)
        self.assertRegex(self.CSS, r"\.qn-title[^{]*\{[^}]*color: var\(--mut\)")
        self.assertRegex(self.CSS, r"\.qn-h3[^{]*\{[^}]*color: var\(--mut\)")

    def test_colors_come_from_the_house_variables(self):
        for var in ("--good", "--mid", "--bad", "--pending", "--core", "--deep"):
            self.assertIn(f"var({var})", self.CSS, var)
        self.assertNotRegex(self.CSS, r"#[0-9a-fA-F]{3,6}\b(?!\))", "couleur en dur hors #000 du color-mix")


NAV_NODE = r"""
const assert = require("assert");
const nav = require(process.argv[1]);
const app = require(process.argv[2]);
const { navState, navSummary, navLegend, reviewItems, sourceOf, shortHeading, pickCurrent, navSignature, answeredIn, jobActive, openSlidesOr } = nav;
assert.deepStrictEqual(Object.keys(nav).sort(), ["answeredIn", "jobActive", "navLegend", "navSignature", "navState", "navSummary",
  "openSlidesOr", "pickCurrent", "reviewItems", "shortHeading", "sourceOf"]);

const Q = (id, type, points, extra = {}) => ({ id, type, points, part: id[0] === "B" ? "deep" : "core", ...extra });
const tones = (pills) => pills.map((p) => p.tone);

// ---- parité de la copie locale de isAnswered avec app.js
const answers = [undefined, null, {}, { choice: "a" }, { choice: "" }, { choices: [] }, { choices: ["a"] }, { value: true }, { value: false },
  { value: "true" }, { raw: " " }, { raw: "3" }, { raw: 0 }, { text: "  " }, { text: "x" }];
for (const type of ["single", "multi", "tf", "numeric", "open", "weird"]) {
  for (const a of answers) assert.strictEqual(answeredIn({ type }, a), app.isAnswered({ type }, a), `${type} ${JSON.stringify(a)}`);
}

// ---- mode take
{
  const qs = [Q("A1", "single", 1), Q("A2", "multi", 2), Q("A3", "open", 3), Q("B1", "tf", 1), Q("B2", "open", 4)];
  const p = navState("take", qs, { answered: new Set(["A1", "B2"]), draft: { hints: { A2: 2, B1: 1 } } });
  assert.deepStrictEqual(tones(p), ["answered", "todo", "todo", "todo", "answered"]);
  assert.deepStrictEqual(p.map((x) => x.n), [1, 2, 3, 1, 2]);                     // rang dans la partie
  assert.deepStrictEqual(p.map((x) => x.glyph), ["✓", "○", "○", "○", "✓"]);
  assert.deepStrictEqual(p.map((x) => x.hints), [0, 2, 0, 1, 0]);
  assert.deepStrictEqual(p.map((x) => x.part), ["core", "core", "core", "deep", "deep"]);
  assert.strictEqual(p[0].label, "A1 — answered");
  assert.strictEqual(p[1].label, "A2 — not answered — 2 hints used");
  assert.strictEqual(p[3].label, "B1 — not answered — 1 hint used");
  assert.ok(p.every((x) => x.source === null && !x.live && !x.now));
  assert.deepStrictEqual(navSummary("take", p), { main: "2 / 5 answered", sub: "", answered: 2, total: 5, left: 3 });
  // sans Set : calculé depuis draft.answers ; tableau accepté ; rien du tout = tout à faire
  const q1 = [Q("A1", "open", 1), Q("A2", "tf", 1)];
  assert.deepStrictEqual(tones(navState("take", q1, { draft: { answers: { A1: { text: "x" }, A2: { value: false } } } })), ["answered", "answered"]);
  assert.deepStrictEqual(tones(navState("take", q1, { draft: { answers: { A1: { text: " " } } } })), ["todo", "todo"]);
  assert.deepStrictEqual(tones(navState("take", q1, { answered: ["A2"] })), ["todo", "answered"]);
  assert.deepStrictEqual(tones(navState("take", q1)), ["todo", "todo"]);
  assert.deepStrictEqual(navState("take", [], {}), []);
  assert.deepStrictEqual(navState("take", null, {}), []);
  assert.deepStrictEqual(navSummary("take", []), { main: "0 / 0 answered", sub: "", answered: 0, total: 0, left: 0 });
  // un quiz à une seule question
  const one = navState("take", [Q("A1", "single", 1)], { answered: new Set() });
  assert.deepStrictEqual([one.length, one[0].n, one[0].tone], [1, 1, "todo"]);
  assert.strictEqual(navSummary("take", one).main, "0 / 1 answered");
  // hints bizarres ignorés
  assert.deepStrictEqual(navState("take", q1, { answered: new Set(), draft: { hints: { A1: "x", A2: -3 } } }).map((x) => x.hints), [0, 0]);
  // … y compris non entiers : la carte (résultat / formulaire) n'affiche un 💡 que pour un entier > 0, la pastille doit dire pareil
  assert.deepStrictEqual(navState("take", q1, { answered: new Set(), draft: { hints: { A1: 1.5, A2: Infinity } } }).map((x) => [x.hints, x.label]),
    [[0, "A1 — not answered"], [0, "A2 — not answered"]]);
  assert.deepStrictEqual(navState("results", q1, { attempt: { answers: {}, grading: {}, hints: { A1: 0.5, A2: 2 } } }).map((x) => x.hints), [0, 2]);
}

// ---- mode results : un cas de chaque teinte
const att = (grading, answersMap, extra = {}) => ({ attempt_id: "q@1", answers: answersMap, grading, ...extra });
const g = (score, max, pending = 0) => ({ result: { score, max, pending } });
{
  const qs = [
    Q("A1", "single", 2, { source_ref: { heading: "Five Forces › Buyers", pages: "p10–11" } }),    // plein
    Q("A2", "open", 3, { source_ref: { heading: "Five Forces › Buyers", pages: "p10–11" } }),      // partiel décimal
    Q("A3", "single", 1),                                                                           // zéro, répondu
    Q("A4", "open", 4, { source_ref: { heading: ["Moments", "Covariance"], pages: "p10, p11" } }),  // en attente
    Q("A5", "numeric", 1, { source_ref: { heading: "Notation and definitions" } }),                 // sans réponse
    Q("B1", "tf", 3),                                                                               // vérité + justification en attente
    Q("B2", "open", 5),                                                                             // pas d'entrée de correction du tout
  ];
  const a = att({ A1: g(2, 2), A2: g(1.5, 3), A3: g(0, 1), A4: g(0, 4, 4), A5: g(0, 1), B1: g(1, 3, 2) },
    { A1: { choice: "a" }, A2: { text: "x" }, A3: { choice: "b" }, A4: { text: "y" }, B1: { value: true, text: "z" } });
  const p = navState("results", qs, { attempt: a, job: null });
  assert.deepStrictEqual(tones(p), ["full", "partial", "zero", "pending", "none", "pending", "none"]);
  assert.deepStrictEqual(p.map((x) => x.glyph), ["✓", "½", "✗", "…", "—", "…", "—"]);
  assert.deepStrictEqual(p.map((x) => x.n), [1, 2, 3, 4, 5, 1, 2]);
  assert.strictEqual(p[0].label, "A1 — 2 / 2 pts — Five Forces › Buyers (p10–11)");
  assert.strictEqual(p[1].label, "A2 — 1.5 / 3 pts — Five Forces › Buyers (p10–11)");              // jamais 1.4999
  assert.strictEqual(p[2].label, "A3 — 0 / 1 pt");                                                  // sans source_ref
  assert.strictEqual(p[3].label, "A4 — awaiting grading (4 pts) — Moments; Covariance (p10, p11)");
  assert.strictEqual(p[4].label, "A5 — no answer (0 / 1 pt) — Notation and definitions");
  assert.strictEqual(p[5].label, "B1 — 1 / 3 pts so far, 2 pts pending");
  assert.strictEqual(p[6].label, "B2 — no answer (0 / 5 pts)");                                     // grading[qid] absent : {0, q.points}
  assert.strictEqual(p[6].max, 5);
  assert.strictEqual(p[3].source.short, "Moments +1");
  assert.deepStrictEqual(p[1].source.headings, ["Five Forces › Buyers"]);
  assert.strictEqual(p[2].source, null);
  // en-tête : des notes manquent → « graded n / N » ; sinon points et pourcentage
  assert.deepStrictEqual(navSummary("results", p), { main: "graded 5 / 7", sub: "4.5 pts so far", score: 4.5, max: 19, graded: 5, total: 7, pending: 2 });
  const done = p.filter((x) => x.tone !== "pending");
  const s = navSummary("results", done);
  assert.deepStrictEqual([s.main, s.sub, s.pending], ["3.5 / 12 pts", "29.2%", 0]);
  assert.strictEqual(navSummary("results", [{ tone: "full", score: 12.5, max: 12.5 }]).sub, "100%");
  assert.strictEqual(navSummary("results", []).main, "0 / 0 pts");
  assert.strictEqual(navSummary("results", []).sub, "");
  assert.strictEqual(navSummary("results", [{ tone: "none", score: 0, max: 0 }]).sub, "");          // pas de division par zéro
  // légende : teintes présentes seulement, dans l'ordre
  assert.deepStrictEqual(navLegend(p).map((l) => l.text), ["1 full", "1 partial", "1 missed", "2 pending", "2 no answer"]);
  assert.deepStrictEqual(navLegend(navState("take", qs, { answered: new Set() })), []);
  // à revoir : tout sauf « full », dans l'ordre du quiz
  const rv = reviewItems(p);
  assert.deepStrictEqual(rv.map((r) => r.id), ["A2", "A3", "A4", "A5", "B1", "B2"]);
  assert.deepStrictEqual(rv.map((r) => r.points), ["1.5 / 3", "0 / 1", "pending", "no answer", "pending", "no answer"]);
  assert.deepStrictEqual(rv.map((r) => r.heading), ["Five Forces › Buyers", "", "Moments +1", "Notation and definitions", "", ""]);
  assert.deepStrictEqual(rv.map((r) => r.pages), ["p10–11", "", "p10, p11", "", "", ""]);
  assert.deepStrictEqual(reviewItems(done.filter((x) => x.tone === "full")), []);
}

// ---- les seuils sont ceux de resultCard (la pastille et la carte ne se contredisent jamais)
{
  const q = Q("A1", "open", 3);
  const t = (res, ans) => navState("results", [q], { attempt: att({ A1: { result: res } }, ans ? { A1: ans } : {}), job: null })[0].tone;
  assert.strictEqual(t({ score: 3, max: 3, pending: 0 }, { text: "x" }), "full");
  assert.strictEqual(t({ score: 2.9999, max: 3, pending: 0 }, { text: "x" }), "full");             // ratio >= 0.999
  assert.strictEqual(t({ score: 2.99, max: 3, pending: 0 }, { text: "x" }), "partial");
  assert.strictEqual(t({ score: 0.01, max: 3, pending: 0 }, { text: "x" }), "partial");
  assert.strictEqual(t({ score: 0, max: 3, pending: 0 }, { text: "x" }), "zero");
  assert.strictEqual(t({ score: 0, max: 3, pending: 0 }, { text: "  " }), "none");
  assert.strictEqual(t({ score: 0, max: 3, pending: 0 }, null), "none");
  assert.strictEqual(t({ score: 3, max: 3, pending: 0.5 }, { text: "x" }), "pending");              // l'attente prime sur le score
  assert.strictEqual(t({ score: 0, max: 3, pending: 3 }, null), "pending");
  assert.strictEqual(t({ score: 1, max: 0, pending: 0 }, { text: "x" }), "zero");                      // max 0 : ratio 0, comme resultCard (res-ko)
}

// ---- correction en cours : live / now seulement tant que le job est actif
{
  const qs = [Q("A1", "open", 2), Q("A2", "open", 2), Q("A3", "open", 2)];
  const a = att({ A1: g(1, 2), A2: g(0, 2, 2), A3: g(0, 2, 2) }, { A1: { text: "x" }, A2: { text: "x" }, A3: { text: "x" } });
  const live = (job) => navState("results", qs, { attempt: a, job }).map((p) => (p.now ? "now" : p.live ? "live" : p.tone));
  assert.deepStrictEqual(live({ state: "running", current: "A2" }), ["partial", "now", "live"]);
  assert.deepStrictEqual(live({ state: "queued", current: null }), ["partial", "live", "live"]);
  assert.deepStrictEqual(live({ state: "failed", current: "A2" }), ["partial", "pending", "pending"]);
  assert.deepStrictEqual(live({ state: "done", current: null }), ["partial", "pending", "pending"]);
  assert.deepStrictEqual(live(null), ["partial", "pending", "pending"]);
  assert.deepStrictEqual(live(undefined), ["partial", "pending", "pending"]);
  assert.ok(jobActive({ state: "queued" }) && jobActive({ state: "running" }) && !jobActive({ state: "failed" }) && !jobActive(null));
  // la teinte ne dépend pas du job (un job « running » ne rend pas violette une question déjà notée)
  assert.strictEqual(navState("results", qs, { attempt: a, job: { state: "running", current: "A1" } })[0].live, false);
}

// ---- indices (💡) dans la correction : attempt.hints
{
  const qs = [Q("A1", "single", 1), Q("A2", "single", 1)];
  const a = att({ A1: g(1, 1), A2: g(0, 1) }, { A1: { choice: "a" }, A2: { choice: "b" } }, { hints: { A2: 3 } });
  const p = navState("results", qs, { attempt: a });
  assert.deepStrictEqual(p.map((x) => x.hints), [0, 3]);
  assert.strictEqual(p[1].label, "A2 — 0 / 1 pt — 3 hints used");
}

// ---- source_ref : absent, texte, liste, chemins, pages à préfixe
{
  assert.strictEqual(sourceOf(undefined), null);
  assert.strictEqual(sourceOf(null), null);
  assert.strictEqual(sourceOf("texte"), null);
  assert.strictEqual(sourceOf({}), null);
  assert.strictEqual(sourceOf({ heading: "", pages: "" }), null);
  assert.deepStrictEqual(sourceOf({ pages: "p4" }), { headings: [], pages: "p4", text: "p4", short: "" });
  assert.strictEqual(sourceOf({ heading: "Moments" }).text, "Moments");
  assert.strictEqual(sourceOf({ heading: "A > B", pages: "intro p12–16" }).text, "A › B (intro p12–16)");   // « > » → « › »
  assert.strictEqual(sourceOf({ heading: "Gains ⁄ pertes" }).text, "Gains / pertes");                          // U+2044
  assert.deepStrictEqual(sourceOf({ heading: ["A", "B", "C"], pages: " p1,  p3 " }).headings, ["A", "B", "C"]);
  assert.strictEqual(sourceOf({ heading: ["A", "B", "C"], pages: " p1,  p3 " }).text, "A; B; C (p1, p3)");
  assert.strictEqual(sourceOf({ heading: ["A", "B", "C"] }).short, "A +2");
  assert.strictEqual(sourceOf({ heading: "x", pages: 12 }).pages, "12");
}

// ---- titres raccourcis : la feuille reste visible
{
  assert.strictEqual(shortHeading("Moments"), "Moments");
  assert.strictEqual(shortHeading(""), "");
  assert.strictEqual(shortHeading(undefined), "");
  const long = shortHeading("Corporate surplus vs. corporate discount › The challenge of corporate strategy");
  assert.ok(long.length <= 50 && long.endsWith("› The challenge of corporate strategy"), long);
  assert.strictEqual(shortHeading("Value innovation: Blue Ocean Strategy › The four steps"), "Value innovation: Blue Ocean… › The four steps");
  const noRoom = shortHeading("Parent › A leaf name that is itself extremely long and does not fit at all in the room we have");
  assert.ok(noRoom.length <= 50 && noRoom.startsWith("… › A leaf"), noRoom);
  assert.ok(shortHeading("x".repeat(200)).length <= 50);
  assert.ok(shortHeading("mot ".repeat(40)).endsWith("…"));
}

// ---- 60 questions : rangs, aucun doublon, performances raisonnables
{
  const qs = Array.from({ length: 60 }, (_, i) => Q(`A${i + 1}`, i % 2 ? "multi" : "single", 1));
  const answered = new Set(qs.filter((_, i) => i % 3 === 0).map((q) => q.id));
  const t0 = Date.now();
  const p = navState("take", qs, { answered });
  assert.deepStrictEqual([p.length, p[59].n, p[59].id], [60, 60, "A60"]);
  assert.strictEqual(navSummary("take", p).main, "20 / 60 answered");
  const grading = Object.fromEntries(qs.map((q, i) => [q.id, g(i % 4 === 0 ? 0 : 1, 1)]));
  const r = navState("results", qs, { attempt: att(grading, Object.fromEntries(qs.map((q) => [q.id, { choice: "a", choices: ["a"] }]))) });
  assert.strictEqual(r.filter((x) => x.tone === "zero").length, 15);
  assert.strictEqual(reviewItems(r).length, 15);
  assert.ok(Date.now() - t0 < 500);
}

// ---- question « actuelle » : la plus visible ; égalité → la première ; rien de visible → null
{
  const order = ["A1", "A2", "A3"];
  assert.strictEqual(pickCurrent(order, new Map([["A1", 100], ["A2", 300], ["A3", 50]])), "A2");
  assert.strictEqual(pickCurrent(order, new Map([["A1", 200], ["A2", 200]])), "A1");
  assert.strictEqual(pickCurrent(order, new Map([["A1", 0], ["A2", 0]])), null);
  assert.strictEqual(pickCurrent(order, new Map()), null);
  assert.strictEqual(pickCurrent(order, { A3: 10 }), "A3");
  assert.strictEqual(pickCurrent([], new Map([["A1", 5]])), null);
  assert.strictEqual(pickCurrent(order, new Map([["A2", NaN], ["A3", "12"]])), "A3");
}

// ---- charges utiles malformées : jamais d'exception (un take:update / results:update sans objet ne doit pas faire planter l'image suivante)
{
  const q = Q("A1", "single", 1);
  for (const mode of ["take", "results"]) {
    for (const data of [null, undefined, {}, { attempt: null }, { draft: null, answered: null }, { attempt: { grading: null, answers: null, hints: null } }]) {
      assert.strictEqual(navState(mode, [q], data).length, 1, `${mode} ${JSON.stringify(data)}`);
    }
    assert.deepStrictEqual(navState(mode, [null, undefined, 5, "x", q, [] ], {}).map((x) => x.id), ["A1"]);   // éléments non objets écartés
    assert.deepStrictEqual(navState(mode, undefined, undefined), []);
  }
  assert.doesNotThrow(() => navSignature("take", null, []));
  assert.doesNotThrow(() => navSignature("results", undefined, []));
}

// ---- « To review » : rien à montrer = false, null, undefined (directs ou par promesse), promesse rejetée, open qui lève → défilement jusqu'à la carte
(async () => {
  const run = async (open) => {
    let calls = 0, seen = null;
    const slides = { open: (o) => { seen = o; return open(o); } };
    const originalError = console.error;
    console.error = () => {};
    try { openSlidesOr(slides, { quiz: { id: "q" }, question: { id: "A1" }, attempt: { attempt_id: "q@1" } }, () => { calls++; }); }
    finally { console.error = originalError; }
    await new Promise((r) => setTimeout(r, 5));
    return [calls, seen && seen.attempt && seen.attempt.attempt_id];
  };
  const modal = { dialog: {}, close() {} };
  const results = {
    false: await run(() => false), null: await run(() => null), undefined: await run(() => undefined),
    promiseFalse: await run(() => Promise.resolve(false)), promiseNull: await run(() => Promise.resolve(null)),
    promiseUndefined: await run(() => Promise.resolve(undefined)), rejected: await run(() => Promise.reject(new Error("x"))),
    throws: await run(() => { throw new Error("boom"); }), modal: await run(() => modal), promiseModal: await run(() => Promise.resolve(modal)),
  };
  for (const [name, [calls]] of Object.entries(results)) assert.strictEqual(calls, name === "modal" || name === "promiseModal" ? 0 : 1, name);
  assert.strictEqual(results.modal[1], "q@1");                                         // l'appel transmet la tentative corrigée
})().catch((e) => { console.error(e); process.exit(1); });

// ---- empreinte de structure : change avec la partie, la tentative, la liste de questions, pas avec les réponses
{
  const qs = [Q("A1", "single", 1), Q("B1", "single", 1)];
  const p1 = navState("take", qs, { answered: new Set() });
  const p2 = navState("take", qs, { answered: new Set(["A1"]) });
  const base = navSignature("take", { quiz: { id: "q" }, part: "core" }, p1);
  assert.strictEqual(base, navSignature("take", { quiz: { id: "q" }, part: "core" }, p2));
  assert.notStrictEqual(base, navSignature("take", { quiz: { id: "q" }, part: "deep" }, p1));
  assert.notStrictEqual(base, navSignature("take", { quiz: { id: "z" }, part: "core" }, p1));
  assert.notStrictEqual(base, navSignature("take", { quiz: { id: "q" }, part: "core" }, p1.slice(0, 1)));
  assert.notStrictEqual(base, navSignature("results", { quiz: { id: "q" }, attempt: { attempt_id: "q@1" } }, p1));
  assert.notStrictEqual(navSignature("results", { quiz: { id: "q" }, attempt: { attempt_id: "q@1" } }, p1),
    navSignature("results", { quiz: { id: "q" }, attempt: { attempt_id: "q@2" } }, p1));
  assert.ok(typeof navSignature("take", {}, []) === "string");
}
process.stdout.write("ok");
"""

VM_NODE = r"""
// Les trois scripts partagent la portée globale d'une page : on les exécute comme des <script> classiques successifs
// dans UN contexte (une collision de const / function entre eux lèverait ici « already declared »), avec un DOM minimal.
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const dir = process.argv[1];
const errors = [];
const ctx = vm.createContext({ console: { error: (...a) => errors.push(a.join(" ")), log() {}, warn() {} },
  setTimeout, clearTimeout, setInterval, clearInterval, requestAnimationFrame: (f) => setTimeout(f, 0), cancelAnimationFrame: clearTimeout,
  performance, URLSearchParams, fetch: async () => { throw new Error("pas de réseau"); } });
const doc = { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, removeEventListener() {},
  body: { classList: { add() {}, remove() {}, contains: () => false }, append() {} }, createElement: () => ({}) };
Object.assign(ctx, { window: ctx, document: doc, location: { pathname: "/", search: "", hash: "" }, navigator: {},
  matchMedia: () => ({ matches: false, addEventListener() {}, addListener() {} }), addEventListener() {}, Node: class {}, Element: class {} });
for (const f of ["app.js", "ui.js", "navigator.js"]) {
  new vm.Script(fs.readFileSync(`${dir}/${f}`, "utf8"), { filename: f }).runInContext(ctx);
}
const CQ = ctx.window.CQ;
assert.ok(CQ && CQ.h && CQ.nav, "window.CQ");
assert.strictEqual(typeof CQ.h.courseHead, "function", "CQ.h.courseHead (en-tête de cours, utilisé par la page cheat sheet)");
for (const evt of ["take:update", "results:update", "hint:used", "page"]) assert.ok((CQ.handlers[evt] || []).length >= 1, evt);
// sans #qnav dans la page, les événements passent sans erreur ni rien dessiner
const qs = [{ id: "A1", type: "single", part: "core", points: 1 }];
CQ.emit("take:update", { quiz: { id: "q" }, part: "core", questions: qs, answered: new Set(), draft: { answers: {}, hints: {} } });
CQ.emit("results:update", { attempt: { attempt_id: "q@1", answers: {}, grading: {} }, quiz: { id: "q" }, questions: qs, job: null });
CQ.emit("results:update", { attempt: null, quiz: null, questions: null, job: null });
CQ.emit("hint:used", { quiz_id: "q", part: "core", qid: "A1" });
CQ.emit("page", { name: "course", ctx: {} });
assert.deepStrictEqual(errors, []);
// avec une colonne #qnav dans la page, une charge utile absente ou malformée ne lève pas non plus (dans le rendu différé
// par requestAnimationFrame, une exception serait restée sans capteur : CQ.emit ne l'attrape pas)
const aside = { replaceChildren() {}, hasAttribute: () => false, getAttribute: () => null, setAttribute() {}, removeAttribute() {} };
doc.getElementById = (id) => (id === "qnav" ? aside : null);
const pending = [];
process.on("uncaughtException", (e) => { pending.push(e); });
for (const bad of [undefined, null, 5, "x", [], { questions: null }, { questions: [null, undefined, 5] }]) {
  CQ.emit("take:update", bad);
  CQ.emit("results:update", bad);
}
new Promise((r) => setTimeout(r, 30)).then(() => { assert.deepStrictEqual(pending.map(String), []); assert.deepStrictEqual(errors, []); })
  .catch((e) => { console.error(e); process.exit(1); });
// l'IIFE ne laisse aucun nom de plus dans la portée globale de la page
for (const name of ["GLYPH", "navState", "navSummary", "state", "render", "build", "paint", "goTo", "teardown", "SEP", "THRESHOLDS", "setText", "cardOf"]) {
  assert.strictEqual(vm.runInContext(`typeof ${name}`, ctx), "undefined", name);
}
process.stdout.write("ok");
"""


@unittest.skipUnless(NODE, "node absent")
class TestNavigatorPure(unittest.TestCase):
    def test_pure_functions(self):
        res = node("-e", NAV_NODE, str(ASSETS / "navigator.js"), str(ASSETS / "app.js"))
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_loading_without_dom_is_harmless(self):
        res = node("-e", "const m = require(process.argv[1]); process.stdout.write(Object.keys(m).sort().join());", str(ASSETS / "navigator.js"))
        self.assertEqual((res.returncode, res.stdout),
                         (0, "answeredIn,jobActive,navLegend,navSignature,navState,navSummary,openSlidesOr,pickCurrent,reviewItems,shortHeading,sourceOf"), res.stderr)

    def test_no_name_collision_with_the_other_scripts_and_events_without_dom(self):
        res = node("-e", VM_NODE, str(ASSETS))
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_aside_is_before_the_content_in_the_dom_when_it_is_shown_above_it(self):
        """Sous 1100 px la colonne passe au-dessus du contenu (CSS) : sans changer l'ordre du DOM, Tab traversait tout le formulaire
        derrière le bandeau collant avant d'y arriver (6 arrêts sur 40 masqués). Le bandeau est donc placé AVANT .qmain à ce
        gabarit et APRÈS au-dessus, et le suit quand la fenêtre change de taille."""
        src = (ASSETS / "navigator.js").read_text(encoding="utf-8")
        self.assertIn("function placeAside(", src)
        self.assertIn('matchMedia("(max-width:1100px)")', src.replace(" ", ""))
        self.assertIn("placeAside(aside)", src)
        body = src[src.index("function placeAside("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("lay.insertBefore(aside, main)", body)               # ≤ 1100 px : avant .qmain
        self.assertIn("lay.insertBefore(aside, main.nextSibling)", body)   # au-dessus : après

    def test_node_check(self):
        res = node("--check", str(ASSETS / "navigator.js"))
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
