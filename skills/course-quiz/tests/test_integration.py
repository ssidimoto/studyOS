"""Tests d'intégration de la fusion des 7 fonctionnalités (feat/ux-batch) : ce que chaque branche vérifie seule ne suffit
pas, ces tests contrôlent les COUTURES entre elles.

  1. contrat de /api/ping : chaque fonction annoncée dans FEATURES répond réellement (≠ 404) sur un bac à sable ;
  2. un seul écouteur `contextmenu` (ui.js), les modules s'y inscrivent comme fournisseurs ;
  3. demi-points : ce que le serveur écrit (claude.partial, result.rubric_credit) est ce que app.js et navigator.js lisent
     (JSON réel du serveur passé à node, de l'autre côté de la frontière Python / JS) ;
  4. content_style 2 : skeleton écrit à la fois content_style et source.slides ; le lint ne bloque jamais le serveur ;
     la réponse modèle reste exigée par le JSON et lue par le correcteur ;
  5. documentation : champs du contrat présents, aucune section en double, plus de « aucune indulgence » ;
  6. pages : suppression d'un quiz (couture C / D / F), bandeau de score et en-tête de cours sans « null » ;
  7. rétrocompatibilité sur une COPIE des vrais quiz (QUIZ_TEST_REAL_ROOT ou ~/Documents/EPFL, sautée si absente) : les quiz
     se chargent, aucune tentative ne change de score, un ancien quiz garde son tiroir « Model answer » ;
  8. parcours complet sur un bac à sable (HTTP) : tentative avec active_s corrigée en demi-points, slides (PNG et PDF en
     Range), cheat sheet (ajout, job, lecture), suppression vers .trash, restauration par la CLI, /api/index à jour.

Tout est hermétique (racines temporaires, faux `claude`, aucun réseau) sauf la couture 7, qui LIT une copie de la racine
réelle. Les rendus PNG sont sautés explicitement quand pdftoppm est absent.

    python3 -m unittest tests.test_integration
"""
import ast
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
ASSETS = SKILL / "assets"
SCRIPTS = SKILL / "scripts"
QUIZ_PY = SCRIPTS / "quiz.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import serve  # noqa: E402
import autograde  # noqa: E402
import render as rd  # noqa: E402
import sandbox as sbx  # noqa: E402
import test_quiz as base  # noqa: E402  (module importé, pas ses classes : pas de double exécution)
import test_slides as ts  # noqa: E402  (make_pdf : PDF minimal valide)

NODE = shutil.which("node")
HAVE_PDFTOPPM = shutil.which("pdftoppm") is not None
APP_JS = ASSETS / "app.js"
NAVIGATOR_JS = ASSETS / "navigator.js"
SLUG = "ma1-test"                      # cours de la fixture (dir « Ma1/Test »)
Q1, Q2, Q3 = "ma1-test-w01", "ma1-test-w02", "ma1-test-w03"


# --------------------------------------------------------------------------- bac à sable hermétique

def lint_failing_quiz(quiz):
    """content_style 2 dont la 1ʳᵉ question renvoie à « la slide » : le lint de génération (CLI validate) la refuse."""
    out = copy.deepcopy(quiz)
    out["id"] = Q3
    out["scope"] = {"label": "W03", "weeks": [1]}
    out["content_style"] = 2
    out["questions"][0]["prompt"] = "As shown on the slides, what does one gradient-descent step do?"
    return out


def build_seed(tmp):
    """<tmp>/seed/Ma1/Test/quizzes/ : W01 (quiz de référence), W02 (jetable : suppressions), W03 (content_style 2 que le lint
    refuserait) et une bibliothèque de slides (un PDF de 6 pages pour la semaine 1). La note est celle de la fixture."""
    quizzes = Path(tmp) / "seed" / "Ma1" / "Test" / "quizzes"
    q1 = base.fixture()
    q2 = copy.deepcopy(q1)
    q2["id"], q2["scope"] = Q2, {"label": "W02", "weeks": [1]}
    for label, quiz in (("W01", q1), ("W02", q2), ("W03", lint_failing_quiz(q1))):
        (quizzes / label).mkdir(parents=True)
        ql.write_json_atomic(quizzes / label / "quiz.json", quiz)
    pdf = ts.make_pdf(6)
    slides = quizzes / "slides"
    slides.mkdir()
    (slides / "W01-intro.pdf").write_bytes(pdf)
    ql.write_json_atomic(slides / "manifest.json", {"version": 1, "decks": [{
        "id": "w01-intro", "file": "W01-intro.pdf", "title": "Lecture 1 — Optimization", "kind": "slides", "weeks": [1],
        "pages": 6, "sha256": hashlib.sha256(pdf).hexdigest()}]})
    return Path(tmp) / "seed"


