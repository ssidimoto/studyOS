"""Parties Concept / Approfondir : rendu Markdown (quiz.md, correction.md) et cohérence des alias app.js ↔ quizlib.

    python3 -m unittest discover -s tests -p 'test_parts_ui.py'
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))
import quizlib as ql  # noqa: E402
import render as rd  # noqa: E402

NOTE = HERE / "fixture-note.md"
APP_JS = SKILL / "assets" / "app.js"
QUIZ_PY = SKILL / "scripts" / "quiz.py"
NODE = shutil.which("node")


def fixture(language=None):
    quiz = json.loads((HERE / "fixture-quiz.json").read_text(encoding="utf-8"))
    info = ql.extract(NOTE, [1])
    quiz["source"].update({"note": str(NOTE), "ranges": info["ranges"], "sha256": info["sha256"]})
    if language:
        quiz["language"] = language
        for p in quiz["parts"]:
            p["title"], p["instructions"] = ql.PART_DEFAULTS[language][p["key"]]
    return quiz


def headings(md):
    """[(n° de ligne, niveau, texte)] hors blocs de code."""
    out, fence = [], False
    for i, line in enumerate(md.splitlines()):
        if line.startswith("```"):
            fence = not fence
            continue
        m = None if fence else re.match(r"^(#{1,6}) (.+)$", line)
        if m:
            out.append((i, len(m.group(1)), m.group(2)))
    return out


def nonblank_after(lines, i, n):
    return [line for line in lines[i + 1:] if line.strip()][:n]


def qids_between(md, start, end, level=3):
    return [text.split(" ")[0] for i, lvl, text in headings(md) if lvl == level and start < i < end]


class RenderCase(unittest.TestCase):
    def assertHierarchy(self, md):
        prev = 0
        for i, lvl, text in headings(md):
            self.assertLessEqual(lvl, prev + 1, f"ligne {i + 1} : « {text} » saute un niveau de titre")
            prev = lvl

    def part_starts(self, md, labels):
        """Lignes des titres de partie ; chacun doit être précédé d'une ligne horizontale isolée."""
        lines = md.splitlines()
        h1 = [(i, text) for i, lvl, text in headings(md) if lvl == 1]
        starts = []
        for label in labels:
            hits = [i for i, text in h1 if text == label]
            self.assertEqual(len(hits), 1, f"titre de niveau 1 « # {label} » attendu une fois : {h1}")
            i = hits[0]
            self.assertEqual((lines[i - 3], lines[i - 2], lines[i - 1]), ("", "---", ""),
                             f"« # {label} » doit suivre une ligne horizontale « --- » entourée de lignes vides")
            starts.append(i)
        self.assertEqual(starts, sorted(starts), "parties dans le désordre")
        self.assertEqual([i for i, line in enumerate(lines) if line == "---"], [i - 2 for i in starts],
                         "une ligne horizontale par partie, et aucune autre")
        return starts

    def stats_line(self, quiz, key):
        s = ql.part_summary(quiz)[key]
        return f"{s['questions']} questions · {s['points']:g} pts · ≈ {s['minutes']} min"


