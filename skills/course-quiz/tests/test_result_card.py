"""Carte de correction (resultCard) : QCM complets, explication unique (content_style 2), demi-points.

Les fonctions pures d'app.js (optionRows, rubricRows, correctionMode, gradeSig…) sont exécutées sous node ; la carte
elle-même est rendue avec un faux DOM minimal (pas de navigateur) puis sérialisée en HTML pour y chercher ce qui doit
(ou ne doit plus) s'afficher. Le rendu réel (couleurs, mise en page) se vérifie dans le navigateur, cf. schema.md.

    python3 -m unittest discover -s tests -p 'test_result_card.py'
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
APP_JS = SKILL / "assets" / "app.js"
STYLE_CSS = SKILL / "assets" / "style.css"
NODE = shutil.which("node")
APP_SRC = APP_JS.read_text(encoding="utf-8")


def run_node(script):
    return subprocess.run([NODE, "-e", script, str(APP_JS)], capture_output=True, text=True, timeout=60)


PURE = r"""
const assert = require("assert");
const app = require(process.argv[1]);
const { optionRows, optionSrText, rubricCredits, rubricRows, correctionMode, gradeSig } = app;

// ---- optionRows : toutes les options, dans l'ordre, avec le verdict de chacune
const single = { type: "single", options: [{ id: "a", text: "A" }, { id: "b", text: "B" }, { id: "c", text: "C" }, { id: "d", text: "D" }],
  answer: { correct: "c" } };
let rows = optionRows(single, { choice: "b" });
assert.deepStrictEqual(rows.map((r) => r.id), ["a", "b", "c", "d"]);
assert.deepStrictEqual(rows.map((r) => r.verdict), ["ok", "wrong", "miss", "ok"]);
assert.deepStrictEqual(rows.map((r) => r.chosen), [false, true, false, false]);
assert.deepStrictEqual(rows.map((r) => r.correct), [false, false, true, false]);
assert.deepStrictEqual(rows[2], { id: "c", text: "C", chosen: false, correct: true, verdict: "miss" });
assert.deepStrictEqual(optionRows(single, { choice: "c" }).map((r) => r.verdict), ["ok", "ok", "hit", "ok"]);   // juste : toutes les options quand même
assert.deepStrictEqual(optionRows(single, null).map((r) => r.verdict), ["ok", "ok", "miss", "ok"]);            // sans réponse
assert.deepStrictEqual(optionRows(single, {}).map((r) => r.chosen), [false, false, false, false]);

const multi = { type: "multi", options: ["a", "b", "c", "d", "e"].map((id) => ({ id, text: id.toUpperCase() })), answer: { correct: ["b", "d"] } };
rows = optionRows(multi, { choices: ["a", "b"] });
assert.deepStrictEqual(rows.map((r) => r.verdict), ["wrong", "hit", "ok", "miss", "ok"]);
assert.deepStrictEqual(rows.filter((r) => r.correct).map((r) => r.id), ["b", "d"]);
assert.deepStrictEqual(optionRows(multi, { choices: [] }).map((r) => r.verdict), ["ok", "miss", "ok", "miss", "ok"]);
assert.deepStrictEqual(optionRows(multi, { choice: "a" }).map((r) => r.chosen), [false, false, false, false, false]);  // champ d'un autre type
assert.deepStrictEqual(optionRows(multi, { choices: "b" }).map((r) => r.chosen), [false, false, false, false, false]); // choices mal formé
assert.deepStrictEqual(optionRows({ type: "multi", options: [{ id: "a", text: "A" }], answer: {} }, { choices: ["a"] }).map((r) => r.verdict), ["wrong"]);
assert.deepStrictEqual(optionRows({ type: "numeric" }, {}), []);
assert.deepStrictEqual(optionRows(null, {}), []);
assert.deepStrictEqual(optionRows({ type: "single" }, {}), []);

