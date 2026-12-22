"""assets/cheatsheet.js sous node : sélection → Markdown (DOM minimal maison), feuille → HTML, cours et source d'un extrait,
messages de job, source TeX des formules KaTeX (vendor/katex). Aucun navigateur.

    python3 -m unittest discover -s tests -p 'test_cheatsheet_js.py'
"""
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "assets"
NODE = shutil.which("node")


def node(*args):
    return subprocess.run([NODE, *args], capture_output=True, text=True, timeout=60)


# DOM minimal : nodeType, nodeName, childNodes, nodeValue, getAttribute — rien d'autre.
DOM = r"""
const assert = require("assert");
const cs = require(process.argv[1]);
const T = (v) => ({ nodeType: 3, nodeValue: v });
const E = (name, attrs, ...kids) => ({ nodeType: 1, nodeName: name.toUpperCase(), childNodes: kids.map((k) => (typeof k === "string" ? T(k) : k)),
  getAttribute: (a) => (attrs && Object.hasOwn(attrs, a) ? attrs[a] : null) });
const F = (...kids) => ({ nodeType: 11, nodeName: "#document-fragment", childNodes: kids.map((k) => (typeof k === "string" ? T(k) : k)) });
const md = (...kids) => cs.selectionToMarkdown(F(...kids));
"""