class TestQuizMd(RenderCase):
    def test_sections_order_and_demarcation(self):
        quiz = fixture()
        md = rd.quiz_md(quiz)
        lines = md.splitlines()
        self.assertEqual([text for _, lvl, text in headings(md) if lvl == 1],
                         [quiz["title"], "Part 1 — Concept", "Part 2 — Approfondir"])
        p1, p2 = self.part_starts(md, ["Part 1 — Concept", "Part 2 — Approfondir"])
        # bloc d'en-tête de chaque partie : chiffres, titre long en italique, instructions, puis les questions
        self.assertEqual(nonblank_after(lines, p1, 4), ["4 questions · 6 pts · ≈ 10 min",
                                                        "*Part 1 — Concept: definitions & notions*",
                                                        "Definitions and key results.", "## Questions"])
        self.assertEqual(nonblank_after(lines, p2, 4), ["3 questions · 9 pts · ≈ 15 min",
                                                        "*Part 2 — Approfondir: intuition & mastery*",
                                                        "Reason beyond the definitions.", "## Questions"])
        self.assertEqual(lines[p1 + 2], self.stats_line(quiz, "core"))
        self.assertEqual(lines[p2 + 2], self.stats_line(quiz, "deep"))
        # questions en ###, chacune sous sa partie, dans l'ordre du quiz
        self.assertEqual(qids_between(md, p1, p2), [q["id"] for q in quiz["questions"] if q["part"] == "core"])
        self.assertEqual(qids_between(md, p2, len(lines)), [q["id"] for q in quiz["questions"] if q["part"] == "deep"])
        self.assertEqual(qids_between(md, 0, p1), [])
        self.assertIn("### B3 · 4 pts", lines)
        self.assertIn("### A1 · 1 pt", lines)
        self.assertHierarchy(md)

    def test_no_key(self):
        for lang in (None, "fr"):
            quiz = fixture(lang)
            md = rd.quiz_md(quiz)
            T = rd.t(quiz)
            secrets = []
            for q in quiz["questions"]:
                secrets.append(q["explanation"])
                secrets += list((q.get("option_feedback") or {}).values())
                ans = q["answer"]
                for holder in (ans, ans.get("justify") or {}):
                    if holder.get("model_answer"):
                        secrets.append(holder["model_answer"])
                    secrets += [r["criterion"] for r in holder.get("rubric") or []]
            for s in secrets:
                self.assertNotIn(s.strip(), md)
            for marker in ("✅", "❌", f"{T['see']}{T['c']}", f"{T['theme']}{T['c']}", f"{T['skill']}{T['c']}",
                           f"{T['concepts']}{T['c']}", T["self_table"], T["answer_key"], T["model"], T["rubric"], T["explanation"]):
                self.assertNotIn(marker, md, lang)
            for _, lvl, text in headings(md):
                self.assertNotIn(" — " + T["key"], text, "clé dans un titre de question")
            self.assertNotIn("0.25", md)  # valeur de la clé numérique de B2
            # thématiques : absentes des questions (comme dans la vue élève)
            for th in quiz["themes"]:
                self.assertNotIn(th["label"], md)

    def test_french(self):
        quiz = fixture("fr")
        md = rd.quiz_md(quiz)
        lines = md.splitlines()
        p1, p2 = self.part_starts(md, ["Partie 1 — Concept", "Partie 2 — Approfondir"])
        self.assertEqual(nonblank_after(lines, p1, 3), ["4 questions · 6 pts · ≈ 10 min",
                                                        "*Partie 1 — Concept : définitions & notions*",
                                                        ql.PART_DEFAULTS["fr"]["core"][1]])
        self.assertEqual(nonblank_after(lines, p2, 2), ["3 questions · 9 pts · ≈ 15 min",
                                                        "*Partie 2 — Approfondir : intuition & maîtrise*"])
        self.assertHierarchy(md)

    def test_short_label_independent_of_long_title(self):
        quiz = fixture("fr")
        quiz["parts"][0]["title"] = "Les bases, sans calcul"
        quiz["parts"][1]["title"] = "Part 2 — In depth: legacy title"
        md = rd.quiz_md(quiz)
        lines = md.splitlines()
        p1, p2 = self.part_starts(md, ["Partie 1 — Concept", "Partie 2 — Approfondir"])
        self.assertEqual(nonblank_after(lines, p1, 2)[1], "*Les bases, sans calcul*")
        self.assertEqual(nonblank_after(lines, p2, 2)[1], "*Part 2 — In depth: legacy title*")

    def test_singular(self):
        quiz = fixture()
        quiz["questions"] = [q for q in quiz["questions"] if q["id"] in ("A1", "B2")]
        lines = rd.quiz_md(quiz).splitlines()
        self.assertIn("1 question · 1 pt · ≈ 5 min", lines)
        self.assertIn("1 question · 2 pts · ≈ 5 min", lines)