// ---- lecture d'écran : l'état ne tient pas qu'à la couleur
assert.strictEqual(optionSrText({ chosen: true, correct: true, verdict: "hit" }), "chosen, correct");
assert.strictEqual(optionSrText({ chosen: true, correct: false, verdict: "wrong" }), "chosen, incorrect");
assert.strictEqual(optionSrText({ chosen: false, correct: true, verdict: "miss" }), "not chosen, correct (missed)");
assert.strictEqual(optionSrText({ chosen: false, correct: false, verdict: "ok" }), "not chosen, incorrect");

// ---- critères : ✓ plein, ½ partiel, ✗ zéro
const rubric = [{ id: "r1", points: 1, criterion: "one" }, { id: "r2", points: 2, criterion: "two" }, { id: "r3", points: 1.5, criterion: "three" }];
const claudeG = (c) => ({ claude: c, result: { rubric_by: "claude" } });
const marks = (g) => rubricRows(g, rubric).map((r) => [r.mark, r.pts, r.glyph]);

assert.deepStrictEqual(marks(claudeG({ criteria: ["r1"], partial: { r2: 0.5 } })),
  [["ok", "1 pt", "✓"], ["half", "1 / 2 pts", "½"], ["ko", "0 / 1.5 pts", "✗"]]);
assert.deepStrictEqual(rubricRows(claudeG({ criteria: ["r1"], partial: { r2: 0.5 } }), rubric).map((r) => r.earned), [1, 1, 0]);
assert.deepStrictEqual(rubricRows(claudeG({ criteria: [], partial: { r3: 0.5 } }), rubric)[2].earned, 0.75);
// sans partial : rendu identique à celui d'avant les demi-points (✓ plein, « 0 / n pts » raté)
for (const c of [{ criteria: ["r1", "r3"] }, { criteria: ["r1", "r3"], partial: {} }, { criteria: ["r1", "r3"], partial: null }, { criteria: ["r1", "r3"], partial: [] }]) {
  assert.deepStrictEqual(marks(claudeG(c)), [["ok", "1 pt", "✓"], ["ko", "0 / 2 pts", "✗"], ["ok", "1.5 pts", "✓"]]);
}
// valeurs hors de ]0,1[ ou d'un autre type : ignorées ; un critère plein ET partiel compte pour plein
assert.deepStrictEqual(marks(claudeG({ criteria: ["r1"], partial: { r1: 0.5, r2: 0, r3: 1 } })).map((m) => m[0]), ["ok", "ko", "ko"]);
for (const bad of [-0.5, 1.5, "0.5", NaN, null, true, {}]) {
  assert.strictEqual(marks(claudeG({ criteria: [], partial: { r2: bad } }))[1][0], "ko", String(bad));
}
assert.strictEqual(marks(claudeG({ criteria: [], partial: { r2: 0.25 } }))[1][2], "◐");          // autre crédit que ½
assert.deepStrictEqual(rubricCredits(claudeG({ criteria: ["r1"], partial: { r2: 0.5 } }), rubric), { r1: 1, r2: 0.5, r3: 0 });
assert.deepStrictEqual(rubricCredits(claudeG({ criteria: ["r1"], partial: { constructor: 0.5, ghost: 0.5 } }), rubric), { r1: 1, r2: 0, r3: 0 });
// ancienne couche self : critères pleins seulement (jamais de partial)
const selfG = { self: { criteria: ["r2"], partial: { r1: 0.5 } }, result: { rubric_by: "self" } };
assert.deepStrictEqual(rubricCredits(selfG, rubric), { r1: 0, r2: 1, r3: 0 });
// rien de noté : ○ avec les points de départ
assert.strictEqual(rubricCredits({ result: { rubric_by: null } }, rubric), null);
assert.deepStrictEqual(marks({ result: { pending: 4 } }), [["na", "1 pt", "○"], ["na", "2 pts", "○"], ["na", "1.5 pts", "○"]]);
assert.deepStrictEqual(marks(undefined).map((m) => m[0]), ["na", "na", "na"]);
// result.rubric_credit : repli quand aucune couche n'a de critères ; valeurs hors de [0,1] → ignoré
assert.deepStrictEqual(rubricCredits({ result: { rubric_credit: { r1: 1, r2: 0.5 } } }, rubric), { r1: 1, r2: 0.5, r3: 0 });
assert.strictEqual(rubricCredits({ result: { rubric_credit: { r1: 2 } } }, rubric), null);
assert.strictEqual(rubricCredits({ result: { rubric_credit: [1, 0] } }, rubric), null);
assert.deepStrictEqual(rubricRows(claudeG({ criteria: [] }), []), []);