class Http:
    """Client minimal d'un bac à sable : (statut, JSON ou octets, en-têtes)."""

    def __init__(self, sb):
        self.sb = sb

    def call(self, method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.sb.url + path, data=data, method=method, headers={
            **({"Content-Type": "application/json"} if body is not None else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, raw, hdr = r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as err:
            status, raw, hdr = err.code, err.read(), dict(err.headers)
        try:
            return status, json.loads(raw), hdr
        except ValueError:
            return status, raw, hdr

    def get(self, path, headers=None):
        return self.call("GET", path, None, headers)


def start_sandbox(case, env=None, seed=None):
    tmp = tempfile.mkdtemp(prefix="cq-integration-")
    case.addClassCleanup(shutil.rmtree, tmp, True)
    sb = sbx.Sandbox(seed=seed or build_seed(tmp), port=0, env={"QUIZ_USER_NAME": "Tester", **(env or {})})
    sb.start()
    case.addClassCleanup(sb.stop)          # même si un test échoue : un serveur oublié continuerait de tourner
    return sb


def wait_for(fn, what, timeout=40.0):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(0.15)
    raise AssertionError(f"délai dépassé : {what} (dernière valeur : {last!r})")


def run_cli(*args, root=None):
    env = {**os.environ, "QUIZ_AUTOGRADE": "0"}
    if root:
        env["QUIZ_ROOT"] = str(root)       # jamais ~/Documents/EPFL
    p = subprocess.run([sys.executable, str(QUIZ_PY), *args], capture_output=True, text=True, timeout=120, env=env)
    return p.returncode, p.stdout + p.stderr


def run_node(script, *args):
    p = subprocess.run([NODE, "-e", script, *map(str, args)], capture_output=True, text=True, timeout=60)
    return p


# --------------------------------------------------------------------------- 1. FEATURES : tout ce qui est annoncé répond

class TestAnnouncedFeaturesAreServed(unittest.TestCase):
    """/api/ping annonce `api` et `features` : chaque fonction annoncée doit avoir une route ou une page qui répond ≠ 404."""

    @classmethod
    def setUpClass(cls):
        cls.sb = start_sandbox(cls, env={"FAKE_CLAUDE_GRADE": "half"})
        cls.http = Http(cls.sb)

    # une sonde par fonction annoncée : sb.http → liste de (description, condition)
    def probe_parts(self):
        st, quiz, _ = self.http.get(f"/api/quizzes/{Q1}")
        shell, html, hdr = self.http.get(f"/q/{Q1}/concept")
        return [("GET /api/quizzes/<id> expose les parties", st == 200 and "part_summary" in quiz and {"core", "deep"} <= set(quiz["part_summary"])),
                ("/q/<id>/concept sert la coquille", shell == 200 and b"<main" in html and "text/html" in hdr["Content-Type"])]

    def probe_themes(self):
        st, html, _ = self.http.get(f"/c/{SLUG}/themes")
        st2, quiz, _ = self.http.get(f"/api/quizzes/{Q1}")
        return [("/c/<slug>/themes sert la coquille", st == 200 and b"<main" in html),
                ("le quiz porte ses thématiques", st2 == 200 and bool(quiz.get("themes")))]

    def probe_stats(self):
        st, stats, _ = self.http.get("/api/stats")
        return [("GET /api/stats", st == 200 and "kpis" in stats and stats["errors"] == [])]

    def probe_chat(self):
        st, chats, _ = self.http.get("/api/chats")
        return [("GET /api/chats", st == 200 and isinstance(chats, (list, dict)))]

    def probe_prefs(self):
        st, prefs, _ = self.http.get("/api/prefs")
        return [("GET /api/prefs", st == 200 and "archived" in prefs)]

    def probe_autograde(self):
        st, body, _ = self.http.call("POST", f"/api/quizzes/{Q1}/attempts", {"answers": {"A4": {"text": "squares"}}, "parts": ["core"]})
        return [("POST …/attempts lance la correction automatique", st == 201 and body.get("autograde", {}).get("state") in ("queued", "running", "done")),
                ("GET /api/attempts/<id> publie l'état du correcteur", self.http.get(f"/api/attempts/{body.get('attempt_id')}")[1].get("autograde") is not None)]

    def probe_slides(self):
        st, info, _ = self.http.get(f"/api/quizzes/{Q1}/slides")
        checks = [("GET /api/quizzes/<id>/slides", st == 200 and info.get("available") is True and info["decks"][0]["id"] == "w01-intro")]
        st_pdf, pdf, hdr = self.http.get(f"/api/quizzes/{Q1}/slides/w01-intro.pdf", {"Range": "bytes=0-7"})
        checks.append(("le PDF d'un deck est servi en Range", st_pdf == 206 and pdf == b"%PDF-1.4" and "bytes 0-7/" in hdr["Content-Range"]))
        for name in ("slides.js", "slides.css"):
            st_a, body, _ = self.http.get(f"/assets/{name}")
            checks.append((f"/assets/{name}", st_a == 200 and len(body) > 200))
        st_c, course, _ = self.http.get(f"/api/courses/{SLUG}/slides")                       # les mêmes decks, au niveau du cours
        checks.append(("GET /api/courses/<slug>/slides", st_c == 200 and course.get("available") is True and course["decks"][0]["id"] == "w01-intro"
                       and bool(course["decks"][0].get("rev"))))
        st_cp, cpdf, chdr = self.http.get(f"/api/courses/{SLUG}/slides/w01-intro.pdf", {"Range": "bytes=0-7"})
        checks.append(("le PDF d'un deck est servi par la route du cours", st_cp == 206 and cpdf == b"%PDF-1.4" and "bytes 0-7/" in chdr["Content-Range"]))
        return checks

    def probe_cheatsheet(self):
        st, sheet, _ = self.http.get(f"/api/courses/{SLUG}/cheatsheet")
        st_page, html, _ = self.http.get(f"/c/{SLUG}/cheatsheet")
        checks = [("GET /api/courses/<slug>/cheatsheet", st == 200 and "markdown" in sheet and "revision" in sheet),
                  ("/c/<slug>/cheatsheet sert la coquille", st_page == 200 and b"<main" in html)]
        for name in ("cheatsheet.js", "cheatsheet.css"):
            st_a, body, _ = self.http.get(f"/assets/{name}")
            checks.append((f"/assets/{name}", st_a == 200 and len(body) > 200))
        return checks

    def probe_notes(self):
        st, listing, _ = self.http.get(f"/api/courses/{SLUG}/notes")
        checks = [("GET /api/courses/<slug>/notes : la cheat sheet est toujours là", st == 200 and listing["notes"][0]["id"] == "cheat"
                   and listing["notes"][0]["cheat"] is True and listing["count"] == len(listing["notes"]))]
        st_new, note, _ = self.http.call("POST", f"/api/courses/{SLUG}/notes", {"title": "Probe", "markdown": "text"})
        checks.append(("POST …/notes crée une note", st_new == 201 and note["title"] == "Probe" and len(note["id"]) == 10))
        if st_new == 201:
            st_a, appended, _ = self.http.call("POST", f"/api/courses/{SLUG}/notes/{note['id']}/append", {"text": "more"})
            st_p, patched, _ = self.http.call("PATCH", f"/api/courses/{SLUG}/notes/{note['id']}", {"tags": ["probe"]})
            st_d, deleted, _ = self.http.call("DELETE", f"/api/courses/{SLUG}/notes/{note['id']}")
            checks += [("POST …/append ajoute une puce", st_a == 200 and appended["note"]["markdown"].endswith("- more\n")),
                       ("PATCH …/notes/<id> change les tags", st_p == 200 and patched["tags"] == ["probe"]),
                       ("DELETE …/notes/<id> déplace la note à la corbeille", st_d == 200 and deleted["deleted"] == note["id"])]
        st_i, index, _ = self.http.get("/api/index")
        checks.append(("/api/index porte notes_count", st_i == 200 and all(isinstance(c.get("notes_count"), int) and c["notes_count"] >= 1
                                                                           for c in index["courses"])))
        return checks

    def probe_trash(self):
        st, res, _ = self.http.call("DELETE", f"/api/quizzes/{Q2}")        # W02 est jetable : un 404 « quiz inconnu » ne prouverait rien
        trashed = Path(res["trashed_to"]) if st == 200 else None
        root = Path(self.sb.root)
        found = trashed and (trashed if trashed.is_absolute() else root / trashed)
        return [("DELETE /api/quizzes/<id> répond 200", st == 200),
                ("le dossier est dans .trash avec son quiz.json", bool(found) and (found / "quiz.json").is_file() and ".trash" in found.parts),
                ("le quiz n'est plus servi", self.http.get(f"/api/quizzes/{Q2}")[0] == 404)]

    PROBES = {"parts": probe_parts, "themes": probe_themes, "stats": probe_stats, "chat": probe_chat, "autograde": probe_autograde,
              "prefs": probe_prefs, "slides": probe_slides, "cheatsheet": probe_cheatsheet, "trash": probe_trash, "notes": probe_notes}

    def test_every_announced_feature_has_a_probe(self):
        """Une fonction ajoutée à serve.FEATURES sans sonde ici fait échouer le test : on ne peut plus annoncer sans prouver."""
        self.assertEqual(set(self.PROBES), set(serve.FEATURES))

    def test_ping_contract(self):
        st, ping, _ = self.http.get("/api/ping")
        self.assertEqual(st, 200)
        self.assertEqual((ping["app"], ping["api"]), ("course-quiz", 4))
        self.assertEqual(serve.API_VERSION, 4)
        self.assertEqual(ping["features"], serve.FEATURES)
        self.assertNotIn("broken_modules", ping, "un module d'API (slides, cheatsheet) n'a pas pu s'importer")
        self.assertEqual(Path(ping["root"]).resolve(), Path(self.sb.root).resolve())

    def test_each_feature_answers_something_other_than_404(self):
        for feature in serve.FEATURES:
            with self.subTest(feature=feature):
                for what, ok in self.PROBES[feature](self):
                    self.assertTrue(ok, f"{feature} : {what}")

    def test_api_modules_loaded_and_routed(self):
        for name in serve.API_MODULES:
            self.assertIsNotNone(serve.load_api_module(name), f"scripts/{name}.py introuvable")
            self.assertIn(name, serve.API_MODULE_ROUTES, f"{name} : 500 sur ses routes si le module casse (API_MODULE_ROUTES)")

    def test_every_asset_is_referenced_by_the_shell_and_served(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        for path in sorted(ASSETS.glob("*.js")) + sorted(ASSETS.glob("*.css")):
            with self.subTest(asset=path.name):
                self.assertIn(f"/assets/{path.name}", html, "présent dans assets/ mais jamais chargé par app.html")
                st, body, hdr = self.http.get(f"/assets/{path.name}")
                self.assertEqual(st, 200)
                self.assertGreater(len(body), 100, "fichier vide ou simple stub")
                self.assertIn("javascript" if path.suffix == ".js" else "css", hdr["Content-Type"])

    def test_script_order_lets_modules_find_their_dependencies(self):
        html = (ASSETS / "app.html").read_text(encoding="utf-8")
        order = re.findall(r'<script defer src="/assets/([^"]+)"', html)
        for module in ("ui.js", "chat.js", "navigator.js", "slides.js", "cheatsheet.js"):
            self.assertLess(order.index("app.js"), order.index(module), f"{module} lit window.CQ créé par app.js")
        for module in ("slides.js", "cheatsheet.js"):
            self.assertLess(order.index("ui.js"), order.index(module), f"{module} utilise CQ.ui (menu, modale)")

    def test_trash_and_reserved_names_are_not_quizzes(self):
        """Une fois W02 à la corbeille (sonde ci-dessus ou ici), ni .trash ni slides ne deviennent des quiz de /api/index."""
        self.http.call("DELETE", f"/api/quizzes/{Q2}")
        st, index, _ = self.http.get("/api/index")
        ids = [q["id"] for c in index["courses"] for q in c["quizzes"]]
        self.assertIn(Q1, ids)
        self.assertNotIn(Q2, ids)
        self.assertEqual(sorted(i for i in ids if not i.startswith("ma1-test-w0")), [])
        self.assertEqual(stats_errors(self.http), [])


def stats_errors(http):
    return http.get("/api/stats")[1]["errors"]


# --------------------------------------------------------------------------- 2. un seul écouteur contextmenu

class TestSingleContextMenuListener(unittest.TestCase):
    def test_only_ui_js_listens_to_contextmenu(self):
        """Les fournisseurs (corbeille : app.js, « Add to… » : notes.js) s'inscrivent dans le registre de ui.js ; un second écouteur
        GLOBAL ferait deux menus (ou un menu natif écrasé) sur la même carte. Seule exception : le menu d'une ligne de la colonne
        des notes, posé sur l'hôte de la fenêtre (notes.js) ; il appelle preventDefault et ui.js ne fait rien d'un évènement déjà pris."""
        listeners = {}
        for path in sorted(ASSETS.glob("*.js")):
            src = path.read_text(encoding="utf-8")
            n = len(re.findall(r"""addEventListener\(\s*["']contextmenu["']""", src)) + len(re.findall(r"\boncontextmenu\b", src))
            if n:
                listeners[path.name] = n
        self.assertEqual(listeners, {"notes.js": 1, "ui.js": 1})
        notes = (ASSETS / "notes.js").read_text(encoding="utf-8")
        self.assertIn('host.addEventListener("contextmenu"', notes)              # sur l'hôte de la fenêtre, jamais sur document
        self.assertNotIn("document.addEventListener(\"contextmenu\"", notes)
        self.assertIn("if (e.defaultPrevented) return;", (ASSETS / "ui.js").read_text(encoding="utf-8"))

    def test_providers_register_through_the_registry(self):
        for name in ("app.js", "notes.js"):
            self.assertIn("CQ.ui.contextMenu.register(", (ASSETS / name).read_text(encoding="utf-8"), name)
        self.assertNotIn("contextMenu.register", (ASSETS / "cheatsheet.js").read_text(encoding="utf-8"))

    def test_menu_priority_rules(self):
        """Règles du menu natif conservé (champ de saisie, sans sélection) : ui.decideMenu, sous node."""
        if not NODE:
            self.skipTest("node absent")
        script = r"""
const assert = require("assert");
const { decideMenu } = require(process.argv[1]);
const trash = [{ label: "Open", force: true }, { label: "Delete quiz…", danger: true, force: true }];
const cheat = [{ label: "Add to cheat sheet" }];
const copy = { label: "Copy" };
// carte de quiz sans sélection : « Open / Delete » (force), pas de « Copy » ; avec sélection : cheat sheet, séparateur, carte, Copy
assert.deepStrictEqual(decideMenu({ groups: [trash, null], copyItem: copy }).items.map((i) => i.label || "-"), ["Open", "Delete quiz…"]);
assert.deepStrictEqual(decideMenu({ selection: "x", groups: [trash, cheat], copyItem: copy }).items.map((i) => i.label || "-"),
  ["Open", "Delete quiz…", "-", "Add to cheat sheet", "-", "Copy"]);
// sélection seule : l'entrée de la cheat sheet ; sans sélection ni force : menu natif
assert.strictEqual(decideMenu({ selection: "x", groups: [cheat], copyItem: copy }).show, true);
assert.strictEqual(decideMenu({ groups: [cheat], copyItem: copy }).show, false);
// champ de saisie (textarea, input, contenteditable) : jamais, même avec une sélection
assert.strictEqual(decideMenu({ isField: true, selection: "x", groups: [trash, cheat], copyItem: copy }).show, false);
"""
        p = run_node(script, ASSETS / "ui.js")
        self.assertEqual(p.returncode, 0, p.stderr)


# --------------------------------------------------------------------------- 3. demi-points : serveur → page → navigateur

PAIR_NODE = r"""
const assert = require("assert");
const fs = require("fs");
const app = require(process.argv[1]);
const nav = require(process.argv[2]);
const { attempt, quiz } = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const q = (id) => quiz.questions.find((x) => x.id === id);
const g = attempt.grading;

// 1. le serveur a écrit ce que l'interface lit
assert.deepStrictEqual(g.B3.claude.partial, { r1: 0.5 });
assert.deepStrictEqual(g.B3.claude.criteria, ["r2"]);
assert.deepStrictEqual(g.B3.result.rubric_credit, { r1: 0.5, r2: 1, r3: 0 });
assert.strictEqual(g.B3.result.score, 2.5);

// 2. la carte : ✓ / ½ / ✗ et points partiels, depuis les couches claude…
const rows = app.rubricRows(g.B3, q("B3").answer.rubric);
assert.deepStrictEqual(rows.map((r) => [r.id, r.mark, r.glyph]), [["r1", "half", "½"], ["r2", "ok", "✓"], ["r3", "ko", "✗"]]);
assert.deepStrictEqual(rows.map((r) => r.earned), [0.5, 2, 0]);
assert.strictEqual(rows.reduce((s, r) => s + r.earned, 0), g.B3.result.score);            // ce qui s'affiche = le score du serveur
// … et depuis result.rubric_credit seul (couches absentes : tentative lue sans claude)
const bare = { result: g.B3.result };
assert.deepStrictEqual(app.rubricRows(bare, q("B3").answer.rubric).map((r) => r.mark), ["half", "ok", "ko"]);
assert.deepStrictEqual(app.rubricCredits(bare, q("B3").answer.rubric), { r1: 0.5, r2: 1, r3: 0 });
// question entièrement juste : aucun ½
assert.deepStrictEqual(app.rubricRows(g.A4, q("A4").answer.rubric).map((r) => r.mark), ["ok", "ok"]);

// 3. gradeSig : une note qui n'arrive que par un crédit partiel doit remplacer la carte (refreshCard)
const sig = app.gradeSig(g.B3);
const noPartial = JSON.parse(JSON.stringify(g.B3)); delete noPartial.claude.partial;
assert.notStrictEqual(app.gradeSig(noPartial), sig);
const moved = JSON.parse(JSON.stringify(g.B3)); moved.claude.partial = { r3: 0.5 };
assert.notStrictEqual(app.gradeSig(moved), sig);
assert.strictEqual(app.gradeSig(JSON.parse(JSON.stringify(g.B3))), sig);

// 4. navigateur : même teinte ambre que la carte (res-mid) pour ce que le serveur a calculé
const pills = Object.fromEntries(nav.navState("results", quiz.questions, { attempt, job: null }).map((p) => [p.id, p]));
assert.strictEqual(pills.B3.tone, "partial");
assert.strictEqual(pills.B3.glyph, "½");
assert.ok(/2\.5 \/ 4/.test(pills.B3.label), pills.B3.label);
assert.strictEqual(pills.A4.tone, "full");
assert.strictEqual(pills.B2.tone, "zero");                                                 // sans réponse = faux (plus de teinte « none »)
console.log("ok");
"""


class TestHalfCreditAcrossLayers(unittest.TestCase):
    """B (carte) et D (navigateur) lisent les champs que A (correcteur) écrit : mêmes noms, mêmes types, mêmes valeurs."""

    @classmethod
    def graded(cls):
        quiz = base.fixture()
        answers = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True}, "A4": {"text": "squares"},
                   "B1": {"value": False, "text": "x"}, "B3": {"text": "MAE is robust"}}
        attempt = ql.new_attempt(quiz, HERE / "fixture-quiz.json", answers, parts=["core", "deep"])
        attempt["attempt_id"] = f"{quiz['id']}@20000101-000000"
        attempt = ql.apply_claude_question(quiz, attempt, "A4", ["r1", "r2"], "Complete.")
        attempt = ql.apply_claude_question(quiz, attempt, "B3", ["r2"], "Half of r1.", partial={"r1": 0.5})
        return quiz, attempt

    def test_server_side_contract(self):
        quiz, attempt = self.graded()
        g = attempt["grading"]["B3"]
        self.assertEqual(g["claude"]["partial"], {"r1": 0.5})
        self.assertIsInstance(g["claude"]["partial"]["r1"], float)
        self.assertEqual(g["claude"]["criteria"], ["r2"])
        self.assertEqual(g["result"]["rubric_credit"], {"r1": 0.5, "r2": 1, "r3": 0})
        self.assertEqual(g["result"]["score"], 2.5)                    # 1 × 0.5 + 2 × 1
        self.assertEqual(attempt["grading"]["A4"]["result"]["score"], 2)
        self.assertNotIn("partial", attempt["grading"]["A4"]["claude"], "partial n'est écrit que s'il est non vide")
        self.assertEqual(json.loads(json.dumps(attempt))["grading"]["B3"]["claude"]["partial"], {"r1": 0.5})

    def test_ui_reads_what_the_server_wrote(self):
        if not NODE:
            self.skipTest("node absent")
        quiz, attempt = self.graded()
        with tempfile.TemporaryDirectory() as tmp:
            payload = Path(tmp) / "attempt.json"
            payload.write_text(json.dumps({"attempt": attempt, "quiz": quiz}), encoding="utf-8")
            p = run_node(PAIR_NODE, APP_JS, NAVIGATOR_JS, payload)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "ok"), p.stderr)