class TestCorrectionMd(RenderCase):
    def test_sections_order_and_demarcation(self):
        quiz = fixture()
        md = rd.correction_md(quiz)
        lines = md.splitlines()
        self.assertEqual([text for _, lvl, text in headings(md) if lvl == 1],
                         [f"Correction — {quiz['title']}", "Part 1 — Concept", "Part 2 — Approfondir"])
        p1, p2 = self.part_starts(md, ["Part 1 — Concept", "Part 2 — Approfondir"])
        # récapitulatif des deux parties avant la première partie
        overview = next(i for i, lvl, text in headings(md) if lvl == 2 and text == "Overview")
        self.assertLess(overview, p1)
        for row in ("| Part 1 — Concept | 4 | 6 | |", "| Part 2 — Approfondir | 3 | 9 | |", "| **Total** | **7** | **15** | |"):
            self.assertIn(row, lines[overview:p1])
        end = len(lines)
        for (start, stop), key, title, total in (((p1, p2), "core", "*Part 1 — Concept: definitions & notions*", "6"),
                                                 ((p2, end), "deep", "*Part 2 — Approfondir: intuition & mastery*", "9")):
            qids = [q["id"] for q in quiz["questions"] if q["part"] == key]
            self.assertEqual(nonblank_after(lines, start, 4)[:3],
                             [self.stats_line(quiz, key), title, quiz["parts"][0 if key == "core" else 1]["instructions"]])
            h2 = [(i, text) for i, lvl, text in headings(md) if lvl == 2 and start < i < stop]
            self.assertEqual([text for _, text in h2], ["Self-grading table", "Answer key"])
            table, key_at = h2[0][0], h2[1][0]
            # tableau d'auto-correction de la partie : ses questions seulement, puis son total
            rows = [line for line in lines[table:key_at] if line.startswith("| ")]
            self.assertEqual(rows[0], "| Question | Theme | pt | Score |")
            self.assertEqual([r.split(" | ")[0][2:] for r in rows[1:-1]], qids)
            self.assertEqual(rows[-1], f"| **Total** | | **{total}** | |")
            # corrigé : questions de la partie, en ###, après le tableau
            self.assertEqual(qids_between(md, key_at, stop), qids)
            self.assertEqual(qids_between(md, start, key_at), [])
        self.assertIn("### A1 · 1 pt — Answer: **b**", lines[p1:p2])
        self.assertIn("### B2 · 2 pts — Answer: **0.25** (tolerance ± 0.01)", lines[p2:])
        self.assertIn("Squaring the error gives large errors a disproportionate weight, so a few outliers dominate the cost.", lines[p1:p2])
        self.assertHierarchy(md)

    def source_lines(self, md, quiz, prefix):
        lines = md.splitlines()
        hs = headings(md)
        out = {}
        for n, (i, lvl, text) in enumerate(hs):
            if lvl != 3:
                continue
            stop = next((j for j, _, _ in hs[n + 1:]), len(lines))
            found = [line for line in lines[i:stop] if line.startswith(prefix)]
            self.assertEqual(len(found), 1, f"{text} : ligne « {prefix} » attendue une fois")
            out[text.split(" ")[0]] = found[0]
        self.assertEqual(sorted(out), sorted(q["id"] for q in quiz["questions"]))
        return out

    def test_theme_line(self):
        for lang, see, theme, concepts, skill in ((None, "*Reread: ", " · Theme: ", " · Concepts: ", " · Skill: "),
                                                  ("fr", "*À relire : ", " · Thématique : ", " · Concepts : ", " · Compétence : ")):
            quiz = fixture(lang)
            labels = {th["id"]: th["label"] for th in quiz["themes"]}
            md = rd.correction_md(quiz)
            for q in quiz["questions"]:
                line = self.source_lines(md, quiz, see)[q["id"]]
                self.assertIn(f"{theme}{labels[q['theme']]} · ", line)
                self.assertLess(line.index(theme), line.index(concepts))
                self.assertLess(line.index(concepts), line.index(skill))
        fr = rd.correction_md(fixture("fr")).splitlines()
        self.assertIn("*À relire : Gradient descent › Update rule (p2) · Thématique : Gradient descent · Concepts : gd-update · Compétence : define*", fr)
        self.assertIn("| Question | Thématique | pt | Score |", fr)
        self.assertIn("| B3 | Loss functions | 4 | |", fr)

    def test_without_themes(self):
        quiz = fixture()
        quiz["themes"] = []
        for q in quiz["questions"]:
            q.pop("theme", None)
        md = rd.correction_md(quiz)
        self.assertNotIn("Theme", md)
        lines = md.splitlines()
        self.assertEqual(lines.count("| Question | pt | Score |"), 2)
        self.assertIn("| **Total** | **6** | |", lines)
        self.assertIn("| **Total** | **9** | |", lines)
        self.assertIn("*Reread: Loss functions (p5) · Concepts: loss-robustness · Skill: recognize*", lines)

    def test_french(self):
        quiz = fixture("fr")
        md = rd.correction_md(quiz)
        lines = md.splitlines()
        p1, p2 = self.part_starts(md, ["Partie 1 — Concept", "Partie 2 — Approfondir"])
        self.assertEqual([text for _, lvl, text in headings(md) if lvl == 2],
                         ["Récapitulatif", "Tableau d'auto-correction", "Corrigé", "Tableau d'auto-correction", "Corrigé"])
        self.assertIn("| Partie 1 — Concept | 4 | 6 | |", lines[:p1])
        self.assertEqual(nonblank_after(lines, p2, 2), ["3 questions · 9 pts · ≈ 15 min",
                                                        "*Partie 2 — Approfondir : intuition & maîtrise*"])
        self.assertIn("### A3 · 1 pt — Réponse : **Vrai**", lines[p1:p2])
        self.assertHierarchy(md)

    def test_errata_before_parts(self):
        quiz = fixture()
        quiz["errata"] = [{"revision": 2, "date": "2026-09-15", "note": "Fixed the key of A2"}]
        md = rd.correction_md(quiz)
        p1, _ = self.part_starts(md, ["Part 1 — Concept", "Part 2 — Approfondir"])
        self.assertLess(md.splitlines().index("- rev. 2 — Fixed the key of A2"), p1)