SELECTION = DOM + r"""
// ---- texte, paragraphes, espaces
assert.strictEqual(md("  Hello \n  world  "), "Hello world");
assert.strictEqual(md(E("p", {}, "First   paragraph."), E("p", {}, "Second\u00a0one.")), "First paragraph.\n\nSecond one.");
assert.strictEqual(md(E("div", {}, E("div", {}, "a"), E("div", {}, "b"))), "a\n\nb");
assert.strictEqual(md("a", E("br"), "b"), "a\nb");
assert.strictEqual(md(), "");
assert.strictEqual(md("   \n\t "), "");
assert.strictEqual(md(E("p", {}, " "), E("p", {}, "")), "");
assert.strictEqual(cs.selectionToMarkdown(T("  just text ")), "just text");                    // un nœud texte seul
assert.strictEqual(cs.selectionToMarkdown(E("span", {}, "x", E("span", {}, " y"))), "x y");

// ---- gras, italique, code, surlignage
assert.strictEqual(md("Use ", E("strong", {}, "momentum"), " and ", E("em", {}, "decay"), " with ", E("code", {}, "lr=0.1"), "."),
  "Use **momentum** and *decay* with `lr=0.1`.");
assert.strictEqual(md(E("b", {}, " padded "), "x"), " **padded** x".trim());
assert.strictEqual(md(E("strong", {}, "")), "");
assert.strictEqual(md(E("mark", {}, "key")), "==key==");
assert.strictEqual(md(E("code", {}, "a`b")), "`` a`b ``");
assert.strictEqual(md(E("h3", {}, "Heading")), "**Heading**");
assert.strictEqual(md(E("pre", {}, E("code", {}, "x = 1\n  y = 2\n"))), "```\nx = 1\n  y = 2\n```");

// ---- carte de question : l'en-tête (id, type, points, note) n'est pas du contenu et ne se colle pas à l'énoncé
const head = E("div", { class: "q-head" }, E("b", { class: "qid" }, "A2"), E("small", { class: "qtype" }, "single choice · 1 pt"),
  E("span", { class: "q-side" }, E("span", { class: "hint-count", hidden: "" }, ""), E("span", { class: "mark ok" }, "1 / 1")));
assert.strictEqual(md(E("section", { class: "qq type-single", id: "A2" }, head, E("div", { class: "md q" }, E("p", {}, "Tech question about momentum.")))),
  "Tech question about momentum.");
assert.strictEqual(md(E("div", { class: "q-head" }, E("b", {}, "B3"), E("small", {}, "open · 2 pts")), "kept"), "kept");   // sélection partielle : en-tête coupé

// ---- carte de correction d'un QCM : le texte réservé aux lecteurs d'écran et la légende des pastilles Vrai / Faux (aria-hidden,
// donc absentes) ne sont pas du contenu : ils partaient à Claude (« not chosen, incorrect. », « True = a correct option … »)
const optRow = (id, text, sr, truth) => E("div", { class: "opt-row opt-ok", role: "listitem" }, E("span", { class: "sr-only" }, `${sr}. `),
  E("span", { class: "opt-box", "aria-hidden": "true" }), E("div", { class: "opt-body" }, E("div", { class: "opt-text" }, E("b", {}, `${id}) `), E("span", { class: "md" }, text))),
  E("span", { class: "opt-side", "aria-hidden": "true" }, E("span", { class: `opt-truth ${truth === "True" ? "t" : "f"}` }, truth)));
assert.strictEqual(md(E("div", { class: "a a-opts" }, E("div", { class: "l" }, "Your answer"),
  E("div", { class: "opt-list check", role: "list" }, optRow("a", "Alpha", "not chosen, incorrect", "False"), optRow("b", "Beta", "chosen, correct", "True")),
  E("p", { class: "opt-legend" }, E("b", {}, "True"), " = a correct option · ", E("b", {}, "False"), " = not a correct option"))),
  "Your answer\n\n**a)** Alpha\n\n**b)** Beta *(correct option)*");      // la pastille True est aria-hidden : l'option juste le dit en clair
// option juste avec son retour : le marqueur est sur la ligne de l'option, pas sur celle du retour
assert.strictEqual(md(E("div", { class: "opt-row opt-miss" }, E("div", { class: "opt-body" }, E("div", { class: "opt-text" }, E("b", {}, "c) "), "Gamma"),
  E("div", { class: "opt-fb md" }, "Because it is a ratio.")), E("span", { class: "opt-side", "aria-hidden": "true" }, E("span", { class: "opt-truth t" }, "True")))),
  "**c)** Gamma *(correct option)*\n\nBecause it is a ratio.");
// sélection partielle qui ne couvre pas la pastille : aucun marqueur (jamais une option fausse présentée comme juste)
assert.strictEqual(md(E("div", { class: "opt-row opt-miss" }, E("div", { class: "opt-body" }, E("div", { class: "opt-text" }, E("b", {}, "c) "), "Gamma")))), "**c)** Gamma");
assert.strictEqual(md(E("div", { class: "opt-row opt-ok" }, E("div", { class: "opt-body" }, E("div", { class: "opt-text" }, E("b", {}, "d) "), "Delta")),
  E("span", { class: "opt-side", "aria-hidden": "true" }, E("span", { class: "opt-truth f" }, "False")))), "**d)** Delta");
assert.strictEqual(md(E("span", { class: "sr-only" }, "screen reader only"), "kept"), "kept");

// ---- carte entière d'une question ouverte : le compteur de mots du champ de réponse (« 0 / 130 words ») est de l'interface, pas du contenu
assert.strictEqual(md(E("section", { class: "qq type-open", id: "B1" }, E("div", { class: "md q" }, E("p", {}, "Explain overfitting.")),
  E("textarea", {}), E("div", { class: "counter" }, "0 / 130 words"))), "Explain overfitting.");
assert.strictEqual(md(E("div", { class: "counter" }, "12 / 130 words"), "kept"), "kept");

// ---- en-tête de cours : replaceChildren(...liste) écrit « null » pour un null (bannière « archivé » facultative de courseHead)
const A = E("a", {}, "Home"), H1 = E("h1", {}, "T");
assert.deepStrictEqual(cs.compact([A, null, H1, false, undefined, ""]), [A, H1]);
assert.deepStrictEqual(cs.compact([]), []);
assert.deepStrictEqual(cs.compact(null), []);
assert.deepStrictEqual(cs.compact(undefined), []);

// ---- listes
assert.strictEqual(md(E("ul", {}, E("li", {}, "one"), E("li", {}, "two"))), "- one\n- two");
assert.strictEqual(md(E("ol", {}, E("li", {}, "a"), E("li", {}, "b"))), "1. a\n2. b");
assert.strictEqual(md(E("ol", { start: "3" }, E("li", {}, "c"))), "3. c");
assert.strictEqual(md(E("ul", {}, E("li", {}, "top", E("ul", {}, E("li", {}, "nested"), E("li", {}, "nested 2"))), E("li", {}, "next"))),
  "- top\n  - nested\n  - nested 2\n- next");
assert.strictEqual(md("Intro", E("ul", {}, E("li", {}, E("p", {}, "para"), E("p", {}, "more"))), "Outro"), "Intro\n\n- para more\n\nOutro");
assert.strictEqual(md(E("li", {}, "cut item"), E("li", {}, "next")), "- cut item\n- next");   // sélection coupée : LI sans UL

// ---- tableaux
assert.strictEqual(md(E("table", {}, E("thead", {}, E("tr", {}, E("th", {}, "Cost"), E("th", {}, "Price"))),
  E("tbody", {}, E("tr", {}, E("td", {}, "10"), E("td", {}, "a|b"))))), "| Cost | Price |\n| --- | --- |\n| 10 | a\\|b |");

// ---- éléments ignorés
assert.strictEqual(md("Q1 ", E("button", {}, "💡 Hint"), E("span", { "aria-hidden": "true" }, "💬"), E("span", { hidden: "" }, "secret"),
  E("span", { style: "display: none" }, "hidden"), E("script", {}, "evil()"), E("style", {}, "p{}"), " end"), "Q1 end");
assert.strictEqual(md(E("label", { class: "opt" }, E("input", { type: "radio" }), E("span", {}, E("b", {}, "a) "), "an option"))), "**a)** an option");

// ---- KaTeX : source TeX depuis l'annotation MathML, sinon data-tex, jamais le texte doublé
const mathml = (tex) => E("span", { class: "katex-mathml" }, E("math", {}, E("semantics", {}, E("mrow", {}, E("mi", {}, "x"), E("mo", {}, "=")),
  E("annotation", { encoding: "application/x-tex" }, tex))));
const html = E("span", { class: "katex-html", "aria-hidden": "true" }, E("span", {}, "x"), E("span", {}, "="), E("span", {}, "y"));
assert.strictEqual(md("Let ", E("span", { class: "katex" }, mathml("x = \\frac{a}{b}"), html), " hold."), "Let $x = \\frac{a}{b}$ hold.");
assert.strictEqual(md("Let ", E("span", { class: "katex", "data-tex": "w_t \\to w^*" }, html), " hold."), "Let $w_t \\to w^*$ hold.");
assert.strictEqual(md("Update:", E("span", { class: "katex-display" }, E("span", { class: "katex" }, mathml("w \\leftarrow w - \\gamma g"), html)), "done"),
  "Update:\n\n$$w \\leftarrow w - \\gamma g$$\n\ndone");
assert.strictEqual(md(E("span", { class: "math-display" }, E("span", { class: "katex-display" }, E("span", { class: "katex", "data-tex": "a^2" }, html)))), "$$a^2$$");
assert.strictEqual(md(E("span", { class: "katex" }, html)), "x=y");                           // aucune source : le texte visible, une seule fois
assert.strictEqual(md(E("span", { class: "katex" }, mathml(" \\alpha "), html)), "$\\alpha$");
assert.strictEqual(md(E("p", {}, "Is ", E("code", { class: "tex" }, "$\\beta$"), " small?")), "Is $\\beta$ small?");   // repli sans KaTeX
assert.strictEqual(md(E("span", { class: "katex-mathml" }, "orphan mathml")), "");
// formule dans une puce
assert.strictEqual(md(E("ul", {}, E("li", {}, "Rule ", E("span", { class: "katex", "data-tex": "p \\leq 1" }, html)))), "- Rule $p \\leq 1$");

// ---- une feuille de quiz réaliste : énoncé + options
assert.strictEqual(md(E("div", { class: "prompt" }, E("p", {}, "Which is the ", E("em", {}, "update"), " with step ", E("span", { class: "katex", "data-tex": "\\gamma" }, html), "?")),
  E("div", { class: "opts" }, E("label", {}, E("input", {}), E("b", {}, "a) "), "plus"), E("label", {}, E("input", {}), E("b", {}, "b) "), "minus"))),
  "Which is the *update* with step $\\gamma$?\n\n**a)** plus\n\n**b)** minus");

// ---- `$` littéral : un `$` nu du DOM est un signe dollar, jamais du TeX. Recopié tel quel il ouvrirait une formule
// (« ($30 bn) … $33 bn » devenait du TeX dans la feuille) : il reste échappé `\$`, comme dans quiz.json.
assert.strictEqual(md("cost ($30 bn) vs $33 bn"), "cost (\\$30 bn) vs \\$33 bn");
assert.strictEqual(cs.selectionToMarkdown(T("$5")), "\\$5");
assert.strictEqual(md(E("p", {}, "Pay ", E("strong", {}, "$30"), " now, ", E("em", {}, "$1,5 m"), ".")), "Pay **\\$30** now, *\\$1,5 m*.");
assert.strictEqual(md(E("ul", {}, E("li", {}, "fee $2"), E("li", {}, "cap $9"))), "- fee \\$2\n- cap \\$9");
assert.strictEqual(md(E("table", {}, E("tr", {}, E("th", {}, "Item"), E("th", {}, "Cost")), E("tr", {}, E("td", {}, "A"), E("td", {}, "$30 bn")))),
  "| Item | Cost |\n| --- | --- |\n| A | \\$30 bn |");
assert.strictEqual(md("a ", E("span", { class: "katex", "data-tex": "x" }, html), " costs $3"), "a $x$ costs \\$3");     // formule : TeX brut ; texte autour : échappé
assert.strictEqual(md(E("code", {}, "echo $HOME"), " and ", E("pre", {}, E("code", {}, "x=$1"))), "`echo $HOME` and\n\n```\nx=$1\n```");   // code : tel quel
assert.strictEqual(md(E("span", { class: "katex" }, E("span", { class: "katex-html" }, "$5"))), "\\$5");             // formule sans source : texte visible, `$` échappé
assert.strictEqual(md(E("p", {}, "Is ", E("code", { class: "tex" }, "$\\beta$"), " worth $4?")), "Is $\\beta$ worth \\$4?");

// ---- source d'une carte : « Theme: … » et « Reread: … » sont deux lignes de l'extrait envoyé (pas collées en une phrase)
assert.strictEqual(md(E("p", { class: "src" }, E("span", {}, "Theme: ", E("a", {}, "Introduction to machine learning")), E("span", { class: "reread" }, "Reread: What machine learning is (p12)"))),
  "Theme: Introduction to machine learning\nReread: What machine learning is (p12)");
assert.strictEqual(md(E("p", { class: "src" }, E("span", { class: "reread" }, "Reread: p3"))), "Reread: p3");                  // une seule ligne
// Balisage RÉEL de slides.js (chipNode / decorate) : « Reread: » + des <button class="sl-chip"> (ignorés comme tout bouton avant : la
// ligne partait en « Reread: » tout court dès que la bibliothèque de slides était là). Texte visible conservé, séparateur « · » compris.
const chip = (head, pages, off) => E("button", { type: "button", class: `sl-chip${off ? " sl-off" : ""}`, title: "Lecture 1 › Optimization (p6–8) — open the slides" },
  E("span", { class: "sl-ic", "aria-hidden": "true" }), head ? E("span", { class: "sl-t" }, head) : "",
  head && pages ? E("span", { class: "sl-sep", "aria-hidden": "true" }, "·") : "", pages ? E("span", { class: "sl-p" }, pages) : "");
const reread = E("span", { class: "reread", "data-slides": "1" }, "Reread: ", chip("Optimization", "p6–8"), " ", chip("", "p10–13", true), " ", E("span", { class: "sl-chip plain" }, "loss p14"));
assert.strictEqual(md(reread), "Reread: Optimization · p6–8 p10–13 loss p14");
assert.strictEqual(md(E("p", { class: "src" }, E("span", {}, "Theme: ", E("a", {}, "Gradient descent")), reread)),
  "Theme: Gradient descent\nReread: Optimization · p6–8 p10–13 loss p14");
assert.strictEqual(md(E("p", {}, "answer text"), E("p", { class: "src" }, E("span", {}, "Theme: T"), E("span", {}, "Reread: x (p1)"))),
  "answer text\n\nTheme: T\nReread: x (p1)");

// ---- éléments voisins sans rien entre eux : boîtes distinctes à l'écran, séparées par une espace dans le Markdown
assert.strictEqual(md(E("div", { class: "k" }, E("span", { class: "tick ok" }, "✓"), E("span", {}, E("b", {}, "c) "), E("span", { class: "md" }, "Training: audio")),
  E("span", { class: "cp" }, "0 / 1 pt"))), "✓ **c)** Training: audio 0 / 1 pt");
assert.strictEqual(md(E("li", {}, E("span", {}, "one"), E("span", {}, "two"))), "- one two");
assert.strictEqual(md(E("b", {}, "a"), E("i", {}, "b")), "**a** *b*");
assert.strictEqual(md("a", E("b", {}, "b"), "c"), "a**b**c");                       // un nœud texte contre l'élément : rien n'est ajouté
assert.strictEqual(md(E("b", {}, "a"), " ", E("i", {}, "b")), "**a** *b*");
assert.strictEqual(md(E("span", {}, "x"), E("button", {}, "Hint"), E("span", {}, "y")), "x y");   // un élément ignoré entre deux : une seule espace
assert.strictEqual(md(E("p", {}, "p"), E("p", {}, "q")), "p\n\nq");                          // blocs : séparés par une ligne vide, pas d'espace en plus
process.stdout.write("ok");
"""