// ---- gradeSig : un demi-point qui arrive rafraîchit la carte
const base = { result: { score: 0, max: 2 }, claude: { criteria: ["r1"], feedback: "ok" } };
const withPartial = { ...base, claude: { ...base.claude, partial: { r2: 0.5 } } };
assert.notStrictEqual(gradeSig(base), gradeSig(withPartial));
assert.notStrictEqual(gradeSig(withPartial), gradeSig({ ...base, claude: { ...base.claude, partial: { r2: 0.5, r3: 0.5 } } }));
assert.strictEqual(gradeSig(withPartial), gradeSig(JSON.parse(JSON.stringify(withPartial))));
assert.strictEqual(typeof gradeSig(undefined), "string");

// ---- correctionMode : tiroir (ancien quiz) ou explication directe (content_style 2)
const open = { type: "open", explanation: "E", answer: { model_answer: "M", rubric: [{ id: "r1", points: 1 }] } };
assert.strictEqual(correctionMode(open, undefined), "drawer");
assert.strictEqual(correctionMode(open, 1), "drawer");
assert.strictEqual(correctionMode(open, "2"), "drawer");                       // content_style est l'entier 2 du contrat
assert.strictEqual(correctionMode(open, 2), "direct");
assert.strictEqual(correctionMode({ ...open, explanation: "" }, 2), "drawer");   // pas d'explication : on garde la réponse modèle
assert.strictEqual(correctionMode({ type: "open", answer: { rubric: [] } }, 2), "none");
assert.strictEqual(correctionMode({ type: "tf", explanation: "E", answer: { justify: { model_answer: "M" } } }, 2), "direct");
assert.strictEqual(correctionMode({ type: "tf", answer: { justify: { model_answer: "M" } } }, undefined), "drawer");
assert.strictEqual(correctionMode(null, 2), "none");
process.stdout.write("ok");
"""

# Faux DOM minimal : de quoi appeler resultCard() sous node et sérialiser la carte en HTML.
RENDER_HARNESS = r"""
const assert = require("assert");
const app = require(process.argv[1]);               // avant les globaux : app.js ne branche rien sans DOM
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
const escT = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
function html(n) {
  if (n instanceof FText) return escT(n.t);
  const attrs = (n.className ? ` class="${n.className}"` : "") + Object.entries(n.attrs).map(([k, v]) => ` ${k}="${v}"`).join("");
  return `<${n.tag}${attrs}>${n.innerHTML !== null ? n.innerHTML : n.childNodes.map(html).join("")}</${n.tag}>`;
}
const text = (h) => h.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const render = (q, answer, g, opts = {}, L = { t: "True", f: "False" }) =>
  html(app.resultCard(q, { answers: { [q.id]: answer }, grading: { [q.id]: g } }, L, opts));
"""

RENDER = RENDER_HARNESS + r"""
const mcq = (type, correct, fb) => ({ id: "A1", type, points: 2, prompt: "Which?", explanation: "General explanation.",
  options: [{ id: "a", text: "Alpha" }, { id: "b", text: "Beta" }, { id: "c", text: "Gamma" }, { id: "d", text: "Delta" }],
  answer: { correct }, option_feedback: fb });