class TestRenderCli(unittest.TestCase):
    def test_render_writes_both_files(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            quiz = fixture()
            path = tmp / "quiz.json"
            ql.write_json_atomic(path, quiz)
            res = subprocess.run([sys.executable, str(QUIZ_PY), "render", str(path)], capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual((tmp / "quiz.md").read_text(encoding="utf-8"), rd.quiz_md(quiz))
            self.assertEqual((tmp / "correction.md").read_text(encoding="utf-8"), rd.correction_md(quiz))
        finally:
            shutil.rmtree(tmp)


# Charge app.js sous node et exécute CQ.partKey : par module.exports s'il expose CQ, sinon dans un contexte vm
# avec un window minimal (sans document, donc sans routage). Indépendant de la mise en forme du code.
NODE_PARTKEY = r"""
const fs = require("fs"), vm = require("vm");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
function loadCQ(file) {
  let m = null;
  try { m = require(file); } catch (e) {}
  if (m && m.CQ && typeof m.CQ.partKey === "function") return { CQ: m.CQ, via: "module.exports" };
  const noop = () => {};
  const storage = { getItem: () => null, setItem: noop, removeItem: noop, clear: noop, key: () => null, length: 0 };
  const win = {
    console, setTimeout, clearTimeout, setInterval, clearInterval, URL, URLSearchParams,
    addEventListener: noop, removeEventListener: noop, dispatchEvent: noop,
    location: { pathname: "/", search: "", hash: "", href: "http://127.0.0.1/", origin: "http://127.0.0.1" },
    history: { pushState: noop, replaceState: noop, back: noop },
    localStorage: storage, sessionStorage: storage,
    matchMedia: () => ({ matches: false, addEventListener: noop, removeEventListener: noop }),
    fetch: () => Promise.reject(new Error("fetch indisponible")),
  };
  win.window = win;
  win.self = win;
  vm.createContext(win);
  let err = null;
  try { vm.runInContext(fs.readFileSync(file, "utf8"), win, { filename: file }); } catch (e) { err = e; }
  if (win.CQ && typeof win.CQ.partKey === "function") return { CQ: win.CQ, via: "vm" };
  throw err || new Error("window.CQ.partKey introuvable après chargement de app.js");
}
const { CQ, via } = loadCQ(input.file);
const keys = input.words.map((w) => [w, CQ.partKey(w)]);  // paires : « __proto__ » ne peut pas être une clé d'objet
const others = [undefined, null, 42, {}].map((x) => CQ.partKey(x));
process.stdout.write(JSON.stringify({ via, keys, others, labels: CQ.PART_LABEL, slugs: CQ.PART_SLUG }));
"""


@unittest.skipUnless(NODE, "node absent")
class TestAppJsNode(unittest.TestCase):
    def node(self, *args, stdin=None):
        return subprocess.run([NODE, *args], input=stdin, capture_output=True, text=True, timeout=60)

    def test_syntax(self):
        res = self.node("--check", str(APP_JS))
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_require(self):
        res = self.node("-e", "const m = require(process.argv[1]); process.stdout.write(JSON.stringify(Object.keys(m || {})));", str(APP_JS))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIsInstance(json.loads(res.stdout), list)

    def run_partkey(self, words):
        res = self.node("-e", NODE_PARTKEY, stdin=json.dumps({"file": str(APP_JS), "words": words}))
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_partkey_matches_quizlib(self):
        words = sorted(ql.PART_ALIASES) + sorted(ql.ALL_PART_WORDS) + ["xyz", "", "constructor", "__proto__"]
        for w in ("concept", "approfondir", "core", "deep", "complet", "tout", "all", "xyz"):
            self.assertIn(w, words)
        out = self.run_partkey(words)
        got = dict(out["keys"])
        self.assertEqual(sorted(got), sorted(words))
        for w in words:
            expected = ql.PART_ALIASES.get(w) or ("all" if w in ql.ALL_PART_WORDS else None)
            self.assertEqual(got[w], expected, f"CQ.partKey({w!r}) via {out['via']}")
            # même verdict que quizlib.parse_parts (utilisé par le serveur)
            if expected is None:
                with self.assertRaises(ValueError):
                    ql.parse_parts(w)
            else:
                self.assertEqual(ql.parse_parts(w), list(ql.PARTS) if expected == "all" else [expected])
        self.assertEqual(out["others"], [None, None, None, None])

    def test_labels_and_slugs_match_quizlib(self):
        out = self.run_partkey([])
        # la page est en anglais : « Deep dive » ; PART_LABELS (fichiers .md, profil) garde « Approfondir »
        self.assertEqual(out["labels"], {"core": "Concept", "deep": "Deep dive"})
        self.assertEqual(out["slugs"], ql.PART_SLUGS)
        for key, slug in ql.PART_SLUGS.items():
            self.assertEqual(ql.PART_ALIASES[slug], key)


if __name__ == "__main__":
    unittest.main()