HTML = DOM + r"""
const app = require(process.argv[2]);
const h = { md: app.md, mdInline: (s) => { const x = app.md(s); return /^<p>[\s\S]*<\/p>$/.test(x) && x.indexOf("<p>", 1) < 0 ? x.slice(3, -4) : x; }, esc: app.esc };
const sheet = (s) => cs.sheetToHtml(s, h);

// titres, sommaire, identifiants stables et uniques
let r = sheet("## Gradient descent\n- step $\\gamma$\n\n## Losses\ntext **bold**\n\n## Losses\nagain\n\n### Detail\n# Top");
assert.deepStrictEqual(r.toc.map((t) => [t.id, t.level, t.text]), [["cs-gradient-descent", 2, "Gradient descent"], ["cs-losses", 2, "Losses"],
  ["cs-losses-2", 2, "Losses"], ["cs-top", 1, "Top"]]);
assert.ok(r.html.includes('<h2 id="cs-gradient-descent" class="cs-h">Gradient descent</h2>'));
assert.ok(r.html.includes('<h3 id="cs-detail" class="cs-h">Detail</h3>'));
assert.ok(r.html.includes("<p>text <strong>bold</strong></p>"));
assert.ok(!r.html.includes("## "));

// puces imbriquées, numérotées, continuation, ligne vide entre puces
r = sheet("- a\n  - a1\n  - a2\n- b\n\n- c\n1. one\n2) two\n- long item\n   continued");
assert.strictEqual(r.html, "<ul><li>a<ul><li>a1</li><li>a2</li></ul></li><li>b</li><li>c</li></ul><ol><li>one</li><li>two</li></ol><ul><li>long item continued</li></ul>");
assert.strictEqual(sheet("  - indented first\n- back").html, "<ul><li>indented first</li></ul><ul><li>back</li></ul>");

// `$$` jamais refermé : une ligne ordinaire, la suite (titres, puces) se lit normalement et reste dans le sommaire
r = sheet("## A\n$$\nx\n## B\n- b");
assert.deepStrictEqual(r.toc.map((t) => t.text), ["A", "B"]);
assert.ok(r.html.includes('<h2 id="cs-b" class="cs-h">B</h2>') && r.html.includes("<ul><li>b</li></ul>"), r.html);
r = sheet("## A\n$$ unfinished\n\n## B\ntext\n## C\n$$y$$");
assert.deepStrictEqual(r.toc.map((t) => t.text), ["A", "B", "C"]);
r = sheet("$$\nx\n```\ncode\n```\n## B");                                          // clôture de code avant la fermeture : pas un bloc de formule
assert.deepStrictEqual(r.toc.map((t) => t.text), ["B"]);
assert.ok(r.html.includes('<pre class="cs-code"><code>code</code></pre>'), r.html);
// un bloc refermé reste un seul bloc, même avec une ligne vide dedans ; un `$$` fermé plus loin ne compte qu'une fois
r = sheet("## A\n$$\na\n\nb\n$$\n## B");
assert.deepStrictEqual(r.toc.map((t) => t.text), ["A", "B"]);
assert.strictEqual((r.html.match(/math-display/g) || []).length, 1, r.html);
// `\$` : signe dollar littéral, ni formule ni caractère parasite
r = sheet("## Cost\n- legal cost (\\$30 bn) vs \\$33 bn, and $x^2$");
assert.ok(r.html.includes("(<span") === false && r.html.includes("legal cost ($30 bn) vs $33 bn"), r.html);
assert.strictEqual((r.html.match(/class="tex"|class="katex"/g) || []).length, 1, r.html);

// tableau, formule hors texte sur plusieurs lignes, code
r = sheet("| a | b |\n| --- | --- |\n| 1 | 2 |\n\n$$\nx = 1\n$$\n\n```\n<b>raw</b>\n```");
assert.ok(r.html.includes("<table>"));
assert.ok(r.html.includes("math-display") || r.html.includes("tex"));
assert.ok(r.html.includes('<pre class="cs-code"><code>&lt;b&gt;raw&lt;/b&gt;</code></pre>'));

// XSS : rien de ce que contient la feuille n'est injecté tel quel
r = sheet('## <img src=x onerror=alert(1)>\n- <script>alert(1)</script> [x](javascript:alert(1))\n<iframe src="//evil"></iframe>\n```\n<script>x</script>\n```');
assert.ok(!/<(?:img|script|iframe)\b/i.test(r.html.replace(/<pre class="cs-code">[\s\S]*<\/pre>/, "")), r.html);
assert.ok(!/<script/i.test(r.html), r.html);
assert.ok(!/onerror=/.test(r.html.replace(/&lt;[^]*?&gt;/g, "")), r.html);
assert.ok(!r.toc.some((t) => /<img/.test(t.html)));
assert.ok(r.html.includes("&lt;img src=x onerror=alert(1)&gt;"));

// titres : fermeture `#`, espaces de bord, texte vide, niveaux
r = sheet("# Top #\n##   Spaced   ##  \n### C#\n#### Four\n####### seven\n#nospace\n## ###\n## ");
assert.deepStrictEqual(r.toc.map((t) => [t.level, t.text]), [[1, "Top"], [2, "Spaced"]]);
assert.ok(r.html.includes('<h3 id="cs-c" class="cs-h">C</h3>') && r.html.includes('<h4 id="cs-four" class="cs-h">Four</h4>'), r.html);
assert.ok(!r.html.includes("<h2 id=\"cs-section\"") && r.html.includes("####### seven") && r.html.includes("#nospace"), r.html);

// une longue suite d'espaces ne fige pas l'onglet : le regex de titre était cubique (≈ 1 s à 1 600 espaces, des heures à 8 000 :
// un extrait peut en contenir 8 000) et celui de la ligne `|---|` de md() l'était aussi ; l'ancien code dépasse l'échéance du test
const sp = " ".repeat(8000);
const t0 = Date.now();
sheet("## Notes\n- ok\n\n# a" + sp + "b\n\n## N" + sp + "#" + sp + "x");
sheet("a | b\n" + sp + "---" + sp + "|" + sp + "x");
sheet("a | b\n---" + sp + "x");
assert.ok(Date.now() - t0 < 2000, `${Date.now() - t0} ms`);
assert.ok(app.md("| a | b |\n|:---|---:|\n| 1 | 2 |").includes("<table>"));
assert.ok(app.md("a | b\n---|").includes("<table>") && !app.md("a | b\n--|").includes("<table>"));      // trois tirets au moins

// vide
assert.deepStrictEqual(sheet(""), { html: "", toc: [] });
assert.deepStrictEqual(sheet("\n \n"), { html: "", toc: [] });
assert.strictEqual(cs.slugify("Été : Ça marche ?"), "ete-ca-marche");
assert.strictEqual(cs.slugify("???"), "section");
process.stdout.write("ok");
"""