// ---- QCM single : les 4 options, même quand la réponse est juste ; Vrai / Faux sur chaque ligne
let q = mcq("single", "c", { a: "Why a is wrong", b: "Why b is wrong", d: "Why d is wrong" });
let h = render(q, { choice: "b" }, { result: { score: 0, max: 2, pending: 0 } });
assert.deepStrictEqual([...h.matchAll(/class="opt-row (opt-\w+)"/g)].map((m) => m[1]), ["opt-ok", "opt-wrong", "opt-miss", "opt-ok"]);
assert.strictEqual((h.match(/class="opt-truth t"/g) || []).length, 1);
assert.strictEqual((h.match(/class="opt-truth f"/g) || []).length, 3);
assert.ok(h.includes('<span class="opt-truth t">True</span>'));
assert.strictEqual((h.match(/<span class="opt-truth f">False<\/span>/g) || []).length, 3);
assert.ok(h.includes('class="opt-list radio"'));
assert.ok(h.includes("chosen, incorrect. "), "texte lecteur d'écran de la ligne cochée fausse");
assert.ok(h.includes("not chosen, correct (missed). "));
assert.ok(h.includes('class="opt-tag">missed</span>'));
assert.ok(h.includes("Why a is wrong") && h.includes("Why b is wrong") && h.includes("Why d is wrong"), "retour de chaque option, sans tiroir");
assert.ok(!h.includes("Why the other options are wrong"));
assert.ok(!h.includes('class="dw"'), "plus aucun tiroir sur un QCM");
assert.ok(h.includes("General explanation."), "l'explication générale reste");
assert.ok(!h.includes('class="a"') && h.includes('class="a a-opts"'));
assert.ok(h.includes("opt-legend"));
assert.ok(!h.includes("No answer."));
// la ligne de l'option juste manquée n'a pas de retour : pas de bloc vide
assert.strictEqual((h.match(/class="opt-fb md"/g) || []).length, 3);
// juste du premier coup : toutes les options restent listées, une seule en vert plein
h = render(q, { choice: "c" }, { result: { score: 2, max: 2, pending: 0 } });
assert.deepStrictEqual([...h.matchAll(/class="opt-row (opt-\w+)"/g)].map((m) => m[1]), ["opt-ok", "opt-ok", "opt-hit", "opt-ok"]);
assert.ok(h.includes("chosen, correct. "));
assert.ok(h.includes('class="mark ok"'));
// sans réponse
h = render(q, {}, { result: { score: 0, max: 2, pending: 0 } });
assert.ok(h.includes('class="muted">No answer.</div>'));
assert.deepStrictEqual([...h.matchAll(/class="opt-row (opt-\w+)"/g)].map((m) => m[1]), ["opt-ok", "opt-ok", "opt-miss", "opt-ok"]);
// libellés de la langue du quiz
h = render(q, { choice: "c" }, { result: { score: 2, max: 2, pending: 0 } }, {}, { t: "Vrai", f: "Faux" });
assert.ok(h.includes(">Vrai</span>") && h.includes(">Faux</span>") && !h.includes(">True</span>"));

// ---- QCM multi : cases ; bonnes cochées, fausse cochée, bonne manquée
q = mcq("multi", ["b", "d"], { a: "no a", c: "no c" });
h = render(q, { choices: ["a", "b"] }, { result: { score: 0.5, max: 2, pending: 0 } });
assert.ok(h.includes('class="opt-list check"'));
assert.deepStrictEqual([...h.matchAll(/class="opt-row (opt-\w+)"/g)].map((m) => m[1]), ["opt-wrong", "opt-hit", "opt-ok", "opt-miss"]);
assert.strictEqual((h.match(/class="opt-truth t"/g) || []).length, 2);
assert.ok(h.includes('class="mark mid"'));
assert.ok(h.includes("no a") && h.includes("no c"));

// ---- questions à barème : ancien quiz = tiroir, content_style 2 = explication directe
const oq = { id: "B1", type: "open", points: 3, prompt: "Explain.", explanation: "FULL EXPLANATION", answer: { model_answer: "MODEL ANSWER",
  rubric: [{ id: "r1", points: 1, criterion: "first" }, { id: "r2", points: 2, criterion: "second" }] } };
