"""Tests du contrat W0 (parties Concept/Approfondir, thématiques, mots-clés, API v3 : pages de cours, préférences) :
python3 -m unittest discover <skill>/tests"""
import ast
import contextlib
import copy
import http.client
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import serve  # noqa: E402
import test_quiz as base  # noqa: E402  (module importé, pas ses classes : pas de double exécution)

FIXTURE = HERE / "fixture-quiz.json"
QUIZ_PY = HERE.parent / "scripts" / "quiz.py"
ANSWERS = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True},
           "A4": {"text": "squares"}, "B1": {"value": False, "text": "step size too big"}, "B2": {"raw": "0,25"},
           "B3": {"text": "MAE"}}


def fixture():
    return base.fixture()


def q_by_id(quiz, qid):
    return base.q_by_id(quiz, qid)


def theme(quiz, tid):
    return next(t for t in quiz["themes"] if t["id"] == tid)


class TestParts(unittest.TestCase):
    def test_parse_parts(self):
        both = ["core", "deep"]
        self.assertEqual(ql.parse_parts(None), both)
        for alias, key in (("concept", "core"), ("core", "core"), ("approfondir", "deep"), ("deep", "deep")):
            self.assertEqual(ql.parse_parts(alias), [key])
        for word in ("complet", "tout", "all"):
            self.assertEqual(ql.parse_parts(word), both)
        self.assertEqual(ql.parse_parts(["approfondir", "concept", "core"]), both)
        self.assertEqual(ql.parse_parts(("deep",)), ["deep"])
        for bad in ([], "nimportequoi", 3, ["x"], ["core", 1], ["complet"], {"core": 1}, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ql.parse_parts(bad)

    def test_attempt_parts(self):
        self.assertEqual(ql.attempt_parts({}), ["core", "deep"])
        self.assertEqual(ql.attempt_parts({"parts": ["deep"]}), ["deep"])
        self.assertEqual(ql.attempt_parts({"parts": "bogus"}), ["core", "deep"])
        self.assertEqual(ql.attempt_parts({"parts": []}), ["core", "deep"])

    def test_labels(self):
        self.assertEqual(ql.PART_LABELS, {"core": "Concept", "deep": "Approfondir"})
        self.assertEqual(ql.PART_SLUGS, {"core": "concept", "deep": "deep"})
        self.assertEqual(ql.PART_DEFAULTS["fr"]["core"][0], "Partie 1 — Concept : définitions & notions")
        self.assertEqual(ql.PART_DEFAULTS["fr"]["deep"][0], "Partie 2 — Approfondir : intuition & maîtrise")
        self.assertEqual(ql.PART_DEFAULTS["en"]["core"][0], "Part 1 — Concept: definitions & notions")
        self.assertEqual(ql.PART_DEFAULTS["en"]["deep"][0], "Part 2 — Approfondir: intuition & mastery")

    def test_is_answered(self):
        quiz = fixture()
        cases = [("A1", {"choice": "b"}, True), ("A1", {"choice": ""}, False), ("A1", None, False),
                 ("A2", {"choices": []}, False), ("A2", {"choices": ["a"]}, True),
                 ("A3", {"value": False}, True), ("A3", {"text": "x"}, False),
                 ("B2", {"raw": "  "}, False), ("B2", {"raw": "0,25"}, True),
                 ("A4", {"text": "   "}, False), ("A4", {"text": "x"}, True)]
        for qid, a, expected in cases:
            self.assertEqual(ql.is_answered(q_by_id(quiz, qid), a), expected, (qid, a))
        self.assertEqual(ql.answered_count(quiz, {"answers": ANSWERS}), 7)
        self.assertEqual(ql.answered_count(quiz, {"answers": ANSWERS, "parts": ["deep"]}), 3)

    def test_part_summary_and_minutes(self):
        quiz = fixture()
        ps = ql.part_summary(quiz)
        self.assertEqual(ps["core"], {"questions": 4, "points": 6.0, "minutes": 10})
        self.assertEqual(ps["deep"], {"questions": 3, "points": 9.0, "minutes": 15})
        self.assertEqual(ql.estimate_minutes(quiz, ["core"]), 10)
        self.assertEqual(ql.estimate_minutes(quiz), 25)

    def test_skeleton_fields(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            quiz, _ = ql.skeleton(tmp / "Ma1" / "Test", base.NOTE, [1], language="fr", root=tmp, vault=HERE)
            keys = list(quiz)
            self.assertEqual((quiz["keywords"], quiz["themes"]), ([], []))
            self.assertLess(keys.index("keywords"), keys.index("themes"))
            self.assertLess(keys.index("themes"), keys.index("concepts"))
            self.assertEqual([p["title"] for p in quiz["parts"]],
                             [ql.PART_DEFAULTS["fr"]["core"][0], ql.PART_DEFAULTS["fr"]["deep"][0]])
        finally:
            shutil.rmtree(tmp)


class TestThemesValidate(unittest.TestCase):
    def check(self, quiz):
        return ql.validate(quiz, None, check_note=False)

    def assertError(self, quiz, needle):
        errors, _, _ = self.check(quiz)
        self.assertTrue(any(needle in e for e in errors), f"« {needle} » absent de {errors}")

    def assertWarning(self, quiz, needle, present=True):
        errors, warnings, _ = self.check(quiz)
        self.assertEqual(errors, [])
        self.assertEqual(any(needle in w for w in warnings), present, f"« {needle} » / {warnings}")

    def test_fixture_clean(self):
        errors, warnings, info = self.check(fixture())
        self.assertEqual((errors, warnings), ([], []))
        self.assertEqual((info["themes"], info["keywords"]), (2, 6))

    def test_keywords_errors(self):
        for kws, needle in (("MSE, MAE", "keywords doit être une liste"), (["MSE", 3, "a", "b", "c"], "non textuel"),
                            (["MSE", "  ", "a", "b", "c"], "mot-clé vide"), (["x" * 61, "a", "b", "c", "d"], "trop long"),
                            (["MSE", "mse", "a", "b", "c"], "en double")):
            quiz = fixture()
            quiz["keywords"] = kws
            self.assertError(quiz, needle)

    def test_keywords_warnings(self):
        quiz = fixture()
        del quiz["keywords"]
        self.assertWarning(quiz, "pas de mots-clés (keywords)")
        quiz["keywords"] = []
        self.assertWarning(quiz, "pas de mots-clés (keywords)")
        quiz["keywords"] = ["MSE", "MAE"]
        self.assertWarning(quiz, "viser 5 à 20")
        quiz["keywords"] = [f"k{i}" for i in range(21)]
        self.assertWarning(quiz, "viser 5 à 20")
        quiz["keywords"] = ["x" * 60, "a", "b", "c", "d"]
        self.assertWarning(quiz, "keywords", present=False)

    def test_themes_errors(self):
        cases = []
        q = fixture(); q["themes"] = {"id": "x"}; cases.append((q, "themes doit être une liste"))
        q = fixture(); theme(q, "loss-functions")["id"] = "Loss Functions"; cases.append((q, "thème invalide"))
        q = fixture(); q["themes"].append(copy.deepcopy(q["themes"][0])); cases.append((q, "thème dupliqué gradient-descent"))
        q = fixture(); theme(q, "loss-functions")["label"] = " "; cases.append((q, "thème loss-functions sans label"))
        q = fixture(); theme(q, "loss-functions")["concepts"] = "loss-robustness"; cases.append((q, "concepts doit être une liste"))
        q = fixture(); theme(q, "loss-functions")["concepts"].append("nope"); cases.append((q, "concept 'nope' non déclaré"))
        q = fixture(); theme(q, "loss-functions")["concepts"].append("step-size"); cases.append((q, "dans deux thèmes"))
        for kws in ("x", ["a", "A"], [""], [None], ["y" * 61]):
            q = fixture(); theme(q, "gradient-descent")["keywords"] = kws; cases.append((q, "thème gradient-descent › keywords"))
        for quiz, needle in cases:
            self.assertError(quiz, needle)

    def test_malformed_values_no_crash(self):
        """Valeurs non hachables (liste, objet) : une ERREUR, jamais un TypeError."""
        q = fixture(); q_by_id(q, "B3")["theme"] = ["loss-functions", "gradient-descent"]
        self.assertError(q, "question B3: thème inconnu")
        q = fixture(); theme(q, "loss-functions")["concepts"].append({"id": "x"})
        self.assertError(q, "thème loss-functions : concept {'id': 'x'} non déclaré")
        q = fixture(); q_by_id(q, "A1")["concepts"] = [{"id": "x"}]
        self.assertError(q, "question A1: concept {'id': 'x'} non déclaré")
        q = fixture(); q_by_id(q, "A1")["concepts"] = 3
        self.assertError(q, "question A1: concepts doit être une liste")
        q = fixture(); q_by_id(q, "A1")["id"] = ["A1"]
        self.assertError(q, "id invalide")

    def test_themes_warnings(self):
        quiz = fixture()
        del quiz["themes"]
        for q in quiz["questions"]:
            q.pop("theme")
        self.assertWarning(quiz, "pas de thématiques (themes)")
        quiz["themes"] = []
        self.assertWarning(quiz, "pas de thématiques (themes)")

        quiz = fixture()
        theme(quiz, "gradient-descent")["concepts"].remove("step-size")
        self.assertWarning(quiz, "concept step-size déclaré dans aucun thème")
        quiz = fixture()
        quiz["themes"].append({"id": "extra", "label": "Extra", "concepts": []})
        self.assertWarning(quiz, "thème extra sans concepts")
        self.assertWarning(quiz, "thème extra utilisé par aucune question")

    def test_question_theme(self):
        quiz = fixture()
        del q_by_id(quiz, "A1")["theme"]
        self.assertError(quiz, "question A1: theme manquant")
        quiz = fixture()
        q_by_id(quiz, "A1")["theme"] = "nope"
        self.assertError(quiz, "question A1: thème inconnu")
        quiz = fixture()
        quiz["themes"] = []
        self.assertError(quiz, "thème inconnu")
        quiz = fixture()
        del quiz["themes"]
        self.assertError(quiz, "thème inconnu")
        quiz = fixture()
        q_by_id(quiz, "B3")["skill"] = "transfer"
        self.assertWarning(quiz, "question B3: concept(s) gd-update hors du thème loss-functions")
        q_by_id(quiz, "B3")["skill"] = "synthesize"
        self.assertWarning(quiz, "hors du thème", present=False)


class TestScopedGrading(unittest.TestCase):
    def setUp(self):
        self.quiz = fixture()

    def test_core_only(self):
        att = ql.new_attempt(self.quiz, FIXTURE, ANSWERS, parts="concept", hints={"A1": 2, "B1": 1})
        self.assertEqual(att["parts"], ["core"])
        self.assertEqual(att["hints"], {"A1": 2})
        self.assertEqual(sorted(att["answers"]), ["A1", "A2", "A3", "A4"])
        self.assertEqual(sorted(att["grading"]), ["A1", "A2", "A3", "A4"])
        t = att["totals"]
        self.assertEqual(list(t["by_part"]), ["core"])
        self.assertEqual((t["score"], t["max"], t["pending_points"]), (4, 6, 2))
        self.assertEqual(t["by_part"]["core"], {"score": 4, "max": 6, "pending": 2, "percent": 66.7})
        self.assertEqual(list(t["by_theme"]), ["gradient-descent", "loss-functions"])
        self.assertAlmostEqual(sum(b["score"] for b in t["by_theme"].values()), t["score"])
        self.assertAlmostEqual(sum(b["max"] for b in t["by_theme"].values()), t["max"])
        self.assertEqual(t["by_theme"]["loss-functions"], {"score": 1, "max": 3, "pending": 2})
        self.assertEqual(att["status"], "submitted")
        # une couche hors périmètre injectée est supprimée au recalcul
        att["grading"]["B1"] = {"self": {"criteria": ["r1"]}}
        att["answers"]["B3"] = {"text": "hors périmètre"}
        ql.compute(self.quiz, att)
        self.assertNotIn("B1", att["grading"])
        self.assertEqual(att["totals"]["max"], 6)
        self.assertEqual(ql.answered_count(self.quiz, att), 4)

    def test_deep_only(self):
        att = ql.new_attempt(self.quiz, FIXTURE, ANSWERS, parts=["approfondir"])
        self.assertEqual(list(att["totals"]["by_part"]), ["deep"])
        self.assertEqual((att["totals"]["score"], att["totals"]["max"], att["totals"]["pending_points"]), (3, 9, 6))

    def test_old_attempt_same_score(self):
        att = ql.new_attempt(self.quiz, FIXTURE, ANSWERS)
        self.assertEqual((att["parts"], att["hints"]), (["core", "deep"], {}))
        del att["parts"], att["hints"]
        ql.compute(self.quiz, att)
        t = att["totals"]
        self.assertEqual((t["score"], t["max"], t["pending_points"]), (7, 15, 8))  # mêmes valeurs qu'avant W0
        self.assertEqual(list(t["by_part"]), ["core", "deep"])
        self.assertEqual(t["by_concept"]["loss-robustness"], {"score": 1, "max": 7, "pending": 6})
        self.assertTrue(all("pending" in c for c in t["by_concept"].values()))
        self.assertAlmostEqual(sum(b["score"] for b in t["by_theme"].values()), t["score"])
        self.assertAlmostEqual(sum(b["max"] for b in t["by_theme"].values()), t["max"])

    def test_theme_fallback(self):
        quiz = copy.deepcopy(self.quiz)
        del q_by_id(quiz, "B3")["theme"]
        att = ql.new_attempt(quiz, FIXTURE, ANSWERS)
        bt = att["totals"]["by_theme"]
        self.assertEqual(list(bt), ["gradient-descent", "loss-functions", "_autres"])
        self.assertEqual(bt["_autres"], {"score": 0, "max": 4, "pending": 4})
        self.assertAlmostEqual(sum(b["max"] for b in bt.values()), att["totals"]["max"])

    def test_sanitize_scope(self):
        self.assertEqual(sorted(ql.sanitize_answers(self.quiz, ANSWERS, ["deep"])), ["B1", "B2", "B3"])
        hints = ql.sanitize_hints(self.quiz, {"A1": 2, "A2": True, "A3": 0, "A4": 100, "B1": 1, "ZZ": 3, "B2": "2", "B3": 99},
                                  ["core", "deep"])
        self.assertEqual(hints, {"A1": 2, "B1": 1, "B3": 99})
        self.assertEqual(ql.sanitize_hints(self.quiz, {"A1": 2, "B1": 1}, "concept"), {"A1": 2})
        self.assertEqual(ql.sanitize_hints(self.quiz, ["A1"]), {})

    def test_apply_self_scope(self):
        att = ql.new_attempt(self.quiz, FIXTURE, ANSWERS, parts=["core"])
        with self.assertRaises(ValueError) as cm:
            ql.apply_self(self.quiz, att, {"B1": {"criteria": ["r1"]}})
        self.assertIn("hors du périmètre", str(cm.exception))
        ql.apply_self(self.quiz, att, {"A4": {"criteria": ["r1", "r2"]}})
        self.assertEqual(att["status"], "self_graded")

    def test_apply_review_scope(self):
        att = ql.new_attempt(self.quiz, FIXTURE, ANSWERS, parts=["core"])
        att["answers"]["B3"] = {"text": "réponse hors périmètre"}  # ne doit pas exiger de criteria
        with self.assertRaises(ValueError) as cm:
            ql.apply_review(self.quiz, att, {"summary": "s", "questions": {"A4": {"criteria": ["r1"]}, "B3": {"criteria": []}}})
        self.assertIn("B3: question hors du périmètre", str(cm.exception))
        ql.apply_review(self.quiz, att, {"summary": "s", "questions": {"A4": {"criteria": ["r1"]}}})
        self.assertEqual(att["status"], "reviewed")
        self.assertEqual(att["totals"]["score"], 5)

    def test_student_view(self):
        view = ql.student_view(self.quiz)
        self.assertTrue(all("theme" not in q for q in view["questions"]))
        self.assertEqual(view["themes"], [{"id": "gradient-descent", "label": "Gradient descent"},
                                          {"id": "loss-functions", "label": "Loss functions"}])
        self.assertEqual(view["keywords"], self.quiz["keywords"])
        self.assertEqual(view["part_summary"], ql.part_summary(self.quiz))
        dumped = json.dumps(view)
        self.assertNotIn("learning rate", dumped)  # mots-clés de thème non exposés
        for leak in ('"answer"', "model_answer", "option_feedback", "explanation", "rubric"):
            self.assertNotIn(leak, dumped)

    def test_quiz_changed(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "quiz.json"
            path.write_text("{}", encoding="utf-8")
            entry = {"path": path}
            att = {"quiz_sha256": ql.sha256_file(path)}
            self.assertFalse(ql.quiz_changed(entry, att))
            path.write_text('{"revision": 2}', encoding="utf-8")
            self.assertTrue(ql.quiz_changed(entry, att))
            att["regraded"] = {"quiz_sha256": ql.sha256_file(path)}
            self.assertFalse(ql.quiz_changed(entry, att))
            self.assertTrue(ql.quiz_changed(entry, {"regraded": None}))
        finally:
            shutil.rmtree(tmp)


class TestIndexAndCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.course = cls.tmp / "Ma1" / "Test"
        cls.qdir = cls.course / "quizzes" / "W01"
        ql.write_json_atomic(cls.qdir / "quiz.json", fixture())
        quiz = fixture()
        att = ql.new_attempt(quiz, cls.qdir / "quiz.json", {"A1": {"choice": "b"}, "B1": {"value": True}},
                             parts=["core"], hints={"A1": 2, "A2": 1})
        ql.create_attempt_file(cls.qdir, quiz["id"], att)
        old = ql.new_attempt(quiz, cls.qdir / "quiz.json", ANSWERS)
        del old["parts"], old["hints"]
        old["attempt_id"] = f"{quiz['id']}@20000101-000000"
        ql.write_json_atomic(cls.qdir / "attempts" / "20000101-000000.json", old)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_index(self):
        q = ql.index(self.tmp)["courses"][0]["quizzes"][0]
        self.assertEqual(q["themes"], [{"id": "gradient-descent", "label": "Gradient descent"},
                                       {"id": "loss-functions", "label": "Loss functions"}])
        self.assertEqual(q["keywords"], fixture()["keywords"])
        self.assertEqual(q["part_summary"]["deep"]["questions"], 3)
        old, core = q["attempts"]
        self.assertEqual((core["parts"], core["answered"], core["hints"]), (["core"], 1, 3))
        self.assertEqual(list(core["by_part"]), ["core"])
        self.assertEqual((old["parts"], old["answered"], old["hints"]), (["core", "deep"], 7, 0))
        self.assertEqual(core["answered_by_part"], {"core": 1})                 # B1 hors périmètre : ignorée
        self.assertEqual(old["answered_by_part"], {"core": 4, "deep": 3})

    def test_attempt_order(self):
        """Deux tentatives dans la même seconde : <ts> < <ts>-2 < <ts>-10 (et non l'ordre lexicographique)."""
        names = ["20260916-143110-2.json", "20260916-143110.json", "notes.json",
                 "20260916-143110-10.json", "20260101-000000.json"]
        self.assertEqual(sorted(names, key=ql.attempt_order),
                         ["20260101-000000.json", "20260916-143110.json", "20260916-143110-2.json",
                          "20260916-143110-10.json", "notes.json"])

    def run_cli(self, *args):
        res = subprocess.run([sys.executable, str(QUIZ_PY), *args, "--root", str(self.tmp)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout

    def test_cli_themes(self):
        out = json.loads(self.run_cli("themes", str(self.course), "--json"))
        self.assertEqual(out[0], {"id": "gradient-descent", "label": "Gradient descent",
                                  "concepts": ["gd-update", "step-size"], "quizzes": ["ma1-test-w01"]})
        self.assertIn("loss-functions", self.run_cli("themes", str(self.course)))

    def test_cli_ls(self):
        out = self.run_cli("ls")
        self.assertIn("Concept", out)
        self.assertIn("complet", out)

    def test_malformed_quiz_does_not_break_index(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            good, bad = fixture(), fixture()
            bad["id"] = "ma1-bad-w01"
            q_by_id(bad, "B3")["theme"] = ["loss-functions", "gradient-descent"]
            ql.write_json_atomic(tmp / "Ma1" / "Good" / "quizzes" / "W01" / "quiz.json", good)
            bad_path = tmp / "Ma1" / "Bad" / "quizzes" / "W01" / "quiz.json"
            ql.write_json_atomic(bad_path, bad)
            cards = {q["id"]: q for c in ql.index(tmp)["courses"] for q in c["quizzes"]}
            self.assertIsNone(cards["ma1-test-w01"]["error"])
            self.assertIn("thème inconnu", cards["ma1-bad-w01"]["error"])
            with mock.patch.object(ql, "validate", side_effect=TypeError("unhashable type: 'list'")):
                cards = [q for c in ql.index(tmp)["courses"] for q in c["quizzes"]]
            self.assertTrue(all("quiz illisible" in q["error"] for q in cards), cards)
            res = subprocess.run([sys.executable, str(QUIZ_PY), "validate", str(bad_path), "--no-note"],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 1)
            self.assertIn("thème inconnu", res.stdout + res.stderr)
            self.assertNotIn("Traceback", res.stderr)
            res = subprocess.run([sys.executable, str(QUIZ_PY), "ls", "--root", str(tmp)],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("ERREUR", res.stdout)
        finally:
            shutil.rmtree(tmp)


class TestServerV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QUIZ_QUIET"] = "1"
        cls.tmp = Path(tempfile.mkdtemp())
        cls.qdir = cls.tmp / "Ma1" / "Test" / "quizzes" / "W01"
        cls.qdir.mkdir(parents=True)
        ql.write_json_atomic(cls.qdir / "quiz.json", fixture())
        cls.server = serve.make_server(cls.tmp, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp)

    def req(self, method, path, body=None, headers=None, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        content = r.read()
        c.close()
        if raw:
            return r, content
        try:
            return r.status, json.loads(content)
        except ValueError:
            return r.status, content

    def test_shell_routes(self):
        for path in ("/", "/q/ma1-test-w01", "/q/ma1-test-w01/concept", "/q/ma1-test-w01/approfondir",
                     "/q/ma1-test-w01/complet", "/q/ma1-test-w01/core", "/a/ma1-test-w01@20000101-000000",
                     "/q/ma1-test-w01/concept?nouveau",
                     "/q/ma1-test-w01/deep?retour=%2Fc%2Fma1-test%2Fthematiques%2Fgradient-descent",
                     "/c/ma1-test", "/c/ma1-test/thematiques", "/c/ma1-test/thematiques/gradient-descent",
                     "/c/ma1-test/thematiques/x.y:z?retour=1", "/c/ma1-test/cheatsheet", "/c/ma1-test/cheatsheet?x=1"):
            st, body = self.req("GET", path)
            self.assertEqual(st, 200, path)
            self.assertIn(b"app.js", body)
        for path in ("/q/ma1-test-w01/nimportequoi", "/a/x/concept", "/c", "/c/ma1-test/quiz",
                     "/c/ma1-test/thematiques/a/b", "/c/a%20b", "/c/ma1-test/thematiques/a%20b",
                     "/dashboard/a/b/c/d", "/dashboard/a%20b", "/c/ma1-test/cheatsheet/x", "/c/ma1-test/cheatsheet/a/b",
                     "/c/a%20b/cheatsheet", "/c/ma1-test/Cheatsheet"):
            self.assertEqual(self.req("GET", path)[0], 404, path)

    def test_dashboard_redirects(self):
        """L'ancien tableau de bord n'existe plus : /dashboard → /, /dashboard/<cours>[/…] → /c/<cours>."""
        for path, location in (("/dashboard", "/"), ("/dashboard/ma1-test", "/c/ma1-test"),
                               ("/dashboard/ma1-test/gradient-descent", "/c/ma1-test"),
                               ("/dashboard/ma1-test/quiz/x.y:z", "/c/ma1-test")):
            r, _ = self.req("GET", path, raw=True)
            self.assertEqual((r.status, r.getheader("Location")), (302, location), path)
        for name in ("dashboard.js", "dashboard.css"):
            self.assertEqual(self.req("GET", f"/assets/{name}")[0], 404, name)

    def test_static_missing_is_404(self):
        empty = self.tmp / "assets-vides"
        empty.mkdir(exist_ok=True)
        with mock.patch.object(serve, "ASSETS", empty):
            for name in ("app.js", "style.css", "chat.js", "chat.css"):
                self.assertEqual(self.req("GET", f"/assets/{name}")[0], 404, name)
        (empty / "chat.js").write_text("// ok", encoding="utf-8")
        with mock.patch.object(serve, "ASSETS", empty):
            r, _ = self.req("GET", "/assets/chat.js", raw=True)
            self.assertEqual((r.status, r.getheader("Content-Type")), (200, "text/javascript; charset=utf-8"))

    def test_ping_stats(self):
        with mock.patch.dict(os.environ, {"QUIZ_USER_NAME": "Ada"}):
            st, ping = self.req("GET", "/api/ping")
        self.assertEqual((st, ping["app"], ping["api"]), (200, "course-quiz", 4))
        self.assertEqual(ping["features"], ["parts", "themes", "stats", "chat", "autograde", "prefs",
                                            "slides", "cheatsheet", "trash"])
        self.assertEqual(ping["user"], "Ada")
        with mock.patch.dict(os.environ, {"QUIZ_USER_NAME": "  "}):
            self.assertIsNone(self.req("GET", "/api/ping")[1]["user"])
        st, data = self.req("GET", "/api/stats")
        self.assertEqual(st, 200)
        self.assertEqual(data["levels"], {"maitrise": 80, "en_cours": 50})
        self.assertEqual(serve.running_instance(self.port)["api"], 4)

    def test_display_name(self):
        """Prénom d'affichage : $QUIZ_USER_NAME, sinon 1er mot du GECOS, sinon login capitalisé."""
        env = {k: v for k, v in os.environ.items() if k != "QUIZ_USER_NAME"}
        fake = type("pw", (), {})
        with mock.patch.dict(os.environ, env, clear=True):
            fake.pw_gecos = "Grace Hopper,Bureau 3,,"
            with mock.patch.object(serve, "pwd", mock.Mock(getpwuid=lambda uid: fake)):
                self.assertEqual(serve.display_name(), "Grace")
            fake.pw_gecos = ""
            with mock.patch.object(serve, "pwd", mock.Mock(getpwuid=lambda uid: fake)), \
                    mock.patch.object(serve.getpass, "getuser", lambda: "ada"):
                self.assertEqual(serve.display_name(), "Ada")
            with mock.patch.object(serve, "pwd", None), \
                    mock.patch.object(serve.getpass, "getuser", mock.Mock(side_effect=OSError("pas de login"))):
                self.assertIsNone(serve.display_name())

    def test_old_server_warning(self):
        out = io.StringIO()
        with mock.patch.object(serve, "running_instance", lambda port: {"app": "course-quiz", "schema": 1}), \
                mock.patch.object(sys, "argv", ["serve.py", "--port", "1"]), contextlib.redirect_stdout(out):
            self.assertEqual(serve.main(), 0)
        self.assertIn("⚠ une ancienne version du serveur tourne (interface d'avant", out.getvalue())
        out = io.StringIO()
        with mock.patch.object(serve, "running_instance", lambda port: {"app": "course-quiz", "api": 2}), \
                mock.patch.object(sys, "argv", ["serve.py", "--port", "1"]), contextlib.redirect_stdout(out):
            serve.main()
        self.assertIn("ancienne version", out.getvalue())  # api 2 : avant les pages de cours et /api/prefs
        out = io.StringIO()
        with mock.patch.object(serve, "running_instance", lambda port: {"app": "course-quiz", "api": 3}), \
                mock.patch.object(sys, "argv", ["serve.py", "--port", "1"]), contextlib.redirect_stdout(out):
            serve.main()
        self.assertIn("ancienne version", out.getvalue())  # api 3 : avant cheat sheet, slides et corbeille
        out = io.StringIO()
        with mock.patch.object(serve, "running_instance", lambda port: {"app": "course-quiz", "api": 4}), \
                mock.patch.object(sys, "argv", ["serve.py", "--port", "1"]), contextlib.redirect_stdout(out):
            serve.main()
        self.assertNotIn("ancienne version", out.getvalue())

    @unittest.skipUnless(getattr(serve.chat_store, "STUB", False), "chat_store implémenté (W3)")
    def test_chats_stub_503(self):
        """Stub W0 de chat_store : ignoré dès que W3 retire chat_store.STUB."""
        self.assertEqual(self.req("GET", "/api/chats")[0], 503)

    @unittest.skipUnless(getattr(serve.claude_local, "STUB", False), "claude_local implémenté (W2)")
    def test_claude_status_stub_503(self):
        """Stub W0 de claude_local : ignoré dès que W2 retire claude_local.STUB."""
        self.assertEqual(self.req("GET", "/api/claude/status")[0], 503)

    def test_attempt_parts_flow(self):
        st, res = self.req("POST", "/api/quizzes/ma1-test-w01/attempts",
                           {"answers": ANSWERS, "part": "concept", "hints": {"A1": 1, "B1": 4}})
        self.assertEqual(st, 201, res)
        self.assertEqual(res["parts"], ["core"])
        self.assertEqual(list(res["totals"]["by_part"]), ["core"])
        path = self.qdir / "attempts" / (res["attempt_id"].split("@")[1] + ".json")
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((stored["parts"], stored["hints"]), (["core"], {"A1": 1}))
        st, res2 = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": ANSWERS, "parts": ["approfondir"]})
        self.assertEqual((st, res2["parts"]), (201, ["deep"]))
        for bad in ({"part": "nimportequoi"}, {"parts": []}, {"parts": 3}):
            st, err = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {}, **bad})
            self.assertEqual(st, 400, bad)
            self.assertIn("error", err)
        # GET recalcule sans réécrire le fichier
        stored["totals"] = {}
        ql.write_json_atomic(path, stored)
        before = path.read_bytes()
        st, got = self.req("GET", f"/api/attempts/{res['attempt_id']}")
        self.assertEqual(st, 200)
        self.assertIn("by_theme", got["attempt"]["totals"])
        self.assertFalse(got["quiz_changed"])
        self.assertEqual(path.read_bytes(), before)
        st, patched = self.req("PATCH", f"/api/attempts/{res['attempt_id']}/self", {"grades": {"B1": {"criteria": ["r1"]}}})
        self.assertEqual(st, 400)
        self.assertIn("hors du périmètre", patched["error"])

    def test_origin(self):
        evil = {"Origin": "http://evil.example"}
        self.assertEqual(self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {}}, evil)[0], 403)
        self.assertEqual(self.req("PATCH", "/api/attempts/ma1-test-w01@20000101-000000/self", {"grades": {}}, evil)[0], 403)
        self.assertEqual(self.req("POST", "/api/chats", {}, evil)[0], 403)
        self.assertEqual(self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {}},
                                  {"Origin": "http://evil.example:%d" % self.port})[0], 403)
        for origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            self.assertEqual(self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {}}, {"Origin": origin})[0], 201)

    def test_documented_error_messages_are_what_the_server_answers(self):
        """schema.md citait `{"error": "Origin non autorisée"}` alors que le serveur répond en anglais. Les exemples littéraux de la
        section « Garanties » sont confrontés à de vraies réponses, et tout littéral `{"error": "…"}` du schéma doit exister dans le code
        (constantes de chaîne des scripts : les littéraux coupés sur plusieurs lignes y sont déjà recollés)."""
        schema = (HERE.parent / "schema.md").read_text(encoding="utf-8")
        quoted = {json.loads('"%s"' % m) for m in re.findall(r'\{"error": "((?:[^"\\]|\\.)*)"\}', schema)}
        quoted.discard("<message>")                                   # le gabarit « forme de toute erreur » n'est pas un message
        self.assertNotIn("Origin non autorisée", schema)
        for want in ("Host not allowed", "Origin not allowed", "Content-Type application/json required", "request body too large", "invalid JSON"):
            self.assertIn(want, quoted)
        host = self.req("GET", "/api/index", None, {"Host": "evil.example"})
        origin = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {}}, {"Origin": "http://evil.example"})
        self.assertEqual((host[0], host[1]["error"]), (403, "Host not allowed"))
        self.assertEqual((origin[0], origin[1]["error"]), (403, "Origin not allowed"))
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        for ctype, body, want in (("text/plain", b"x", (415, "Content-Type application/json required")),
                                  ("application/json", b"{bad", (400, "invalid JSON"))):
            c.request("PUT", "/api/prefs", body=body, headers={"Host": f"127.0.0.1:{self.port}", "Content-Type": ctype})
            r = c.getresponse()
            self.assertEqual((r.status, json.loads(r.read())["error"]), want)
        c.close()
        known = set()
        for path in (HERE.parent / "scripts").glob("*.py"):
            known |= {n.value for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        for message in sorted(quoted):
            with self.subTest(message=message):
                self.assertIn(message, known)

    def test_delegation(self):
        calls = []

        def store(h, method, rest):
            calls.append(("store", method, rest, h.query()))
            h.send(200, {"ok": True})

        def local(h, method, rest):
            calls.append(("local", method, rest))
            if rest == ["status"]:
                return h.send(200, {"available": False})
            h.start_stream()
            h.stream_line({"type": "start", "chat_id": rest[0]})
            h.stream_line({"type": "delta", "text": "é"})
            if rest[1] == "stop":
                raise RuntimeError("boom")
            h.stream_line({"type": "done", "text": "é"})

        with mock.patch.object(serve.chat_store, "handle", store), mock.patch.object(serve.claude_local, "handle", local):
            self.assertEqual(self.req("GET", "/api/chats?course=ma1-test&quiz=")[0], 200)
            self.assertEqual(self.req("PATCH", "/api/chats/abc", {"title": "x"})[0], 200)
            self.assertEqual(self.req("POST", "/api/chats/abc/other", {})[0], 200)
            self.assertEqual(self.req("GET", "/api/claude/status")[0], 200)
            r, content = self.req("POST", "/api/chats/abc/messages", {"text": "salut"}, raw=True)
            self.assertEqual((r.status, r.getheader("Content-Type")), (200, "application/x-ndjson; charset=utf-8"))
            self.assertIsNone(r.getheader("Content-Length"))
            lines = [json.loads(line) for line in content.decode("utf-8").splitlines()]
            self.assertEqual([e["type"] for e in lines], ["start", "delta", "done"])
            r, content = self.req("POST", "/api/chats/abc/stop", {}, raw=True)
            lines = [json.loads(line) for line in content.decode("utf-8").splitlines()]
            self.assertEqual(lines[-1]["type"], "error")
        self.assertEqual(calls[0], ("store", "GET", [], {"course": "ma1-test", "quiz": ""}))
        self.assertEqual(calls[1][:3], ("store", "PATCH", ["abc"]))
        self.assertEqual(calls[2][:3], ("store", "POST", ["abc", "other"]))
        self.assertEqual(calls[3], ("local", "GET", ["status"]))
        self.assertEqual(calls[4], ("local", "POST", ["abc", "messages"]))

        def broken(h, method, rest):
            raise KeyError("x")

        with mock.patch.object(serve.chat_store, "handle", broken), \
                mock.patch.object(serve.stats, "build", lambda root: 1 / 0):
            st, err = self.req("GET", "/api/chats/abc")
            self.assertEqual(st, 500)
            self.assertIn("error", err)
            self.assertEqual(self.req("GET", "/api/stats")[0], 500)

    def raw(self, request):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request.encode("ascii"))
            chunks = []
            while chunk := sock.recv(65536):
                chunks.append(chunk)
        return b"".join(chunks)

    def test_delegation_guards(self):
        calls = []

        def spy(h, method, rest):
            calls.append(rest)
            h.send(200, {"stopped": False})

        uid = "12345678-1234-1234-1234-123456789abc"
        with mock.patch.object(serve.chat_store, "handle", spy), mock.patch.object(serve.claude_local, "handle", spy):
            for ctype in ("text/plain", "application/x-www-form-urlencoded"):
                st, err = self.req("POST", f"/api/chats/{uid}/stop", headers={"Content-Type": ctype})
                self.assertEqual(st, 415, ctype)
                self.assertIn("error", err)
            self.assertEqual(self.req("PATCH", f"/api/chats/{uid}", headers={"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(self.req("POST", f"/api/chats/{uid}%0A/messages", {"text": "x"})[0], 404)
            self.assertEqual(self.req("GET", f"/api/chats/{uid}%00")[0], 404)
            self.assertEqual(calls, [])
            self.assertEqual(self.req("POST", f"/api/chats/{uid}/stop", {})[0], 200)
            self.assertEqual(calls, [[uid, "stop"]])

        def partial(h, method, rest):
            h.send_response(200)
            h.send_header("Content-Type", "application/x-ndjson")
            raise RuntimeError("boom")

        with mock.patch.object(serve.chat_store, "handle", partial):
            data = self.raw(f"GET /api/chats HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n\r\n")
            self.assertEqual(data.count(b"HTTP/1.0 "), 1, data)
            self.assertTrue(data.startswith(b"HTTP/1.0 500"), data)
            self.assertNotIn(b"x-ndjson", data)
        with mock.patch.object(serve.chat_store, "handle", lambda h, m, r: None):
            st, err = self.req("GET", "/api/chats")
            self.assertEqual(st, 500)
            self.assertIn("sent no response", err["error"])

    def test_running_instance_non_http(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)

        def banner():
            conn, _ = srv.accept()
            with conn:
                conn.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")

        t = threading.Thread(target=banner, daemon=True)
        t.start()
        try:
            self.assertIsNone(serve.running_instance(srv.getsockname()[1]))
        finally:
            t.join(5)
            srv.close()


class TestChatIds(unittest.TestCase):
    def test_fullmatch(self):
        import chat_store
        uid = "12345678-1234-1234-1234-123456789abc"
        self.assertTrue(chat_store.is_chat_id(uid))
        for bad in (uid + "\n", uid.upper(), "abc", None, 3):
            self.assertFalse(chat_store.is_chat_id(bad), bad)
        tmp = Path(tempfile.mkdtemp())
        try:
            cwd = tmp / "cwd"
            with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_PROJECTS": str(tmp / "projects")}):
                d = chat_store.project_dir_for(cwd)
                d.mkdir(parents=True)
                (d / f"{uid}.jsonl").write_text("{}\n", encoding="utf-8")
                (d / f"{uid}\n.jsonl").write_text("{}\n", encoding="utf-8")
                self.assertEqual(chat_store.transcript_path(uid, cwd), d / f"{uid}.jsonl")
                self.assertIsNone(chat_store.transcript_path(uid + "\n", cwd))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