LOCATE = DOM + r"""
const courses = [{ slug: "ma1-corpstrat", name: "Corporate Strategy", key: "Ma1/CorpStrat" }, { slug: "ma1-ml", name: "ML", key: "Ma1/ML" }];
const quizzes = { "ma1-corpstrat-w04": [courses[0], {}], "ma1-ml-w01": [courses[1], {}] };
const nav = { findCourse: (s) => courses.find((c) => c.slug === s) || null, courseOfQuiz: (id) => quizzes[id] || null,
  courseByKey: (k) => courses.find((c) => c.key === k) || null };
const L = (o) => cs.locate({ nav, inChat: false, ...o });
// quiz en cours, correction, pages du cours
assert.deepStrictEqual(L({ page: { name: "take", ctx: { quiz_id: "ma1-corpstrat-w04", part: "core" } }, qid: "A5" }),
  { slug: "ma1-corpstrat", name: "Corporate Strategy", source: { where: "quiz", quiz_id: "ma1-corpstrat-w04", question_id: "A5" } });
assert.deepStrictEqual(L({ page: { name: "results", ctx: { attempt_id: "ma1-ml-w01@20260101-100000-2" } }, qid: "B12" }),
  { slug: "ma1-ml", name: "ML", source: { where: "correction", quiz_id: "ma1-ml-w01", attempt_id: "ma1-ml-w01@20260101-100000-2", question_id: "B12" } });
for (const name of ["course", "themes", "cheatsheet"]) {
  assert.deepStrictEqual(L({ page: { name, ctx: { slug: "ma1-ml" } } }), { slug: "ma1-ml", name: "ML", source: { where: "quiz" } }, name);
}
// pas de cours : pas d'entrée
assert.strictEqual(L({ page: { name: "index", ctx: {} } }), null);
assert.strictEqual(L({ page: { name: "unknown", ctx: {} } }), null);
assert.strictEqual(L({ page: { name: "take", ctx: { quiz_id: "inconnu" } } }), null);
assert.strictEqual(L({ page: { name: "course", ctx: { slug: "ma1-none" } } }), null);
assert.strictEqual(L({ page: null }), null);
assert.strictEqual(L({ page: { name: "results", ctx: { attempt_id: "pas-un-id" } } }), null);
// identifiant de question invalide ignoré
assert.strictEqual(L({ page: { name: "take", ctx: { quiz_id: "ma1-ml-w01" } }, qid: "Z9" }).source.question_id, undefined);
// chat : contexte de la conversation, jamais la page
const C = (chat, page) => L({ inChat: true, chat, page: page || { name: "course", ctx: { slug: "ma1-corpstrat" } } });
assert.deepStrictEqual(C({ kind: "question", attempt_id: "ma1-ml-w01@20260101-100000", question_id: "A3" }),
  { slug: "ma1-ml", name: "ML", source: { where: "chat", quiz_id: "ma1-ml-w01", attempt_id: "ma1-ml-w01@20260101-100000", question_id: "A3" } });
assert.deepStrictEqual(C({ kind: "hint", quiz_id: "ma1-corpstrat-w04", part: "core" }),
  { slug: "ma1-corpstrat", name: "Corporate Strategy", source: { where: "chat", quiz_id: "ma1-corpstrat-w04" } });
assert.deepStrictEqual(C({ kind: "course", course_key: "Ma1/ML" }), { slug: "ma1-ml", name: "ML", source: { where: "chat" } });
assert.deepStrictEqual(C({ kind: "theme", course_key: "Ma1/CorpStrat", theme_id: "x" }), { slug: "ma1-corpstrat", name: "Corporate Strategy", source: { where: "chat" } });
assert.strictEqual(C({ kind: "general" }), null);                 // chat général sur la page d'un cours : pas le cours de la page
assert.strictEqual(C(null), null);
assert.strictEqual(C({ kind: "course", course_key: "Ma1/Unknown" }), null);
// messages de fin de job
assert.deepStrictEqual(cs.doneMessage({ state: "done", changed: true, section: "Gradient descent" }), { text: "Added to “Gradient descent”", canUndo: true });
assert.deepStrictEqual(cs.doneMessage({ state: "done", changed: true, section: null }), { text: "Added to the cheat sheet", canUndo: true });
assert.strictEqual(cs.doneMessage({ state: "done", changed: false, section: "X" }).canUndo, false);
assert.match(cs.doneMessage({ state: "done", changed: true, fallback: true, section: "Inbox" }).text, /Inbox/);
// data-tex : échappé, une seule fois, seulement sur la formule
assert.strictEqual(cs.withSource('<span class="katex"><span class="katex-html">x</span></span>', 'a<b & "c"'),
  '<span class="katex" data-tex="a&lt;b &amp; &quot;c&quot;"><span class="katex-html">x</span></span>');
assert.strictEqual(cs.withSource('<span class="katex-display"><span class="katex">x</span></span>', "x"),
  '<span class="katex-display"><span class="katex" data-tex="x">x</span></span>');
assert.strictEqual(cs.withSource('<span class="katex-error">bad</span>', "x"), '<span class="katex-error">bad</span>');
// la source TeX n'est jamais un motif de remplacement : $&, $$, $` et $' restent tels quels (échappés)
const wrap = (src) => cs.withSource('<span class="katex"><span class="katex-html">x</span></span>', src);
assert.strictEqual(wrap("a$&b"), '<span class="katex" data-tex="a$&amp;b"><span class="katex-html">x</span></span>');
assert.strictEqual(wrap("p$$q"), '<span class="katex" data-tex="p$$q"><span class="katex-html">x</span></span>');
assert.strictEqual(wrap("a$`b$'c"), '<span class="katex" data-tex="a$`b$\'c"><span class="katex-html">x</span></span>');
assert.strictEqual(cs.MAX_TEXT, 8000);
process.stdout.write("ok");
"""