const graded = { claude: { criteria: ["r1"], partial: { r2: 0.5 }, feedback: "Good start." }, result: { score: 2, max: 3, pending: 0, rubric_by: "claude" } };
h = render(oq, { text: "my answer" }, graded);
assert.ok(h.includes('class="dw"') && h.includes("MODEL ANSWER") && h.includes("FULL EXPLANATION") && h.includes(">Model answer<"), "ancien quiz inchangé");
assert.ok(!h.includes("sg-label"));
h = render(oq, { text: "my answer" }, graded, { contentStyle: 1 });
assert.ok(h.includes('class="dw"'));
h = render(oq, { text: "my answer" }, graded, { contentStyle: 2 });
assert.ok(!h.includes('class="dw"') && !h.includes("MODEL ANSWER") && !h.includes("Model answer"), "pas de tiroir ni de réponse modèle");
assert.ok(h.includes('<div class="sg-label">Correction</div><div class="md expl">'), "explication directe sous un libellé");
assert.ok(h.includes("FULL EXPLANATION"));
// style 2 sans explication : on garde la réponse modèle repliée plutôt que de ne rien montrer
h = render({ ...oq, explanation: "" }, { text: "x" }, graded, { contentStyle: 2 });
assert.ok(h.includes("MODEL ANSWER") && h.includes(">Model answer<"));

// ---- demi-points : ✓ / ½ / ✗, points et badge de la carte
h = render(oq, { text: "my answer" }, graded);
assert.ok(h.includes('<span class="tick ok" role="img" aria-label="correct">✓</span>'));
assert.ok(h.includes('<span class="tick half" role="img" aria-label="half credit">½</span>'));
assert.ok(h.includes('<span class="cp">1 / 2 pts</span>'));
assert.ok(h.includes('<span class="cp">1 pt</span>'));
assert.ok(h.includes('class="mark mid"') && h.includes("2 / 3"));
const noPartial = { ...graded, claude: { criteria: ["r1"], feedback: "Good start." }, result: { score: 1, max: 3, pending: 0, rubric_by: "claude" } };
h = render(oq, { text: "my answer" }, noPartial);
assert.ok(!h.includes("tick half") && h.includes('<span class="tick ko" role="img" aria-label="incorrect">✗</span>') && h.includes("0 / 2 pts"));
// 1.5 / 3 : badge ambre
h = render({ ...oq, answer: { ...oq.answer, rubric: [{ id: "r1", points: 1.5, criterion: "a" }, { id: "r2", points: 1.5, criterion: "b" }] } },
  { text: "t" }, { claude: { criteria: ["r1"], partial: {} }, result: { score: 1.5, max: 3, pending: 0, rubric_by: "claude" } });
assert.ok(h.includes('class="mark mid"') && h.includes("1.5 / 3"));
// pas encore noté : ○ et aucune demi-marque
h = render(oq, { text: "my answer" }, { result: { score: 0, max: 3, pending: 3 } });
assert.ok(h.includes('class="tick na"') && !h.includes("tick half"));
// réponse vide : aucune ligne de critère (comme avant)
h = render(oq, {}, { result: { score: 0, max: 3, pending: 0, rubric_by: "empty" } });
assert.ok(!h.includes('class="tick'));

// ---- vrai / faux justifié : même carte
const tq = { id: "A3", type: "tf", points: 3, prompt: "T/F?", explanation: "TF EXPLANATION",
  answer: { value: true, verdict_points: 1, justify: { model_answer: "TF MODEL", rubric: [{ id: "r1", points: 1, criterion: "c1" }, { id: "r2", points: 1, criterion: "c2" }] } } };
