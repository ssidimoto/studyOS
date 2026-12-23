"""Navigateur de questions (demande 8) : assets branchés, fonctions pures sous node (navState…), pas de collision de noms
globaux avec app.js / ui.js, chargement sans DOM, garde-fous CSS (repli, tiroir de chat).

    python3 -m unittest discover -s tests -p 'test_navigator.py'

Le pilote DOM (ligne de lecture, pin, « To review » qui défile) tourne sous node avec un faux DOM minimal (RUNTIME_NODE) ; le
rendu visuel (couleurs, mise en page, repli) est vérifié à la main et par l'essai de bout en bout sur le bac à sable
(schema.md, « Navigateur de questions »).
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
        for needle in ("function navState", 'CQ.on("take:update"', 'CQ.on("results:update"', "ResizeObserver", "requestAnimationFrame", "module.exports"):
            self.assertIn(needle, js)
        self.assertNotIn("IntersectionObserver", js)        # la question courante suit une ligne de lecture (défilement, taille), plus la hauteur visible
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
        self.assertNotIn('data-tone="none"', self.CSS)       # sans réponse = faux : plus de teinte « none » (ni contour tireté)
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

    def test_results_header_is_light_on_the_desktop_column_only(self):
        """Correction : « Questions » seul en en-tête (le score est déjà en grand dans la page). La règle à une colonne est dans
        @media (min-width: 1101px) : sinon `.qn-results .qn-head` (0,2,0) l'emporterait sur celle du bandeau (0,1,0) et le bouton de
        repli tomberait dans une colonne implicite. Sous 1100 px le bouton reste : une seule ligne (pas de ligne de score)."""
        m = re.search(r"@media \(min-width: 1101px\) \{[^@]*?\.qn-results \.qn-head \{([^}]*)\}", self.CSS)
        self.assertIsNotNone(m)
        self.assertIn("grid-template-columns: minmax(0, 1fr)", m.group(1))
        self.assertIn("padding: 12px 0 8px", m.group(1))
        block = re.search(r"@media \(max-width: 1100px\) \{(.*?)\n\}\n", self.CSS, re.S).group(1)
        self.assertIn(".qn-results .qn-toggle { grid-row: 1; }", block)
        self.assertNotRegex(self.CSS, r"\n\.qn-results \.qn-head \{")       # jamais hors du media query

    def test_review_list_shows_four_rows_and_scrolls(self):
        """« To review » : lignes de 60 px (titre sur 2 lignes, détail sur une), 4 lignes + 3 interstices visibles, le reste défile."""
        rule = re.search(r"\n\.qn-rlist \{([^}]*)\}", self.CSS).group(1)
        self.assertIn("--rv-h: 60px", rule)
        self.assertIn("max-height: calc(4 * var(--rv-h) + 3 * var(--rv-gap))", rule)
        self.assertIn("gap: var(--rv-gap)", rule)
        self.assertIn("--rv-gap: 2px", rule)
        for needle in ("overflow-y: auto", "overscroll-behavior: contain", "scrollbar-width: thin"):
            self.assertIn(needle, rule)
        self.assertRegex(self.CSS, r"\n\.qn-rv \{[^}]*height: var\(--rv-h\); box-sizing: border-box")
        self.assertRegex(self.CSS, r"\n\.qn-rh \{[^}]*-webkit-line-clamp: 2")
        self.assertRegex(self.CSS, r"\n\.qn-rp \{[^}]*white-space: nowrap; overflow: hidden; text-overflow: ellipsis")
        self.assertRegex(self.CSS, r"\n\.qn-rv:focus-visible \{ outline-offset: -2px; \}")      # la liste rogne un contour extérieur
        self.assertRegex(self.CSS, r"\n\.qn-cnt \{[^}]*border-radius: 999px[^}]*color: var\(--mut\)")      # pastille du compteur

    def test_review_list_does_not_nest_a_second_scrollbar_in_the_narrow_drawer(self):
        """Sous 1100 px le volet `.qn-body` défile déjà (max-height 62vh) : la liste y est déroulée en entier, une seule barre."""
        block = re.search(r"@media \(max-width: 1100px\) \{(.*?)\n\}\n", self.CSS, re.S).group(1)
        self.assertIn(".qn-rlist { max-height: none; overflow: visible;", block)
        self.assertIn("overflow-y: auto", re.search(r"\.qn-body \{[^}]*\}", block).group(0))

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
const { navState, navSummary, navLegend, reviewItems, reviewState, sourceOf, shortHeading, pickCurrent, pinAfterScroll, navSignature, answeredIn,
  jobActive, openSlidesOr } = nav;
assert.deepStrictEqual(Object.keys(nav).sort(), ["answeredIn", "jobActive", "navLegend", "navSignature", "navState", "navSummary",
  "openSlidesOr", "pickCurrent", "pinAfterScroll", "reviewItems", "reviewState", "shortHeading", "sourceOf"]);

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
  assert.deepStrictEqual(navSummary(p), { main: "2 / 5 answered", sub: "", answered: 2, total: 5, left: 3 });
  assert.deepStrictEqual(p.map((x) => x.type), ["single", "multi", "open", "tf", "open"]);
  // sans Set : calculé depuis draft.answers ; tableau accepté ; rien du tout = tout à faire
  const q1 = [Q("A1", "open", 1), Q("A2", "tf", 1)];
  assert.deepStrictEqual(tones(navState("take", q1, { draft: { answers: { A1: { text: "x" }, A2: { value: false } } } })), ["answered", "answered"]);
  assert.deepStrictEqual(tones(navState("take", q1, { draft: { answers: { A1: { text: " " } } } })), ["todo", "todo"]);
  assert.deepStrictEqual(tones(navState("take", q1, { answered: ["A2"] })), ["todo", "answered"]);
  assert.deepStrictEqual(tones(navState("take", q1)), ["todo", "todo"]);
  assert.deepStrictEqual(navState("take", [], {}), []);
  assert.deepStrictEqual(navState("take", null, {}), []);
  assert.deepStrictEqual(navSummary([]), { main: "0 / 0 answered", sub: "", answered: 0, total: 0, left: 0 });
  // un quiz à une seule question
  const one = navState("take", [Q("A1", "single", 1)], { answered: new Set() });
  assert.deepStrictEqual([one.length, one[0].n, one[0].tone], [1, 1, "todo"]);
  assert.strictEqual(navSummary(one).main, "0 / 1 answered");
  // hints bizarres ignorés
  assert.deepStrictEqual(navState("take", q1, { answered: new Set(), draft: { hints: { A1: "x", A2: -3 } } }).map((x) => x.hints), [0, 0]);
  // … y compris non entiers : la carte (résultat / formulaire) n'affiche un 💡 que pour un entier > 0, la pastille doit dire pareil
  assert.deepStrictEqual(navState("take", q1, { answered: new Set(), draft: { hints: { A1: 1.5, A2: Infinity } } }).map((x) => [x.hints, x.label]),
    [[0, "A1 — not answered"], [0, "A2 — not answered"]]);
  assert.deepStrictEqual(navState("results", q1, { attempt: { answers: {}, grading: {}, hints: { A1: 0.5, A2: 2 } } }).map((x) => x.hints), [0, 2]);
}

// ---- mode results : un cas de chaque teinte (sans réponse = faux : teinte « zero », plus de « none »)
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
  assert.deepStrictEqual(tones(p), ["full", "partial", "zero", "pending", "zero", "pending", "zero"]);
  assert.ok(!tones(p).includes("none"));
  assert.deepStrictEqual(p.map((x) => x.glyph), ["✓", "½", "✗", "…", "✗", "…", "✗"]);
  assert.deepStrictEqual(p.map((x) => x.n), [1, 2, 3, 4, 5, 1, 2]);
  assert.deepStrictEqual(p.map((x) => x.type), ["single", "open", "single", "open", "numeric", "tf", "open"]);
  assert.deepStrictEqual(p.map((x) => x.answered), [true, true, true, true, false, true, false]);    // la distinction « sans réponse » survit
  assert.strictEqual(p[0].label, "A1 — 2 / 2 pts — Five Forces › Buyers (p10–11)");
  assert.strictEqual(p[1].label, "A2 — 1.5 / 3 pts — Five Forces › Buyers (p10–11)");              // jamais 1.4999
  assert.strictEqual(p[2].label, "A3 — 0 / 1 pt");                                                  // sans source_ref
  assert.strictEqual(p[3].label, "A4 — awaiting grading (4 pts) — Moments; Covariance (p10, p11)");
  assert.strictEqual(p[4].label, "A5 — no answer (0 / 1 pt) — Notation and definitions");           // infobulle et lecteurs d'écran : « no answer »
  assert.strictEqual(p[5].label, "B1 — 1 / 3 pts so far, 2 pts pending");
  assert.strictEqual(p[6].label, "B2 — no answer (0 / 5 pts)");                                     // grading[qid] absent : {0, q.points}
  assert.strictEqual(p[6].max, 5);
  assert.strictEqual(p[3].source.short, "Moments +1");
  assert.deepStrictEqual(p[1].source.headings, ["Five Forces › Buyers"]);
  assert.strictEqual(p[2].source, null);
  // en-tête : plus de score ni de pourcentage dans la correction (navSummary ne sert qu'au quiz en cours)
  assert.strictEqual(navSummary.length, 1);
  // légende : full / partial / missed seulement, un compte > 0 ; sans réponse comptée dans « missed », « pending » absent
  assert.deepStrictEqual(navLegend(p).map((l) => l.text), ["1 full", "1 partial", "3 missed"]);
  assert.deepStrictEqual(navLegend(p).map((l) => [l.tone, l.glyph]), [["full", "✓"], ["partial", "½"], ["zero", "✗"]]);
  assert.deepStrictEqual(navLegend(p.filter((x) => x.tone === "pending")), []);                      // tout en attente : pas de légende
  assert.deepStrictEqual(navLegend(p.filter((x) => x.tone === "partial")).map((l) => l.text), ["1 partial"]);   // jamais d'entrée à 0
  assert.deepStrictEqual(navLegend(navState("take", qs, { answered: new Set() })), []);
  // à revoir : QCM et questions ouvertes corrigées sans la note maximale ; pas les numériques / vrai-faux ratés, pas les « pending »
  const rv = reviewItems(p);
  assert.deepStrictEqual(rv.map((r) => r.id), ["A2", "A3", "B2"]);
  assert.deepStrictEqual(rv.map((r) => r.points), ["1.5 / 3 pts", "0 / 1 pt", "0 / 5 pts"]);
  assert.deepStrictEqual(rv.map((r) => r.tone), ["partial", "zero", "zero"]);
  assert.deepStrictEqual(rv.map((r) => r.heading), ["Five Forces › Buyers", "", ""]);
  assert.deepStrictEqual(rv.map((r) => r.pages), ["p10–11", "", ""]);
  assert.match(rv[2].label, /no answer/);
  assert.deepStrictEqual(reviewItems(p.filter((x) => x.tone === "full")), []);
  assert.deepStrictEqual(reviewState(p).state, "list");
  assert.deepStrictEqual(reviewState(p).items.map((r) => r.id), ["A2", "A3", "B2"]);
}

// ---- un vrai/faux à justifier est une question rédigée : il entre dans « To review » (le n° 1 ne disparaît plus)
{
  const just = navState("results", [
    { ...Q("B1", "tf", 4), answer: { value: true, justify: { rubric: [] } } },
    { ...Q("B2", "tf", 4), justify: true },
    Q("B3", "tf", 1),
  ], { attempt: { grading: { B1: { result: { score: 2, max: 4 } }, B2: { result: { score: 0, max: 4 } }, B3: { result: { score: 0, max: 1 } } } } });
  assert.deepStrictEqual(reviewState(just).items.map((x) => x.id), ["B1", "B2"]);
}

// ---- « To review » : états vides (jamais une fausse bonne nouvelle)
{
  const mk = (specs) => navState("results", specs.map(([id, type]) => Q(id, type, 2)), {
    attempt: att(Object.fromEntries(specs.map(([id, , s, pend]) => [id, g(s, 2, pend || 0)])), Object.fromEntries(specs.map(([id]) => [id, { text: "x", choice: "a" }]))) });
  const st = (specs) => reviewState(mk(specs)).state;
  assert.strictEqual(st([]), "hidden");                                                              // aucune question
  assert.strictEqual(st([["A2", "numeric", 0], ["A3", "tf", 1]]), "hidden");  // aucune question ouverte : rien à relire, pas de « full marks » (la légende compte aussi les QCM)
  assert.strictEqual(st([["A1", "open", 0, 2], ["A2", "open", 0, 2]]), "hidden");                  // toutes en attente
  assert.strictEqual(st([["A1", "open", 2], ["A2", "open", 2]]), "clear");                         // ouvertes corrigées, toutes pleines
  assert.strictEqual(st([["A1", "single", 0], ["A2", "open", 2]]), "list");                        // la QCM ratée compte
  assert.strictEqual(st([["A1", "multi", 1], ["A2", "numeric", 0]]), "list");
  assert.strictEqual(st([["A1", "open", 2], ["A2", "open", 0, 2]]), "hidden");                     // une correction attendue : pas de bonne nouvelle prématurée
  assert.strictEqual(st([["A1", "open", 2], ["A2", "open", 1]]), "list");
  assert.strictEqual(st([["A1", "open", 2], ["A2", "open", 0, 2], ["A3", "open", 0]]), "list");   // à relire + en attente : la liste
  assert.deepStrictEqual(reviewState(mk([["A1", "open", 2]])).items, []);
}

// ---- les seuils sont ceux de resultCard (la pastille et la carte ne se contredisent jamais)
{
  const q = Q("A1", "open", 3);
  const t = (res, ans) => navState("results", [q], { attempt: att({ A1: { result: res } }, ans ? { A1: ans } : {}), job: null })[0].tone;
  assert.strictEqual(navState("results", [q], { attempt: att({ A1: g(0, 3) }, {}) })[0].answered, false);
  assert.strictEqual(t({ score: 3, max: 3, pending: 0 }, { text: "x" }), "full");
  assert.strictEqual(t({ score: 2.9999, max: 3, pending: 0 }, { text: "x" }), "full");             // ratio >= 0.999
  assert.strictEqual(t({ score: 2.99, max: 3, pending: 0 }, { text: "x" }), "partial");
  assert.strictEqual(t({ score: 0.01, max: 3, pending: 0 }, { text: "x" }), "partial");
  assert.strictEqual(t({ score: 0, max: 3, pending: 0 }, { text: "x" }), "zero");
  assert.strictEqual(t({ score: 0, max: 3, pending: 0 }, { text: "  " }), "zero");                   // sans réponse : fausse
  assert.strictEqual(t({ score: 0, max: 3, pending: 0 }, null), "zero");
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
  const qs = Array.from({ length: 60 }, (_, i) => Q(`A${i + 1}`, i % 3 === 0 ? "open" : i % 2 ? "multi" : "single", 1));
  const answered = new Set(qs.filter((_, i) => i % 3 === 0).map((q) => q.id));
  const t0 = Date.now();
  const p = navState("take", qs, { answered });
  assert.deepStrictEqual([p.length, p[59].n, p[59].id], [60, 60, "A60"]);
  assert.strictEqual(navSummary(p).main, "20 / 60 answered");
  const grading = Object.fromEntries(qs.map((q, i) => [q.id, g(i % 4 === 0 ? 0 : 1, 1)]));
  const r = navState("results", qs, { attempt: att(grading, Object.fromEntries(qs.map((q) => [q.id, { choice: "a", choices: ["a"], text: "x" }]))) });
  assert.strictEqual(r.filter((x) => x.tone === "zero").length, 15);
  assert.strictEqual(reviewItems(r).length, 15);                       // les 15 ratées : ouvertes et QCM
  assert.ok(Date.now() - t0 < 500);
}

// ---- question « actuelle » : ligne de lecture (dernière carte dont le haut est passé au-dessus de la ligne)
{
  const order = ["A1", "A2", "A3"];
  const T = (a, b, c) => new Map([["A1", a], ["A2", b], ["A3", c]]);
  assert.strictEqual(pickCurrent(order, T(100, 500, 900), 280), "A1");
  assert.strictEqual(pickCurrent(order, T(-600, 280, 900), 280), "A2");                      // le haut sur la ligne : déjà passé
  assert.strictEqual(pickCurrent(order, T(-900, -300, 281), 280), "A2");                     // un pixel avant : pas encore
  assert.strictEqual(pickCurrent(order, T(-900, -500, 10), 280), "A3");
  assert.strictEqual(pickCurrent(order, T(400, 900, 1500), 280), "A1");                      // avant la première carte → la première
  assert.strictEqual(pickCurrent(order, T(-2000, -1500, -900), 280), "A3");                  // tout est passé : la dernière
  assert.strictEqual(pickCurrent(order, T(400, 900, 1500), 280, true), "A3");                // en bas de page : la dernière, quoi qu'il arrive
  assert.strictEqual(pickCurrent(order, T(-900, -300, 281), 280, true), "A3");
  assert.strictEqual(pickCurrent(order, { A1: -10, A2: 600 }, 280), "A1");                   // objet accepté ; A3 absente de la page : ignorée
  assert.strictEqual(pickCurrent(order, { A2: 600, A3: 900 }, 280), "A2");                   // la première carte PRÉSENTE
  assert.strictEqual(pickCurrent(order, new Map([["A1", 5], ["A2", 5]]), 280), "A2");        // égalité : la suivante dans l'ordre du quiz
  assert.strictEqual(pickCurrent(order, new Map(), 280), null);
  assert.strictEqual(pickCurrent(order, new Map(), 280, true), null);
  assert.strictEqual(pickCurrent([], T(1, 2, 3), 280), null);
  assert.strictEqual(pickCurrent(order, new Map([["A2", NaN], ["A3", "12"]]), 280), null);   // pas un nombre fini : ignoré
  assert.strictEqual(pickCurrent(order, T(0, 0, 0), NaN), "A1");

  // Bug du quiz « Weak spots » (partie Deep dive) : la question mise en évidence passait de 1 à 3 sans passer par 2.
  // Cause : l'ancien critère « plus grande hauteur visible » ; une carte courte (numérique, 140 px) entre deux grandes
  // (900 px) n'est jamais la plus visible. La séquence des courantes, en défilant à vitesse régulière, doit être 1, 2, 3.
  const oldPick = (ids, vis) => { let best = null, px = 0; for (const id of ids) if (vis.get(id) > px) { best = id; px = vis.get(id); } return best; };
  const walk = (heights, { vh = 800, head = 600, gap = 30, foot = 200, step = 10 } = {}) => {
    const ids = heights.map((_, i) => `B${i + 1}`);
    const tops = []; let y = head; for (const h of heights) { tops.push(y); y += h + gap; }
    const max = y + foot - vh;
    const fresh = [], old = [];
    const push = (arr, v) => { if (arr[arr.length - 1] !== v) arr.push(v); };
    for (let s = 0; s <= max; s += step) {
      const top = new Map(ids.map((id, i) => [id, tops[i] - s]));
      const vis = new Map(ids.map((id, i) => [id, Math.max(0, Math.min(tops[i] - s + heights[i], vh) - Math.max(tops[i] - s, 0))]));
      push(fresh, pickCurrent(ids, top, 0.35 * vh, s >= max - 1));
      push(old, oldPick(ids, vis));
    }
    return { fresh, old, ids };
  };
  let w = walk([900, 140, 900]);
  assert.deepStrictEqual(w.old, ["B1", "B3"]);                       // garde-fou : cette géométrie reproduit bien le saut de l'ancien critère
  assert.deepStrictEqual(w.fresh, ["B1", "B2", "B3"]);               // ligne de lecture : 1, 2, 3 sans trou
  // partie Deep dive du vrai quiz : open, numeric, single, open, single, numeric, tf, single, open, open, open (11 questions)
  const deep = ["open", "numeric", "single", "open", "single", "numeric", "tf", "single", "open", "open", "open"];
  const heights = deep.map((t) => ({ open: 800, numeric: 150, single: 420, tf: 320 })[t]);
  const qs = deep.map((t, i) => Q(`B${i + 1}`, t, 2));
  assert.deepStrictEqual(navState("take", qs, { answered: new Set() }).map((x) => x.n), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);   // la grille numérote sans trou
  assert.deepStrictEqual(navState("results", qs, { attempt: att({}, {}) }).map((x) => x.n), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);
  w = walk(heights);
  assert.deepStrictEqual(w.fresh, w.ids);                            // chaque question est courante à son tour, dans l'ordre
  for (const vh of [500, 800, 1300]) assert.deepStrictEqual(walk(heights, { vh, foot: 1400 }).fresh, w.ids, `fenêtre de ${vh} px`);
  assert.notDeepStrictEqual(walk(heights).old, w.ids);               // et l'ancien critère en oubliait
  // en bas de page, la dernière même si les derniers hauts n'ont pas atteint la ligne de lecture
  const short = walk([700, 700, 150, 150, 150], { foot: 20 });
  assert.strictEqual(short.fresh[short.fresh.length - 1], "B5");
}

// ---- pin après un clic : relâché par le premier défilement APRÈS `until`
{
  const pin = { id: "A2", until: 1000 };
  assert.strictEqual(pinAfterScroll(pin, 999), pin);                // le défilement du clic lui-même ne le relâche pas
  assert.strictEqual(pinAfterScroll(pin, 1000), null);
  assert.strictEqual(pinAfterScroll(pin, 5000), null);
  assert.strictEqual(pinAfterScroll({ id: "A2", until: 0 }, 1), null);      // molette / doigt : until remis à 0, le prochain défilement relâche
  assert.strictEqual(pinAfterScroll(null, 5), null);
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
for (const f of ["vendor-markdown-it.js", "vendor-markdown-mark.js", "markdown.js", "app.js", "ui.js", "navigator.js"]) {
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
for (const name of ["GLYPH", "navState", "navSummary", "state", "render", "build", "paint", "goTo", "teardown", "SEP", "THRESHOLDS", "setText", "cardOf", "READ_LINE", "schedulePick", "updateCurrent", "revealIn", "paintReview"]) {
  assert.strictEqual(vm.runInContext(`typeof ${name}`, ctx), "undefined", name);
}
process.stdout.write("ok");
"""