# Vraie sortie de KaTeX (vendor) : l'annotation n'existe PAS avec output "html" (celui d'app.js) ; data-tex la remplace.
KATEX = DOM + r"""
const katex = require(process.argv[2]);
const fs = require("fs");
const html = (src, display) => katex.renderToString(src, { displayMode: display, throwOnError: false, output: "html" });
assert.ok(!html("x^2").includes("annotation"));
// mini-analyseur HTML → DOM maison, pour relire la vraie sortie de KaTeX
function parse(s) {
  const root = { nodeType: 11, nodeName: "#document-fragment", childNodes: [] };
  const stack = [root];
  const re = /<(\/?)([a-zA-Z][a-zA-Z0-9-]*)((?:\s+[a-zA-Z-:]+(?:="[^"]*")?)*)\s*(\/?)>|([^<]+)/g;
  let m;
  while ((m = re.exec(s))) {
    if (m[5] !== undefined) { stack[stack.length - 1].childNodes.push(T(m[5].replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&"))); continue; }
    if (m[1]) { stack.pop(); continue; }
    const attrs = {};
    for (const a of m[3].matchAll(/([a-zA-Z-:]+)(?:="([^"]*)")?/g)) attrs[a[1]] = (a[2] ?? "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
    const node = E(m[2], attrs);
    stack[stack.length - 1].childNodes.push(node);
    if (!m[4] && !["br", "img", "path", "line"].includes(m[2])) stack.push(node);
  }
  return root;
}
const patched = (src, display) => cs.withSource(html(src, display), src);
for (const tex of ["\\frac{a}{b} + \\sqrt{x}", "w_{t+1} = w_t - \\gamma \\nabla L(w_t)", "a < b \\land c > d", "\\text{say \"hi\"} \\& x"]) {
  assert.strictEqual(md(parse(`Let ${patched(tex, false)} be`)), `Let $${tex}$ be`, tex);
  assert.strictEqual(md(parse(patched(tex, true))), `$$${tex}$$`, tex);
}
// aller-retour avec le rendu de md() (repli code.tex, sans KaTeX) : un signe dollar littéral revient échappé, une formule revient en TeX
const app = require(process.argv[3]);
for (const src of ["cost (\\$30 bn) vs \\$33 bn", "paid \\$5 and $x^2$ later", "- fee \\$2 per $n$ items"]) {
  assert.strictEqual(md(parse(app.md(src))).replace(/^- /, ""), src.replace(/^- /, ""), src);
}
// et avec le rendu complet de KaTeX (htmlAndMathml) : l'annotation suffit, aucun texte doublé
const full = katex.renderToString("x^2 + y", { displayMode: false });
assert.ok(full.includes('encoding="application/x-tex"'));
assert.strictEqual(md(parse(full)), "$x^2 + y$");
process.stdout.write("ok");
"""