const tg = { auto: { score: 1, correct: true }, claude: { criteria: ["r1"], partial: { r2: 0.5 } }, result: { score: 2.5, max: 3, pending: 0, rubric_by: "claude" } };
h = render(tq, { value: true, text: "because" }, tg, { contentStyle: 2 });
assert.ok(!h.includes("TF MODEL") && h.includes("TF EXPLANATION") && h.includes(">Correction<"));
assert.ok(h.includes("0.5 / 1 pt"), "demi-point sur un critère d'1 point");
h = render(tq, { value: true, text: "because" }, tg);
assert.ok(h.includes("TF MODEL") && h.includes(">Model answer<"));

// ---- les autres types ne changent pas
const nq = { id: "A4", type: "numeric", points: 1, prompt: "n?", explanation: "NUM EXPL", answer: { value: 0.25, tolerance: 0.01 } };
h = render(nq, { raw: "0,3" }, { auto: { correct: false }, result: { score: 0, max: 1, pending: 0 } });
assert.ok(h.includes("Expected: ") && h.includes("NUM EXPL") && h.includes('class="a"') && h.includes("0,3"));
process.stdout.write("ok");
"""


@unittest.skipUnless(NODE, "node absent")
class TestResultCardPure(unittest.TestCase):
    def test_pure_helpers(self):
        res = run_node(PURE)
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_card_render_with_fake_dom(self):
        res = run_node(RENDER)
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)


class TestResultCardSource(unittest.TestCase):
    """Contrôles de texte sur app.js / style.css (utiles aussi quand node est absent)."""

    def test_grade_sig_includes_partial(self):
        m = re.search(r"const gradeSig = \(g\) => (.+);", APP_SRC)
        self.assertIsNotNone(m)
        self.assertIn("g?.claude?.partial", m.group(1))
        # la signature garde les trois champs d'avant : critères, retour, résultat
        for part in ("g?.result", "g?.claude?.criteria", "g?.claude?.feedback"):
            self.assertIn(part, m.group(1))

    def test_content_style_reaches_the_card(self):
        self.assertIn("contentStyle: quiz.content_style", APP_SRC)
        self.assertIn("correctionMode(q, opts.contentStyle)", APP_SRC)

    def test_old_partial_option_display_is_gone(self):
        self.assertNotIn("Why the other options are wrong", APP_SRC)
        self.assertNotIn("ratio < 0.999", APP_SRC)

    def test_css_rules_exist(self):
        css = STYLE_CSS.read_text(encoding="utf-8")
        for sel in (".tick.half", ".opt-row", ".opt-hit", ".opt-wrong", ".opt-miss", ".opt-truth", ".opt-fb", ".sr-only", ".sg-label"):
            self.assertIn(sel, css, sel)
        # le verdict d'une option ne passe jamais par les classes globales .ok / .ko / .mid (couleur de texte)
        self.assertNotRegex(APP_SRC, r'class: `opt-row (ok|ko|mid)')

    def test_src_block_keeps_text_fallback(self):
        """Le bloc .src garde la structure de la fondation et son repli texte « Reread ».

        Les slides cliquables (slides.js) remplacent le span .reread par des pastilles, mais seulement
        quand les slides sont disponibles : sans manifest ni deck, le texte « Reread: … » doit rester
        affiché tel quel (titres et pages), avec la ligne « Theme: » au-dessus.
        """
        self.assertIn('card.append(el("p", { class: "src" },', APP_SRC)
        self.assertIn('opts.themeLink ? el("span", {}, "Theme: ", opts.themeLink) : null,', APP_SRC)
        # le hook des slides s'accroche au span .reread ; son contenu texte reste le repli
        # un titre qui contient du TeX ($\\sigma$-algebra) est affiché en texte (plainTeX), jamais en TeX brut
        self.assertIn('el("span", { class: "reread" }, `Reread: ${heads.map(plainTeX).join("; ")}', APP_SRC)
        self.assertIn('${ref.pages ? (heads.length ? ` (${ref.pages})` : ref.pages) : ""}', APP_SRC)


if __name__ == "__main__":
    unittest.main()