RUNTIME_NODE = r"""
// Pilote DOM de navigator.js sous node : faux DOM minimal, requestAnimationFrame et horloge manuels. Vérifie la question courante
// (ligne de lecture) pendant un défilement régulier, le pin après un clic, le nettoyage, l'en-tête allégé et « To review ».
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const dir = process.argv[1];
const mode = process.argv[2];                                   // "results" | "take"
let clock = 0, rafId = 0;
const queue = new Map(), winL = {}, docL = {}, ros = [], errors = [];
const runFrames = () => { const fs = [...queue.values()]; queue.clear(); fs.forEach((f) => f(clock)); };
const reg = (reg_) => ({ add: (t, f) => { (reg_[t] = reg_[t] || []).push(f); }, del: (t, f) => { reg_[t] = (reg_[t] || []).filter((x) => x !== f); } });
const W = reg(winL), D = reg(docL);
const fire = (reg_, t, e = {}) => (reg_[t] || []).slice().forEach((f) => f(e));

class Node {}
class Txt extends Node { constructor(t) { super(); this.text = String(t); this.parentElement = null; } get textContent() { return this.text; } }
const classesOf = (e) => (e.attrs.class || "").split(/\s+/).filter(Boolean);
const matchSel = (e, sel) => {
  if (sel === ":hover") return false;
  const m = /^([a-z0-9]*)((?:\.[\w-]+)*)$/.exec(sel);
  if (!m) throw new Error("sélecteur non géré : " + sel);
  const cls = classesOf(e);
  return (!m[1] || e.tag === m[1]) && m[2].split(".").filter(Boolean).every((c) => cls.includes(c));
};
class El extends Node {
  constructor(tag) { super(); Object.assign(this, { tag, attrs: {}, kids: [], parentElement: null, l: {}, scrollTop: 0, scrollHeight: 0, clientHeight: 0, hidden: false, rect: null, style: {} }); }
  set className(v) { this.attrs.class = v; }
  get className() { return this.attrs.class || ""; }
  get classList() {
    const e = this, set = (a) => { e.attrs.class = a.join(" "); };
    return { contains: (c) => classesOf(e).includes(c), add: (c) => set([...new Set([...classesOf(e), c])]), remove: (c) => set(classesOf(e).filter((x) => x !== c)),
      toggle: (c, on) => { const has = classesOf(e).includes(c); if (on === undefined ? !has : on) set([...new Set([...classesOf(e), c])]); else set(classesOf(e).filter((x) => x !== c)); } };
  }
  get children() { return this.kids.filter((k) => k instanceof El); }
  get nextElementSibling() { const sib = this.parentElement ? this.parentElement.children : []; return sib[sib.indexOf(this) + 1] || null; }
  get textContent() { return this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.kids.forEach((k) => { k.parentElement = null; }); this.kids = [new Txt(v)]; this.kids[0].parentElement = this; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "hidden") this.hidden = true; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; if (k === "hidden") this.hidden = false; }
  append(...ns) { for (const n of ns) { n.parentElement = this; this.kids.push(n); } }
  replaceChildren(...ns) { this.kids.forEach((k) => { k.parentElement = null; }); this.kids = []; this.append(...ns); }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  querySelectorAll(sel) { return this.all().filter((e) => matchSel(e, sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  matches(sel) { return matchSel(this, sel); }
  closest(sel) { for (let n = this; n; n = n.parentElement) if (n.matches(sel)) return n; return null; }
  contains(n) { for (let x = n; x; x = x.parentElement) if (x === this) return true; return false; }
  addEventListener(t, f) { (this.l[t] = this.l[t] || []).push(f); }
  removeEventListener(t, f) { this.l[t] = (this.l[t] || []).filter((x) => x !== f); }
  focus() { doc.activeElement = this; }
  scrollIntoView() {}
  getBoundingClientRect() { return this.rect ? this.rect() : { top: 0, bottom: 0, height: 0, width: 0 }; }
  getClientRects() { return this.rect ? [{}] : []; }
}
const dispatch = (el, type, extra = {}) => {
  const e = Object.assign({ target: el, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } }, extra);
  for (let n = el; n; n = n.parentElement) (n.l[type] || []).slice().forEach((f) => f(e));
  return e;
};

const doc = { activeElement: null, createElement: (t) => new El(t), createTextNode: (t) => new Txt(t), getElementById: () => null, querySelector: () => null,
  querySelectorAll: () => [], addEventListener: D.add, removeEventListener: D.del, documentElement: { scrollHeight: 0 },
  body: { classList: { add() {}, remove() {}, contains: () => false }, append() {} } };
const ctx = vm.createContext({ console: { error: (...a) => errors.push(a.join(" ")), log() {}, warn() {} }, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
  requestAnimationFrame: (f) => { queue.set(++rafId, f); return rafId; }, cancelAnimationFrame: (id) => { queue.delete(id); },
  performance: { now: () => clock }, URLSearchParams, fetch: async () => { throw new Error("pas de réseau"); } });
Object.assign(ctx, { window: ctx, document: doc, location: { pathname: "/", search: "", hash: "" }, history: { state: null, replaceState() {} }, navigator: {},
  matchMedia: () => ({ matches: false, addEventListener() {}, addListener() {} }), addEventListener: W.add, removeEventListener: W.del, Node, Element: El,
  getComputedStyle: () => ({ overflowY: "visible" }), innerHeight: 800, scrollY: 0,
  ResizeObserver: class { constructor(cb) { this.cb = cb; ros.push(this); } observe(t) { this.target = t; } disconnect() { this.gone = true; } } });
for (const f of ["vendor-markdown-it.js", "vendor-markdown-mark.js", "markdown.js", "app.js", "navigator.js"]) new vm.Script(fs.readFileSync(`${dir}/${f}`, "utf8"), { filename: f }).runInContext(ctx);
const CQ = ctx.window.CQ;

// ---- la page : 11 questions de la partie Deep dive (open, numeric, single, open, single, numeric, tf, single, open, open, open)
const types = ["open", "numeric", "single", "open", "single", "numeric", "tf", "single", "open", "open", "open"];
const heights = types.map((t) => ({ open: 800, numeric: 150, single: 420, tf: 320 })[t]);
const questions = types.map((type, i) => ({ id: `B${i + 1}`, type, points: 2, part: "deep" }));
const layout = new El("div"), main = new El("div"), aside = new El("aside");
layout.className = "qlayout"; main.className = "qmain"; aside.className = "qnav"; aside.attrs.id = "qnav";
layout.append(main, aside);
const cards = new Map();
let y = 600;
questions.forEach((q, i) => {
  const card = new El("section"), top0 = y, h = heights[i];
  card.className = "ann"; card.attrs.id = q.id;
  card.rect = () => ({ top: top0 - ctx.scrollY, bottom: top0 - ctx.scrollY + h, height: h, width: 700 });
  main.append(card); cards.set(q.id, card); y += h + 30;
});
doc.documentElement.scrollHeight = y + 200;
const MAX = doc.documentElement.scrollHeight - ctx.innerHeight;
doc.getElementById = (id) => (id === "qnav" ? aside : cards.get(id) || null);
const scrollTo = (v) => { ctx.scrollY = v; fire(winL, "scroll"); runFrames(); };
const pills = () => aside.querySelectorAll("a.qn-pill");
const current = () => { const c = pills().filter((a) => a.getAttribute("aria-current") === "location"); assert.ok(c.length <= 1); return c.length ? c[0].getAttribute("data-qid") : null; };
const pill = (id) => pills().find((a) => a.getAttribute("data-qid") === id);

const g = (score, pending = 0) => ({ result: { score, max: 2, pending } });
const grades = { B1: g(1), B2: g(0), B3: g(2), B4: g(2), B5: g(0), B6: g(2), B7: g(2), B8: g(2), B9: g(0), B10: g(0, 2), B11: g(2) };
const answers = { B1: { text: "x" }, B3: { choice: "a" }, B4: { text: "x" }, B5: { choice: "b" }, B6: { raw: "3" }, B7: { value: true }, B8: { choice: "a" }, B10: { text: "x" }, B11: { text: "x" } };
const resultsPayload = (qs = questions, gr = grades) => ({ attempt: { attempt_id: "q@1", answers, grading: gr, hints: {} }, quiz: { id: "q" }, questions: qs, job: null });
const takePayload = { quiz: { id: "q" }, part: "deep", questions, answered: new Set(), draft: { answers: {}, hints: {} } };

CQ.emit(mode === "results" ? "results:update" : "take:update", mode === "results" ? resultsPayload() : takePayload);
runFrames();
assert.strictEqual(pills().length, 11);
assert.deepStrictEqual(pills().map((a) => a.querySelector(".qn-n").textContent), ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"]);   // la grille numérote sans trou
assert.strictEqual(current(), "B1");                          // dessin initial : avant la première carte, la première (sans attendre un défilement)
assert.strictEqual(ros.length, 1);
assert.strictEqual(ros[0].target, main);                      // un seul ResizeObserver, sur .qmain (survit au remplacement des cartes)

// ---- défilement régulier : chaque question est courante à son tour (1, 2, 3… sans trou), et la dernière en bas de page
const seen = [];
for (let v = 0; v <= MAX; v += 10) { scrollTo(v); if (seen[seen.length - 1] !== current()) seen.push(current()); }
assert.deepStrictEqual(seen, questions.map((q) => q.id));
scrollTo(MAX); assert.strictEqual(current(), "B11");
scrollTo(0); assert.strictEqual(current(), "B1");
// plusieurs événements dans une image : une seule mise à jour (rAF), jamais une par événement
let calls = 0;
const probe = cards.get("B1"), orig = probe.getBoundingClientRect.bind(probe);
probe.getBoundingClientRect = () => { calls++; return orig(); };
ctx.scrollY = 700; for (let i = 0; i < 5; i++) fire(winL, "scroll"); fire(winL, "resize"); ros[0].cb([]);
assert.strictEqual(queue.size, 1);
runFrames();
assert.strictEqual(calls, 1);
probe.getBoundingClientRect = orig;

// ---- clic sur une pastille : la question cliquée reste courante tant que l'utilisateur ne défile pas (B2, 150 px : B3 passerait la ligne)
scrollTo(0);
dispatch(pill("B2"), "click", { button: 0 });
assert.strictEqual(current(), "B2");
const target = 600 + 800 + 30;                                // haut de B2 : la carte cliquée est en haut de la fenêtre
for (let v = 0; v <= target; v += 100) { clock += 16; scrollTo(Math.min(v, target)); assert.strictEqual(current(), "B2", `pendant le défilement du clic (${v})`); }
scrollTo(target);
fire(docL, "scrollend");                                      // fin du défilement doux : le pin dure encore quelques ms
clock += 100; scrollTo(target); assert.strictEqual(current(), "B2");
ros[0].cb([]); runFrames(); assert.strictEqual(current(), "B2");              // un changement de taille ne relâche pas le pin
clock += 400; fire(winL, "resize"); runFrames(); assert.strictEqual(current(), "B2");     // ni une fenêtre redimensionnée
scrollTo(target + 30);                                        // l'utilisateur défile : le pin est relâché → ligne de lecture (B3 a passé la ligne)
assert.strictEqual(current(), "B3");
// molette pendant le défilement du clic : le défilement suivant relâche tout de suite
scrollTo(0);
dispatch(pill("B1"), "click", { button: 0 });
assert.strictEqual(current(), "B1");
clock += 10; fire(winL, "wheel"); scrollTo(1600);
assert.strictEqual(current(), "B3");
// un clic sur la pastille d'un lien « nouvel onglet » (Ctrl) ne bouge rien
dispatch(pill("B1"), "click", { button: 0, ctrlKey: true });
scrollTo(0);

if (mode === "take") {
  assert.strictEqual(aside.querySelector(".qn-count").textContent, "0 / 11 answered");        // le quiz en cours garde son en-tête
  assert.ok(aside.querySelector(".qn-sub") && aside.querySelector(".qn-bar"));
  assert.strictEqual(aside.querySelector(".qn-jump"), null);                                  // bouton « Jump to first unanswered » retiré
  assert.strictEqual(aside.querySelector(".qn-review"), null);
} else {
  // ---- en-tête de la correction : « Questions » seulement (ni score ni pourcentage), bouton de repli nommé
  const head = aside.querySelector(".qn-head");
  assert.strictEqual(head.querySelector(".qn-count"), null);
  assert.strictEqual(head.querySelector(".qn-sub"), null);
  assert.strictEqual(head.querySelector(".qn-title").textContent, "Questions");
  const toggle = head.querySelector("button.qn-toggle");
  assert.strictEqual(toggle.getAttribute("aria-expanded"), "false");
  assert.strictEqual(toggle.getAttribute("title"), "Question list");
  assert.strictEqual(toggle.querySelector(".qn-sr").textContent, "Question list");
  // sans réponse = faux : case rouge ✗, « no answer » gardé pour les lecteurs d'écran et l'infobulle
  assert.deepStrictEqual(pills().map((a) => a.getAttribute("data-tone")), ["partial", "zero", "full", "full", "zero", "full", "full", "full", "zero", "pending", "full"]);
  assert.strictEqual(pill("B2").querySelector(".qn-g").textContent, "✗");
  assert.match(pill("B2").getAttribute("aria-label"), /no answer \(0 \/ 2 pts\)/);
  assert.strictEqual(pill("B10").querySelector(".qn-g").textContent, "…");
  // légende : full / partial / missed seulement
  assert.deepStrictEqual(aside.querySelector(".qn-legend").querySelectorAll("li").map((l) => l.textContent), ["✓ 6 full", "½ 1 partial", "✗ 3 missed"]);
  assert.strictEqual(aside.querySelector(".qn-legend").hidden, false);
  // To review : QCM et ouvertes corrigées non pleines (B1 partiel, B5 QCM et B9 sans réponse) ; ni B2 (numérique), ni B10 (en attente)
  const review = aside.querySelector(".qn-review");
  assert.strictEqual(review.hidden, false);
  assert.strictEqual(review.querySelector(".qn-h3").textContent, "To review 3 questions");
  assert.strictEqual(review.querySelector(".qn-cnt").kids[0].text, "3");
  const rows = () => review.querySelectorAll("button.qn-rv");
  assert.deepStrictEqual(rows().map((b) => b.getAttribute("data-qid")), ["B1", "B5", "B9"]);
  assert.deepStrictEqual(rows().map((b) => b.querySelector(".qn-rp").textContent), ["½ 1 / 2 pts", "✗ 0 / 2 pts", "✗ 0 / 2 pts"]);
  assert.match(rows()[2].getAttribute("aria-label"), /no answer/);

  // la liste redessinée (une note arrive) garde son défilement et le focus clavier
  const list0 = review.querySelector(".qn-rlist");
  list0.scrollTop = 40; list0.scrollHeight = 300; list0.clientHeight = 242;
  rows()[0].focus();
  CQ.emit("results:update", resultsPayload(questions, { ...grades, B1: g(0.5) }));
  runFrames();
  const list1 = review.querySelector(".qn-rlist");
  assert.notStrictEqual(list1, list0);
  assert.strictEqual(list1.scrollTop, 40);
  assert.strictEqual(doc.activeElement, rows()[0]);
  assert.strictEqual(rows()[0].querySelector(".qn-rp").textContent, "½ 0.5 / 2 pts");
  // Tab sur une entrée hors de la fenêtre de 4 lignes : la liste défile (et pas la page)
  list1.scrollHeight = 300; list1.clientHeight = 242;
  list1.rect = () => ({ top: 100, bottom: 342 });
  rows()[1].rect = () => ({ top: 400, bottom: 460 });
  dispatch(rows()[1], "focusin");
  assert.strictEqual(list1.scrollTop, 40 + 118);
  rows()[0].rect = () => ({ top: 60, bottom: 120 });
  dispatch(rows()[0], "focusin");
  assert.strictEqual(list1.scrollTop, 40 + 118 - 40);

  // états vides : aucune question ouverte → section masquée ; ouvertes toutes pleines → « Open questions: full marks. »
  const asTypes = (f) => questions.map((q) => ({ ...q, type: f(q) }));
  CQ.emit("results:update", resultsPayload(asTypes(() => "numeric")));
  runFrames();
  assert.strictEqual(review.hidden, true);
  const full = Object.fromEntries(questions.map((q) => [q.id, g(2)]));
  CQ.emit("results:update", resultsPayload(questions, full));
  runFrames();
  assert.strictEqual(review.hidden, false);
  assert.strictEqual(review.querySelector(".qn-ok").textContent, "Nothing to review.");
  assert.strictEqual(review.querySelector(".qn-cnt"), null);
  assert.strictEqual(review.querySelector(".qn-rlist"), null);
  // tout en attente : ni légende vide ni « To review »
  CQ.emit("results:update", resultsPayload(questions, Object.fromEntries(questions.map((q) => [q.id, g(0, 2)]))));
  runFrames();
  assert.strictEqual(review.hidden, true);
  assert.strictEqual(aside.querySelector(".qn-legend").hidden, true);
}

// ---- démontage : plus aucun écouteur ni observateur ni image en attente
CQ.emit(mode === "results" ? "results:update" : "take:update", mode === "results" ? resultsPayload() : takePayload); runFrames();
fire(winL, "scroll");                                         // une image est en attente…
aside.isConnected = false;
CQ.emit("page", { name: "course", ctx: {} });                 // … la page change : tout est défait
for (const t of ["scroll", "resize", "wheel", "touchmove"]) assert.deepStrictEqual((winL[t] || []).length, 0, t);
assert.strictEqual((docL.scrollend || []).length, 0);
assert.strictEqual(ros[ros.length - 1].gone, true);
assert.strictEqual(queue.size, 0);
assert.deepStrictEqual(errors, []);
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
                         (0, "answeredIn,jobActive,navLegend,navSignature,navState,navSummary,openSlidesOr,pickCurrent,pinAfterScroll,reviewItems,reviewState,shortHeading,sourceOf"), res.stderr)

    def test_no_name_collision_with_the_other_scripts_and_events_without_dom(self):
        res = node("-e", VM_NODE, str(ASSETS))
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_dom_driver_reading_line_pin_and_review_list(self):
        """Faux DOM : question courante sur une ligne de lecture (1, 2, 3… sans trou), pin après un clic, ResizeObserver sur .qmain,
        démontage complet ; correction : en-tête allégé, sans réponse = faux, légende et « To review » (4 lignes, défilement gardé)."""
        for mode in ("results", "take"):
            with self.subTest(mode=mode):
                res = node("-e", RUNTIME_NODE, str(ASSETS), mode)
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