@unittest.skipUnless(NODE, "node absent")
class TestCheatsheetJs(unittest.TestCase):
    def run_node(self, script, *args):
        res = node("-e", script, str(ASSETS / "cheatsheet.js"), *args)
        self.assertEqual((res.returncode, res.stdout), (0, "ok"), res.stderr)

    def test_loads_without_dom(self):
        res = node("-e", "const m = require(process.argv[1]); process.stdout.write(Object.keys(m).sort().join());",
                   str(ASSETS / "cheatsheet.js"))
        self.assertEqual((res.returncode, res.stdout),
                         (0, "MAX_TEXT,compact,doneMessage,listHtml,locate,rangeMarkdown,selectionToMarkdown,sheetToHtml,slugify,texSource,withSource"), res.stderr)

    def test_selection_to_markdown(self):
        self.run_node(SELECTION)

    def test_range_markdown_inside_a_display_formula_stays_display(self):
        """Sélection exactement à l'intérieur d'une formule hors texte : l'ancêtre commun est le `.katex-display` lui-même,
        `closest(".katex")` ne le trouve pas, cloneContents perdait l'enveloppe et l'extrait partait en `$…$` au lieu de `$$…$$`."""
        self.run_node(DOM + r"""
// DOM minimal avec parent et closest (sélecteurs ".classe" et "tag.classe")
const tree = (name, attrs, ...kids) => {
  const n = E(name, attrs, ...kids);
  n.parentElement = null;
  n.classList = new Set(String((attrs && attrs.class) || "").split(/\s+/).filter(Boolean));
  n.closest = (sel) => {
    const [tag, cls] = sel.startsWith(".") ? [null, sel.slice(1)] : sel.split(".");
    for (let x = n; x; x = x.parentElement) if ((!tag || x.nodeName === tag.toUpperCase()) && x.classList && x.classList.has(cls)) return x;
    return null;
  };
  for (const k of n.childNodes) k.parentElement = n;
  return n;
};
const katex = (tex) => tree("span", { class: "katex", "data-tex": tex }, "x=y");
const display = tree("span", { class: "katex-display" }, katex("\\sum_{i=1}^n x_i"));
const inline = tree("span", { class: "katex", "data-tex": "a^2" }, "inline");
const para = tree("p", {}, "Sum: ", display, " done");
const range = (anc, frag) => ({ commonAncestorContainer: anc, cloneContents: () => frag });
const lost = F(E("span", { class: "katex", "data-tex": "\\sum_{i=1}^n x_i" }, "x=y"));      // cloneContents d'une sélection dans le conteneur : sans l'enveloppe
// 1. l'ancêtre commun EST le .katex-display (selectAllChildren) : $$…$$ (avant : $…$)
assert.strictEqual(cs.rangeMarkdown(range(display, lost)), "$$\\sum_{i=1}^n x_i$$");
// 2. l'ancêtre commun est dans le .katex (un morceau de la formule) : $$…$$ aussi
assert.strictEqual(cs.rangeMarkdown(range(display.childNodes[0].childNodes[0], lost)), "$$\\sum_{i=1}^n x_i$$");
assert.strictEqual(cs.rangeMarkdown(range(display.childNodes[0], lost)), "$$\\sum_{i=1}^n x_i$$");
// 3. une formule en ligne reste en ligne
assert.strictEqual(cs.rangeMarkdown(range(inline.childNodes[0], F())), "$a^2$");
// 4. la sélection englobe toute la formule hors texte (l'ancêtre commun est le paragraphe) : cloneContents garde l'enveloppe
assert.strictEqual(cs.rangeMarkdown(range(para, F(T("Sum: "), E("span", { class: "katex-display" }, E("span", { class: "katex", "data-tex": "z" }, "z")), T("done")))),
  "Sum:\n\n$$z$$\n\ndone");
// 5. hors formule : le fragment cloné
assert.strictEqual(cs.rangeMarkdown(range(para, F(T("just text")))), "just text");
process.stdout.write("ok");
""")

    def test_source_line_selection_keeps_one_line_per_box(self):
        """Glisser sur « Theme: … Reread: … » seulement : l'ancêtre commun est le `p.src`, cloneContents rend ses deux boîtes SANS lui et
        elles se recollaient en une phrase (même perte d'enveloppe que pour `.katex-display`)."""
        self.run_node(DOM + r"""
const tree = (name, attrs, ...kids) => {
  const n = E(name, attrs, ...kids);
  n.parentElement = null;
  n.closest = (sel) => {
    const [tag, cls] = sel.startsWith(".") ? [null, sel.slice(1)] : sel.split(".");
    for (let x = n; x; x = x.parentElement) {
      const has = String((x.getAttribute && x.getAttribute("class")) || "").split(/\s+/).includes(cls);
      if ((!tag || x.nodeName === tag.toUpperCase()) && has) return x;
    }
    return null;
  };
  for (const k of n.childNodes) k.parentElement = n;
  return n;
};
const range = (anc, frag) => ({ commonAncestorContainer: anc, cloneContents: () => frag });
const src = tree("p", { class: "src" }, tree("span", {}, "Theme: ", E("a", {}, "T")), tree("span", { class: "reread" }, "Reread: x (p1)"));
// 1. l'ancêtre commun est le p.src : deux lignes
assert.strictEqual(cs.rangeMarkdown(range(src, F(E("span", {}, "Theme: ", E("a", {}, "T")), E("span", { class: "reread" }, "Reread: x (p1)")))),
  "Theme: T\nReread: x (p1)");
// 2. sélection coupée (début de la 1re boîte, fin de la 2e) : toujours deux lignes
assert.strictEqual(cs.rangeMarkdown(range(src, F(E("span", {}, "me: T"), E("span", { class: "reread" }, "Reread: x")))), "me: T\nReread: x");
// 3. une seule boîte (l'ancêtre commun est le span) : une ligne, rien d'ajouté
assert.strictEqual(cs.rangeMarkdown(range(src.childNodes[1], F(T("Reread: x (p1)")))), "Reread: x (p1)");
// 4. le texte d'un autre paragraphe n'est pas touché
const p = tree("p", {}, "plain ", E("b", {}, "bold"));
assert.strictEqual(cs.rangeMarkdown(range(p, F(T("plain "), E("b", {}, "bold")))), "plain **bold**");
process.stdout.write("ok");
""")

    def test_sheet_to_html(self):
        self.run_node(HTML, str(ASSETS / "app.js"))

    def test_locate_and_messages(self):
        self.run_node(LOCATE)

    def test_real_katex_output(self):
        katex = ASSETS / "vendor" / "katex" / "katex.min.js"
        if not katex.exists():
            self.skipTest("KaTeX absent")
        self.run_node(KATEX, str(katex), str(ASSETS / "app.js"))

    def test_wiring_in_the_sources(self):
        """Contrôles de texte : ce qui ne se voit que dans le navigateur (menu, route, chat)."""
        js = (ASSETS / "cheatsheet.js").read_text(encoding="utf-8")
        app = (ASSETS / "app.js").read_text(encoding="utf-8")
        self.assertIn("words, courseHead },", app)                              # CQ.h.courseHead : la vraie en-tête de cours (statistiques, archivage)
        self.assertIn('compact(CQ.h.courseHead(c, "cheatsheet"))', js)          # jamais de null dans replaceChildren
        self.assertIn("root.replaceChildren(...headerNodes, ...compact(body))", js)               # l'en-tête est gardé pour être remplacé seul (nav:reload)
        self.assertIn("headerNodes = compact(courseHeader(CQ.nav.findCourse(slug) || c));", js)
        self.assertIn("if (CQ.ui && CQ.ui.contextMenu) CQ.ui.contextMenu.register(provide);", js)    # ui.js absent : la page reste
        self.assertIn("if (stopVisibility) stopVisibility();", js)              # un seul écouteur visibilitychange à la fois
        self.assertIn("keptEdits.get(slug)", js)                                # le texte non enregistré survit à un redessin
        for needle in ("CQ.ui.contextMenu.register(provide)", 'CQ.register("cheatsheet"', "patchKatex();", 'label: "Add to cheat sheet"',
                       "onSelect: () => addToSheet(found, text)", "cur: { slug: parts[1] }", "CQ.chat.context()"):
            self.assertIn(needle, js)
        self.assertNotIn("onClick: () => addToSheet", js)                      # ui.js appelle onSelect, pas onClick
        self.assertNotIn("contextmenu", js.replace("contextMenu", ""))        # un seul écouteur contextmenu global (ui.js)
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("toast(job.note", js)                                  # repli Inbox : un seul message (la raison est l'infobulle de la notification)
        self.assertIn('job.fallback && job.note ? job.note : ""', js)
        self.assertIn('apiUrl(slug, "/undo"), { revision: S.data.revision }', js)      # le bouton de la page envoie la révision affichée
        self.assertNotIn('"/undo"), {}', js)
        chat = (ASSETS / "chat.js").read_text(encoding="utf-8")
        self.assertIn("CQ.chat = { context:", chat)
        # les pages de cours (« course », « themes », « cheatsheet », ctx.slug) donnent au chat son contexte de cours, pas « general »
        self.assertIn('page.name === "course" || page.name === "themes" || page.name === "cheatsheet"', chat)
        self.assertIn("ctx.course_slug || ctx.slug", chat)
        self.assertIn("/assets/cheatsheet.js", (ASSETS / "app.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