class TestHalfCreditThroughTheServer(unittest.TestCase):
    """Même chaîne, mais avec le JSON réel de GET /api/attempts/<id> après une correction automatique FAKE_CLAUDE_GRADE=half."""

    @classmethod
    def setUpClass(cls):
        cls.sb = start_sandbox(cls, env={"FAKE_CLAUDE_GRADE": "half"})
        cls.http = Http(cls.sb)

    def test_real_json_reaches_the_ui_unchanged(self):
        if not NODE:
            self.skipTest("node absent")
        answers = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True}, "A4": {"text": "squares"},
                   "B1": {"value": False, "text": "x"}, "B3": {"text": "MAE is robust"}}
        st, body, _ = self.http.call("POST", f"/api/quizzes/{Q1}/attempts", {"answers": answers, "parts": ["core", "deep"], "active_s": 90})
        self.assertEqual(st, 201)
        aid = body["attempt_id"]
        data = wait_for(lambda: (lambda d: d if d["autograde"] and d["autograde"]["state"] == "done" else None)(self.http.get(f"/api/attempts/{aid}")[1]),
                        "fin de la correction automatique")
        g = data["attempt"]["grading"]
        self.assertEqual(g["A4"]["claude"]["partial"], {"r1": 0.5})        # A4 : r1 à moitié, r2 plein
        self.assertEqual(g["A4"]["result"]["score"], 1.5)
        self.assertEqual(g["B3"]["result"]["score"], 2.5)
        with tempfile.TemporaryDirectory() as tmp:
            payload = Path(tmp) / "attempt.json"
            payload.write_text(json.dumps({"attempt": data["attempt"], "quiz": data["quiz"]}), encoding="utf-8")
            script = r"""
const assert = require("assert"); const fs = require("fs");
const app = require(process.argv[1]); const nav = require(process.argv[2]);
const { attempt, quiz } = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const q = (id) => quiz.questions.find((x) => x.id === id);
for (const id of ["A4", "B3"]) {
  const g = attempt.grading[id];
  const marks = app.rubricRows(g, q(id).answer.rubric).map((r) => r.mark);
  assert.strictEqual(marks[0], "half", id);                                   // le correcteur « half » met r1 à moitié
  assert.deepStrictEqual(app.rubricRows({ result: g.result }, q(id).answer.rubric).map((r) => r.mark), marks, id + " (repli rubric_credit)");
  assert.strictEqual(app.gradeSig(g) === app.gradeSig({ ...g, claude: { ...g.claude, partial: undefined } }), false, id);
}
const pills = Object.fromEntries(nav.navState("results", quiz.questions, { attempt, job: null }).map((p) => [p.id, p.tone]));
assert.strictEqual(pills.A4, "partial"); assert.strictEqual(pills.B3, "partial");
console.log("ok");
"""
            p = run_node(script, APP_JS, NAVIGATOR_JS, payload)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "ok"), p.stderr)


# --------------------------------------------------------------------------- 4. content_style 2, lint, correcteur

class TestContentStyleSeam(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cq-style-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)

    def test_skeleton_writes_both_content_style_and_source_slides(self):
        """G (content_style) et E (source.slides) ont modifié skeleton côte à côte : la fusion automatique a gardé les deux ?"""
        root, vault = self.tmp / "EPFL", self.tmp / "vault"
        course, quizzes = root / "Ma1" / "Test", root / "Ma1" / "Test" / "quizzes"
        (quizzes / "slides").mkdir(parents=True)
        (vault / "Ma1" / "Test").mkdir(parents=True)
        note = vault / "Ma1" / "Test" / "Notes.md"
        note.write_text((HERE / "fixture-note.md").read_text(encoding="utf-8"), encoding="utf-8")
        pdf = ts.make_pdf(6)
        (quizzes / "slides" / "W01-intro.pdf").write_bytes(pdf)
        ql.write_json_atomic(quizzes / "slides" / "manifest.json", {"version": 1, "decks": [{
            "id": "w01-intro", "file": "W01-intro.pdf", "title": "Lecture 1", "kind": "slides", "weeks": [1], "pages": 6,
            "sha256": hashlib.sha256(pdf).hexdigest()}]})
        out = quizzes / "W01" / "quiz.json"
        code, text = run_cli("skeleton", str(course), str(note), "--week", "1", "--out", str(out), "--root", str(root), "--vault", str(vault),
                             root=root)
        self.assertEqual(code, 0, text)
        quiz = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(quiz["content_style"], 2)
        self.assertEqual(quiz["source"]["slides"], ["w01-intro"])
        self.assertIn("slides = w01-intro", text)

    def test_reserved_names_are_refused_as_labels(self):
        for label in ("slides", ".trash", "cheatsheet", "cheatsheet-v2"):
            with self.subTest(label=label):
                self.assertTrue(ql.is_reserved_label(label))
        with self.assertRaises(ValueError):
            ql.skeleton(self.tmp / "EPFL" / "Ma1" / "Test", base.NOTE, [1], label="slides", root=self.tmp / "EPFL", vault=HERE)

    def test_lint_is_an_error_only_through_the_validate_cli(self):
        quiz = lint_failing_quiz(base.fixture())
        path = self.tmp / "lint" / "W03" / "quiz.json"
        ql.write_json_atomic(path, quiz)
        code, text = run_cli("validate", str(path), "--no-note", root=self.tmp)
        self.assertEqual(code, 1, text)
        self.assertIn("lint slides", text)
        code, text = run_cli("validate", str(path), "--no-note", "--no-lint", root=self.tmp)
        self.assertEqual(code, 0, text)
        self.assertEqual(ql.validate(quiz, path, check_note=False)[0], [], "sans lint=True (chemin serveur) : aucune erreur")
        self.assertTrue(ql.validate(quiz, path, check_note=False, lint=True)[0])
        code, text = run_cli("render", str(path), root=self.tmp)                    # render ne lint pas : il rend le quiz
        self.assertEqual(code, 0, text)

    def test_no_server_path_ever_lints(self):
        """Un faux positif du lint rendrait un quiz injouable (422 sur GET /api/quizzes/<id>, quiz en erreur dans index())."""
        offenders = []
        for path in sorted(SCRIPTS.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", None)) == "validate":
                    kw = {k.arg: k.value for k in node.keywords}
                    if "lint" in kw or len(node.args) > 3:
                        offenders.append((path.name, node.lineno, ast.unparse(node)))
        self.assertEqual([o[0] for o in offenders], ["quiz.py"], offenders)      # seul cmd_validate (CLI)
        self.assertIn("lint=not args.no_lint", offenders[0][2])

    def test_old_quiz_vs_style2_in_render(self):
        old, new = base.fixture(), base.fixture()
        new["content_style"] = 2
        model = rd.t(old)["model"]
        self.assertIn(model, rd.correction_md(old), "un ancien quiz garde « Model answer » dans correction.md")
        self.assertNotIn(model, rd.correction_md(new), "content_style 2 : l'explication tient lieu de réponse modèle")
        self.assertFalse(ql.is_style2(old))
        self.assertTrue(ql.is_style2(new))

    def test_model_answer_stays_required_and_graded(self):
        """content_style 2 n'enlève pas la réponse modèle du JSON : le correcteur la lit toujours."""
        quiz = base.fixture()
        quiz["content_style"] = 2
        self.assertEqual(ql.validate(quiz, None, check_note=False)[0], [])
        attempt = ql.new_attempt(quiz, HERE / "fixture-quiz.json", {"A4": {"text": "squares"}, "B3": {"text": "MAE"}}, parts=["core", "deep"])
        prompt = autograde.build_prompt(quiz, attempt)
        for qid in ("A4", "B3"):
            model = next(q for q in quiz["questions"] if q["id"] == qid)["answer"]["model_answer"]
            self.assertIn(model.strip()[:40], prompt, f"{qid} : la réponse modèle doit figurer dans le prompt du correcteur")
        missing = copy.deepcopy(quiz)
        del next(q for q in missing["questions"] if q["id"] == "A4")["answer"]["model_answer"]
        self.assertTrue(any("model_answer" in e for e in ql.validate(missing, None, check_note=False)[0]),
                        "model_answer reste obligatoire en content_style 2")


class TestStyle2OnTheServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sb = start_sandbox(cls)
        cls.http = Http(cls.sb)

    def test_a_lint_failing_style2_quiz_stays_playable(self):
        st, quiz, _ = self.http.get(f"/api/quizzes/{Q3}")
        self.assertEqual(st, 200, quiz)
        self.assertEqual(quiz["content_style"], 2)
        entry = next(q for c in self.http.get("/api/index")[1]["courses"] for q in c["quizzes"] if q["id"] == Q3)
        self.assertIsNone(entry.get("error"))
        st, body, _ = self.http.call("POST", f"/api/quizzes/{Q3}/attempts", {"answers": {"A1": {"choice": "b"}}, "parts": ["core"]})
        self.assertEqual(st, 201, body)

    def test_content_style_reaches_the_results_page_payload(self):
        """La page de correction lit quiz.content_style dans GET /api/attempts/<id> (resultCard : pas de tiroir « Model answer »)."""
        st, body, _ = self.http.call("POST", f"/api/quizzes/{Q3}/attempts", {"answers": {"A1": {"choice": "b"}}, "parts": ["core"]})
        data = self.http.get(f"/api/attempts/{body['attempt_id']}")[1]
        self.assertEqual(data["quiz"]["content_style"], 2)
        if NODE:
            script = ('const app = require(process.argv[1]); const q = {type: "open", answer: {model_answer: "m"}, explanation: "e"};'
                      'console.log(app.correctionMode(q, 2), app.correctionMode(q, undefined), app.correctionMode(q, "2"));')
            p = run_node(script, APP_JS)
            self.assertEqual(p.stdout.split(), ["direct", "drawer", "drawer"], p.stderr)


# --------------------------------------------------------------------------- 5. documentation

class TestDocsAreCoherent(unittest.TestCase):
    README = (SKILL.parent.parent / "README.md").read_text(encoding="utf-8")
    SCHEMA = (SKILL / "schema.md").read_text(encoding="utf-8")
    SKILL_MD = (SKILL / "SKILL.md").read_text(encoding="utf-8")

    def test_contract_fields_are_documented(self):
        for needle in ("active_s", "duration_kind", "time_s", "claude.partial", "rubric_credit", "content_style", "source.slides",
                       "cheatsheet", ".trash", "trash-restore", "api", "features", "take:update", "results:update"):
            self.assertIn(needle, self.SCHEMA, f"schema.md ne documente pas « {needle} »")
        self.assertIn("`partial`", self.SCHEMA)
        self.assertRegex(self.SCHEMA, r"`api`[^\n]{0,160}\*\*4\*\*", "schema.md : version d'API 4")
        for feature in serve.FEATURES:
            self.assertIn(f"`{feature}`", self.SCHEMA, f"schema.md : fonction annoncée « {feature} » non décrite")
        self.assertEqual(serve.API_VERSION, 4)

    def test_sections_are_unique_and_listed_in_the_sommaire(self):
        titles = [re.sub(r"\s+", " ", t.strip()) for t in re.findall(r"^## (.+)$", self.SCHEMA, re.M)]
        self.assertEqual(sorted({t for t in titles if titles.count(t) > 1}), [], "sections « ## » en double")
        self.assertEqual(titles[0], "Sommaire")
        listed = re.findall(r"^(\d+)\. (.+)$", self.SCHEMA.split("## Sommaire")[1].split("\n## ")[0], re.M)
        self.assertEqual([int(n) for n, _ in listed], list(range(1, len(titles))), "numérotation du sommaire")
        self.assertEqual([t for _, t in listed], titles[1:], "le sommaire suit les sections, dans l'ordre")

    def test_no_stale_working_remarks(self):
        for name, text in (("schema.md", self.SCHEMA), ("SKILL.md", self.SKILL_MD)):
            for pattern in (r"\bagent [A-G]\b", r"à vérifier à l'intégration", r"pas encore fusionn", r"tant que (?:l'agent|feat/)",
                            r"\(fondation\)", r"fonctionnalité [A-G]\b", r"par la fondation"):
                self.assertNotRegex(text, pattern, f"{name} : reste d'un message de travail ({pattern})")

    def test_grader_is_no_longer_merciless(self):
        for name in ("SKILL.md", "schema.md", "question-design.md"):
            self.assertNotIn("aucune indulgence", (SKILL / name).read_text(encoding="utf-8").lower(), name)
        fixture = base.fixture()
        prompt = autograde.build_prompt(fixture, ql.new_attempt(fixture, HERE / "fixture-quiz.json", {"A4": {"text": "x"}}, parts=["core"]))
        self.assertNotIn("aucune indulgence", prompt.lower())
        self.assertIn("0.5", prompt)                                   # demi-points : l'invite les demande

    def test_skill_and_readme_describe_the_merged_features(self):
        for needle in ('"content_style": 2', "source.slides", "$Q slides add", "Add to cheat sheet", "trash-restore", "Navigateur de questions",
                       "`active_s`"):
            self.assertIn(needle, self.SKILL_MD, f"SKILL.md ne parle pas de « {needle} »")
        for needle in ("cheatsheet.md", ".trash", "slides/", "trash-restore", "Add to cheat sheet", "Demi-points", "Navigateur de questions",
                       "QUIZ_CHEAT_MODEL", "QUIZ_CHEAT_TIMEOUT", "QUIZ_CHEAT_MAX_PROCS", "QUIZ_SLIDES_CACHE_MB", "test_integration"):
            self.assertIn(needle, self.README, f"README.md ne parle pas de « {needle} »")
        self.assertNotIn("page web sont en français", self.README, "l'interface est en anglais")

    def test_readme_lists_every_documented_environment_variable(self):
        """Les variables d'environnement lues par le serveur et ses modules (hors réglages de test) sont toutes dans le README."""
        names = set()
        for path in SCRIPTS.glob("*.py"):
            names |= set(re.findall(r"""[\"'](QUIZ_[A-Z_]+)[\"']""", path.read_text(encoding="utf-8")))
        internal = {"QUIZ_CLAUDE_PROJECTS", "QUIZ_KATEX_DIR", "QUIZ_QUIET"}      # réglages de test et de débogage
        self.assertEqual(sorted(n for n in names - internal if n not in self.README), [])


# --------------------------------------------------------------------------- 6. pages : suppression d'un quiz (couture C / D / F), bandeau de score, en-tête de cours

class TestPageRegressionsFoundAtIntegration(unittest.TestCase):
    """Deux défauts trouvés en essayant les fonctions ensemble dans un navigateur (clic droit réel, Chrome headless). Le
    comportement se vérifie dans le navigateur ; ces gardes de texte empêchent seulement de retirer la correction."""
    APP = (ASSETS / "app.js").read_text(encoding="utf-8")

    def test_deleting_a_quiz_redraws_only_pages_that_list_quizzes(self):
        """Avant : tout sauf take / results était redessiné, donc la cheat sheet en cours d'édition perdait son texte non
        enregistré. Dernier quiz d'un cours : la page du cours n'existe plus (« Course not found »), on revient à l'accueil."""
        body = self.APP[self.APP.index("async function deleteQuiz("):]
        body = body[:body.index("\n}\n")]
        self.assertIn('["index", "course", "themes"].includes(CQ.page && CQ.page.name)', body)
        self.assertNotIn('!["take", "results"]', body)
        self.assertIn('history.replaceState(history.state, "", "/")', body)
        self.assertIn("CQ.nav.findCourse(course.slug)", body)

    @unittest.skipUnless(NODE, "node absent")
    def test_course_head_has_no_empty_entry_for_any_state(self):
        """courseHead (app.js) est étalé par cheatsheet.js dans replaceChildren(...) : un null y devient le texte « null » à droite
        de la flèche de retour. Cours non archivé (bannière et bouton d'archivage absents ou présents), cours vide, onglets."""
        script = r"""
        const assert = require("assert");
        const app = require(process.argv[1]);
        class FNode {}
        class FText extends FNode { constructor(t) { super(); this.t = String(t); } }
        class FEl extends FNode {
          constructor(tag) { super(); this.tag = tag; this.attrs = {}; this.childNodes = []; this.className = ""; }
          append(...kids) { for (const k of kids) this.childNodes.push(k instanceof FNode ? k : new FText(k)); }
          setAttribute(k, v) { this.attrs[k] = String(v); }
          addEventListener() {}
        }
        global.Node = FNode;
        global.document = { createElement: (t) => new FEl(t), createTextNode: (t) => new FText(t) };
        const course = { slug: "ma1-x", name: "X", semester: "Ma1", quizzes: [], mastery: {} };
        for (const tab of ["quiz", "themes", "cheatsheet", undefined]) {
          const head = app.courseHead(course, tab);
          assert.ok(Array.isArray(head));
          assert.ok(head.every((n) => n instanceof FNode), JSON.stringify(head.map((n) => typeof n)));
          assert.deepStrictEqual(head.map((n) => n.tag), ["div", "div", "div"]);   // flèche + sur-titre + titre, chiffres, onglets + icône de feuille
        }
        process.stdout.write("ok");
        """
        p = run_node(script, APP_JS)
        self.assertEqual((p.returncode, p.stdout), (0, "ok"), p.stderr)

    @unittest.skipUnless(NODE, "node absent")
    def test_deleting_the_last_quiz_of_a_course_says_so(self):
        """Le cours (et sa cheat sheet) quitte l'application avec son dernier quiz : la confirmation le dit."""
        script = r"""
        const assert = require("assert");
        const app = require(process.argv[1]);
        assert.strictEqual(app.isLastQuiz({ quizzes: [{ id: "a" }] }), true);
        assert.strictEqual(app.isLastQuiz({ quizzes: [{ id: "a" }, { id: "b" }] }), false);
        assert.ok(/last quiz/.test(app.LAST_QUIZ_NOTE) && /cheat sheet/.test(app.LAST_QUIZ_NOTE));
        process.stdout.write("ok");
        """
        p = run_node(script, APP_JS)
        self.assertEqual((p.returncode, p.stdout), (0, "ok"), p.stderr)
        body = self.APP[self.APP.index("async function deleteQuiz("):]
        self.assertIn("...(isLastQuiz(course) ? [el(\"p\", {}, LAST_QUIZ_NOTE)] : [])", body[:body.index("\n}\n")])

    def test_score_banner_never_receives_a_null_child(self):
        """`replaceChildren(null)` écrit le texte « null » : sur la page d'une tentative des deux parties (pas de « Retake »),
        le bandeau de score se terminait par ce mot."""
        self.assertIn("...(view.again ? [el(", self.APP)
        self.assertNotRegex(self.APP, r"scoreBox\.replaceChildren\([^;]*view\.again \? el\(")


# --------------------------------------------------------------------------- 7. rétrocompatibilité sur une copie des vrais quiz

def real_seed():
    seed = sbx.real_root()                      # QUIZ_TEST_REAL_ROOT (ou son alias QUIZ_TEST_SEED), sinon ~/Documents/EPFL
    return seed if seed.is_dir() and sbx.quiz_trees(seed) else None


@unittest.skipUnless(real_seed(), "pas de racine réelle (QUIZ_TEST_REAL_ROOT ou ~/Documents/EPFL) : rétrocompatibilité non vérifiée")
class TestRealQuizzesBackwardCompat(unittest.TestCase):
    """Lit une COPIE (jamais l'original) : bac à sable = copie de */quizzes, hors fichiers > 5 Mo."""

    @classmethod
    def setUpClass(cls):
        cls.sb = start_sandbox(cls, seed=real_seed())
        cls.http = Http(cls.sb)
        cls.root = Path(cls.sb.root)

    def test_every_existing_quiz_loads_through_the_api(self):
        index = self.http.get("/api/index")
        self.assertEqual(index[0], 200)
        quizzes = [q for c in index[1]["courses"] for q in c["quizzes"]]
        self.assertTrue(quizzes)
        for q in quizzes:
            with self.subTest(quiz=q["id"]):
                self.assertIsNone(q.get("error"))
                self.assertEqual(self.http.get(f"/api/quizzes/{q['id']}")[0], 200)
        st, stats, _ = self.http.get("/api/stats")
        self.assertEqual((st, stats["errors"]), (200, []))

    def test_no_attempt_changes_score(self):
        """Les scores enregistrés (écrits par l'ancien code) sont ceux que le code actuel recalcule, tentative par tentative
        (compute court aussi à chaque GET /api/attempts/<id>). Les tentatives d'un quiz modifié depuis (révision) sont exclues."""
        seen = 0
        for entry in ql.scan(self.root):
            quiz = entry["quiz"]
            if not quiz:
                continue
            for path in ql.attempt_paths(entry["dir"]):
                stored = ql.load_json(path)
                if ql.quiz_changed(entry, stored) or not stored.get("totals"):
                    continue
                label = f"{quiz['id']}@{path.stem}"
                got = ql.compute(quiz, copy.deepcopy(stored))
                self.assertEqual((got["totals"]["score"], got["totals"]["max"]), (stored["totals"]["score"], stored["totals"]["max"]), label)
                for qid, g in stored.get("grading", {}).items():
                    self.assertEqual(got["grading"][qid]["result"]["score"], g["result"]["score"], f"{label} {qid}")
                http_attempt = self.http.get(f"/api/attempts/{label}")
                self.assertEqual(http_attempt[0], 200, label)
                self.assertEqual(http_attempt[1]["attempt"]["totals"]["score"], stored["totals"]["score"], label)
                seen += 1
        self.assertGreater(seen, 0, "aucune tentative réelle à comparer")

    def test_old_quizzes_keep_the_model_answer_drawer(self):
        old = [e["quiz"] for e in ql.scan(self.root) if e["quiz"] and not ql.is_style2(e["quiz"])]
        self.assertTrue(old)
        with_model = [q for q in old if any((x.get("answer") or {}).get("model_answer") or ((x.get("answer") or {}).get("justify") or {}).get("model_answer")
                                            for x in q["questions"])]
        self.assertTrue(with_model, "aucun ancien quiz avec réponse modèle")
        quiz = with_model[0]
        self.assertIn(rd.t(quiz)["model"], rd.correction_md(quiz))
        if NODE:
            p = run_node('const app = require(process.argv[1]); console.log(app.correctionMode({type: "open", answer: {model_answer: "m"}, explanation: "e"}, undefined));', APP_JS)
            self.assertEqual(p.stdout.strip(), "drawer", p.stderr)

    def test_old_attempts_serve_without_partial_credit(self):
        """Une tentative d'avant les demi-points (ni claude.partial, ni rubric_credit stocké) sort de l'API avec rubric_credit
        recalculé et sans partial : l'interface affiche ✓ / ✗ comme avant."""
        n = 0
        for entry in ql.scan(self.root):
            if not entry["quiz"]:
                continue
            for path in ql.attempt_paths(entry["dir"]):
                stored = ql.load_json(path)
                if any((g.get("claude") or {}).get("partial") for g in stored.get("grading", {}).values()):
                    continue
                data = self.http.get(f"/api/attempts/{entry['quiz']['id']}@{path.stem}")[1]
                for qid, g in data["attempt"]["grading"].items():
                    self.assertNotIn("partial", g.get("claude") or {}, qid)
                    credit = g["result"].get("rubric_credit")
                    if credit is not None:
                        self.assertTrue(all(v in (0, 1) for v in credit.values()), (qid, credit))
                n += 1
        self.assertGreater(n, 0)


# --------------------------------------------------------------------------- 8. parcours complet (HTTP)

class TestEndToEndSmoke(unittest.TestCase):
    """Un parcours de bout en bout sur un bac à sable (faux claude en mode demi-points), dans l'ordre d'une vraie session."""

    @classmethod
    def setUpClass(cls):
        cls.sb = start_sandbox(cls, env={"FAKE_CLAUDE_GRADE": "half"})
        cls.http = Http(cls.sb)
        cls.root = Path(cls.sb.root)

    def test_smoke(self):
        http = self.http
        # 1. tentative avec temps actif → correction automatique en demi-points
        answers = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True}, "A4": {"text": "squares"},
                   "B1": {"value": False, "text": "step"}, "B2": {"raw": "0,25"}, "B3": {"text": "MAE is robust"}}
        st, body, _ = http.call("POST", f"/api/quizzes/{Q1}/attempts",
                                {"answers": answers, "parts": ["core", "deep"], "active_s": 125, "started_at": "2000-01-01T00:00:00+00:00"})
        self.assertEqual(st, 201, body)
        aid = body["attempt_id"]
        data = wait_for(lambda: (lambda d: d if d["autograde"] and d["autograde"]["state"] == "done" else None)(http.get(f"/api/attempts/{aid}")[1]),
                        "correction automatique terminée")
        att = data["attempt"]
        self.assertEqual((att["duration_kind"], att["duration_s"]), ("active", 125), "temps actif, pas la durée mur-à-mur de 2000")
        self.assertEqual(att["grading"]["A4"]["claude"]["partial"], {"r1": 0.5})
        self.assertEqual(att["grading"]["A4"]["result"]["score"], 1.5)
        self.assertEqual(att["grading"]["B3"]["result"]["score"], 2.5)
        self.assertEqual(att["status"], "reviewed")
        self.assertEqual(att["totals"]["pending_points"], 0)
        self.assertEqual(att["totals"]["score"], round(sum(g["result"]["score"] for g in att["grading"].values()), 2))
        index_quiz = next(q for c in http.get("/api/index")[1]["courses"] for q in c["quizzes"] if q["id"] == Q1)
        self.assertEqual(index_quiz["time_s"], 125)
        self.assertEqual(next(q for c in http.get("/api/stats")[1]["semesters"][0]["courses"] for q in c["quizzes"] if q["id"] == Q1)["time_s"], 125)

        # 2. slides : résolution, une page PNG, le PDF en Range
        st, bare, _ = http.get(f"/api/quizzes/{Q1}/slides")                   # avant la correction : seulement les decks
        self.assertEqual((st, bare["detail"], bare["questions"]), (200, False, {}))
        st, info, _ = http.get(f"/api/quizzes/{Q1}/slides?attempt={aid}")      # la correction de la tentative : le détail par question
        self.assertEqual(st, 200)
        self.assertTrue(info["available"])
        self.assertEqual(info["questions"]["A2"]["ranges"], [[3, 4]])
        rev = info["decks"][0]["rev"]
        self.assertRegex(rev, r"^[0-9a-f]{12}$")
        if HAVE_PDFTOPPM:
            st, png, hdr = http.get(f"/api/quizzes/{Q1}/slides/w01-intro/pages/3.png?dpi=80&v={rev}")
            self.assertEqual((st, png[:8]), (200, b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(http.get(f"/api/quizzes/{Q1}/slides/w01-intro/pages/7.png")[0], 404, "page hors du deck")
            self.assertTrue((self.root / ".course-quiz" / "slides-cache").is_dir())
        st, head, hdr = http.get(f"/api/quizzes/{Q1}/slides/w01-intro.pdf", {"Range": "bytes=0-7"})
        self.assertEqual((st, head), (206, b"%PDF-1.4"))
        self.assertRegex(hdr["Content-Range"], r"^bytes 0-7/\d+$")
        self.assertEqual(http.get(f"/api/quizzes/{Q1}/slides/..%2Fmanifest/pages/1.png")[0], 404)

        # 3. cheat sheet : ajout → job → lecture
        st, job, _ = http.call("POST", f"/api/courses/{SLUG}/cheatsheet/add", {
            "text": "Gradient descent moves the weights against the gradient.", "source": {"where": "quiz", "quiz_id": Q1}})
        self.assertEqual(st, 202, job)
        job_id = job["job"]["id"]
        done = wait_for(lambda: (lambda j: j if j["state"] in ("done", "failed") else None)(http.get(f"/api/courses/{SLUG}/cheatsheet/jobs/{job_id}")[1]),
                        "job de la cheat sheet")
        self.assertEqual(done["state"], "done", done)
        st, sheet, _ = http.get(f"/api/courses/{SLUG}/cheatsheet")
        self.assertEqual(st, 200)
        self.assertIn("Gradient descent moves the weights", sheet["markdown"])
        self.assertGreaterEqual(sheet["revision"], 1)
        self.assertTrue((self.root / "Ma1" / "Test" / "quizzes" / "cheatsheet.md").is_file())
        ids = [q["id"] for c in http.get("/api/index")[1]["courses"] for q in c["quizzes"]]
        self.assertNotIn("cheatsheet", " ".join(ids), "la cheat sheet n'est pas un quiz")

        # 4. suppression d'un quiz → .trash, /api/index à jour
        self.assertIn(Q2, ids)
        st, res, _ = http.call("DELETE", f"/api/quizzes/{Q2}")
        self.assertEqual(st, 200, res)
        trash = self.root / "Ma1" / "Test" / "quizzes" / ".trash"
        kept = sorted(p.name for p in trash.iterdir())
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].startswith("W02-"))
        self.assertTrue((trash / kept[0] / "quiz.json").is_file())
        self.assertFalse((self.root / "Ma1" / "Test" / "quizzes" / "W02").exists())
        ids_after = [q["id"] for c in http.get("/api/index")[1]["courses"] for q in c["quizzes"]]
        self.assertNotIn(Q2, ids_after)
        self.assertEqual(http.get(f"/api/quizzes/{Q2}")[0], 404)
        self.assertEqual(http.call("DELETE", f"/api/quizzes/{Q2}")[0], 404, "deuxième suppression : quiz inconnu")

        # 5. restauration en CLI (racine du bac à sable, jamais ~/Documents/EPFL)
        code, listing = run_cli("trash-ls", "--json", "--root", str(self.root), root=self.root)
        self.assertEqual(code, 0, listing)
        self.assertEqual([e["quiz_id"] for e in json.loads(listing)], [Q2])
        code, out = run_cli("trash-restore", kept[0], "--root", str(self.root), root=self.root)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "Ma1" / "Test" / "quizzes" / "W02" / "quiz.json").is_file())
        ids_back = [q["id"] for c in http.get("/api/index")[1]["courses"] for q in c["quizzes"]]
        self.assertIn(Q2, ids_back)
        self.assertEqual(http.get(f"/api/quizzes/{Q2}")[0], 200)
        self.assertEqual(http.get("/api/stats")[1]["errors"], [])


if __name__ == "__main__":
    unittest.main()
