"""Tests du skill course-quiz : python3 -m unittest discover <skill>/tests"""
import copy
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
# Aucun test ne doit lancer la vraie CLI claude : les serveurs de test ne corrigent pas automatiquement les
# tentatives soumises (tous les modules de test importent celui-ci). test_autograde la réactive, avec le faux binaire.
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import quizlib as ql  # noqa: E402
import render as rd  # noqa: E402
import serve  # noqa: E402

NOTE = HERE / "fixture-note.md"


def fixture():
    quiz = json.loads((HERE / "fixture-quiz.json").read_text(encoding="utf-8"))
    info = ql.extract(NOTE, [1])
    quiz["source"].update({"note": str(NOTE), "ranges": info["ranges"], "sha256": info["sha256"]})
    return quiz


def q_by_id(quiz, qid):
    return next(q for q in quiz["questions"] if q["id"] == qid)


class TestNotes(unittest.TestCase):
    def test_week_range_and_outline(self):
        info = ql.extract(NOTE, [1])
        self.assertEqual(info["ranges"][0][0], 5)
        leaves = [s["title"] for s in info["sections"] if s["must_cover"]]
        self.assertEqual(leaves, ["Update rule", "Step size", "Loss functions"])
        extra = next(s for s in info["sections"] if s["title"] == "Additional notes")
        self.assertTrue(extra["not_exam"])
        self.assertEqual(next(s for s in info["sections"] if s["title"] == "Step size")["pages"], "p3–4")

    def test_missing_week(self):
        with self.assertRaises(ValueError):
            ql.extract(NOTE, [2])

    def test_lines(self):
        info = ql.extract(NOTE, None, [(8, 15)])
        self.assertEqual(info["ranges"], [[8, 15]])

    def test_match_heading(self):
        sections, _ = ql.outline(NOTE.read_text().splitlines(), [(5, 29)])
        self.assertEqual(len(ql.match_heading(sections, "Gradient descent › Step size")), 1)
        self.assertEqual(len(ql.match_heading(sections, "step size")), 1)
        self.assertEqual(ql.match_heading(sections, "Nope"), [])

    def test_micro_anchor(self):
        self.assertEqual(ql.split_anchor("Opportunity cost *(p. 34–36)*"), ("Opportunity cost", "p. 34–36"))


class TestValidate(unittest.TestCase):
    def assertError(self, quiz, needle):
        errors, _, _ = ql.validate(quiz, None, check_note=True)
        self.assertTrue(any(needle in e for e in errors), f"« {needle} » absent de {errors}")

    def test_fixture_clean(self):
        errors, warnings, info = ql.validate(fixture(), None, check_note=True)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(info["coverage"], {"leaves": 3, "covered": 3, "skipped": 0})

    def test_unescaped_latex(self):
        raw = (HERE / "fixture-quiz.json").read_text().replace("$\\\\gamma$?", "$\\theta$?")
        quiz = json.loads(raw)
        quiz["source"] = fixture()["source"]
        self.assertError(quiz, "caractère de contrôle")

    def test_nabla_newline(self):
        quiz = fixture()
        q_by_id(quiz, "B2")["explanation"] = "$\nabla L = 0$"
        self.assertError(quiz, "retour à la ligne dans une formule inline")

    def test_rubric_sum(self):
        quiz = fixture()
        q_by_id(quiz, "A4")["answer"]["rubric"][0]["points"] = 3
        self.assertError(quiz, "totalise")

    def test_duplicate_id(self):
        quiz = fixture()
        quiz["questions"][1]["id"] = "A1"
        self.assertError(quiz, "dupliqué")

    def test_multi_all_correct(self):
        quiz = fixture()
        q_by_id(quiz, "A2")["answer"]["correct"] = ["a", "b", "c", "d"]
        self.assertError(quiz, "toutes les options sont justes")

    def test_forbidden_markdown(self):
        quiz = fixture()
        q_by_id(quiz, "A1")["prompt"] = "See ![[x.png]]"
        self.assertError(quiz, "embed Obsidian")

    def test_unknown_concept(self):
        quiz = fixture()
        q_by_id(quiz, "A1")["concepts"] = ["nope"]
        self.assertError(quiz, "non déclaré")

    def test_bad_source_ref(self):
        quiz = fixture()
        q_by_id(quiz, "A1")["source_ref"]["heading"] = "Nonexistent heading"
        self.assertError(quiz, "ne correspond à aucun titre")

    def test_uncovered_warning(self):
        quiz = fixture()
        quiz["questions"] = [q for q in quiz["questions"] if q["id"] not in ("A2", "B1", "B2")]
        _, warnings, _ = ql.validate(quiz, None, check_note=True)
        self.assertTrue(any("Step size" in w for w in warnings), warnings)

    def test_odd_dollar(self):
        quiz = fixture()
        q_by_id(quiz, "A3")["prompt"] = "It costs $5 more."
        self.assertError(quiz, "impair de $")


class TestGrading(unittest.TestCase):
    def setUp(self):
        self.quiz = fixture()

    def grade(self, qid, answer):
        return ql.auto_grade(q_by_id(self.quiz, qid), answer)["score"]

    def test_multi_partial(self):
        self.assertEqual(self.grade("A2", {"choices": ["a", "c"]}), 2)
        self.assertEqual(self.grade("A2", {"choices": ["a"]}), 1)
        self.assertEqual(self.grade("A2", {"choices": ["a", "b"]}), 0)
        self.assertEqual(self.grade("A2", {"choices": ["a", "b", "c", "d"]}), 0)
        self.assertEqual(self.grade("A2", {"choices": ["a", "c", "d"]}), 1)

    def test_numeric(self):
        for raw, ok in (("0,25", True), ("0.255", True), ("1/4", True), ("25 %", False), ("0.27", False), ("abc", False)):
            a = ql.sanitize_answers(self.quiz, {"B2": {"raw": raw}})["B2"]
            self.assertEqual(self.grade("B2", a) > 0, ok, raw)

    def test_tf_cap_and_layers(self):
        att = ql.new_attempt(self.quiz, HERE / "fixture-quiz.json",
                             {"B1": {"value": True, "text": "step size"}, "A4": {"text": "squared errors"}, "A1": {"choice": "b"}})
        res = att["grading"]["B1"]["result"]
        self.assertEqual((res["score"], res["rubric_by"]), (0, "cap"))
        self.assertEqual(att["grading"]["A4"]["result"]["pending"], 2)
        self.assertEqual(att["grading"]["B3"]["result"]["rubric_by"], "empty")
        self.assertEqual(att["status"], "submitted")
        ql.apply_self(self.quiz, att, {"A4": {"criteria": ["r1", "r2"]}})
        self.assertEqual(att["status"], "self_graded")
        self.assertEqual(att["grading"]["A4"]["result"]["score"], 2)
        self.assertEqual(att["totals"]["score"], 3)
        review = {"attempt_id": att["attempt_id"], "summary": "ok",
                  "questions": {"A4": {"criteria": ["r1"], "feedback": "Missing the consequence."},
                                "B1": {"criteria": [], "feedback": "Wrong verdict."}},
                  "weak_concepts": [{"concept": "loss-robustness", "why": "x"}]}
        ql.apply_review(self.quiz, att, review)
        self.assertEqual(att["status"], "reviewed")
        self.assertEqual(att["grading"]["A4"]["self"]["criteria"], ["r1", "r2"])
        self.assertEqual(att["grading"]["A4"]["result"]["score"], 1)
        self.assertEqual(att["totals"]["calibration"], {"questions": 1, "self": 2.0, "claude": 1.0, "max": 2.0})
        snapshot = copy.deepcopy(att["grading"])
        ql.apply_review(self.quiz, att, review)
        for qid in snapshot:
            for layer in ("self", "auto", "result"):
                self.assertEqual(snapshot[qid].get(layer), att["grading"][qid].get(layer))

    def test_override_auto(self):
        att = ql.new_attempt(self.quiz, HERE / "fixture-quiz.json", {"A1": {"choice": "a"}})
        ql.apply_review(self.quiz, att, {"summary": "s", "questions": {"A1": {"override_auto": {"score": 1, "reason": "key was wrong"}}}})
        self.assertEqual(att["grading"]["A1"]["result"]["score"], 1)

    def test_review_rejects_bad_criteria(self):
        att = ql.new_attempt(self.quiz, HERE / "fixture-quiz.json", {"A4": {"text": "x"}})
        with self.assertRaises(ValueError):
            ql.apply_review(self.quiz, att, {"summary": "s", "questions": {"A4": {"criteria": ["r9"]}}})
        with self.assertRaises(ValueError):
            ql.apply_review(self.quiz, att, {"summary": "s", "questions": {}})

    def test_sanitize(self):
        clean = ql.sanitize_answers(self.quiz, {"A1": {"choice": "z"}, "A2": {"choices": ["c", "a", "x"]}, "ZZ": {"text": "x"},
                                                "A3": {"value": "true"}, "A4": {"text": "   "}})
        self.assertEqual(clean, {"A2": {"choices": ["a", "c"]}})


class TestRender(unittest.TestCase):
    def test_render(self):
        quiz = fixture()
        qmd, cmd = rd.quiz_md(quiz), rd.correction_md(quiz)
        self.assertIn("### B3", qmd)
        self.assertNotIn("Squaring the error gives", qmd)
        self.assertIn("Squaring the error gives", cmd)
        self.assertIn("✅ **b)**", cmd)
        view = json.dumps(ql.student_view(quiz))
        for leak in ('"answer"', "model_answer", "option_feedback", "explanation", "rubric"):
            self.assertNotIn(leak, view)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.qdir = cls.tmp / "Ma1" / "Test" / "quizzes" / "W01"
        cls.qdir.mkdir(parents=True)
        ql.write_json_atomic(cls.qdir / "quiz.json", fixture())
        cls.server = serve.make_server(cls.tmp, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        import os
        os.environ["QUIZ_QUIET"] = "1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp)

    def req(self, method, path, body=None, ctype="application/json", host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            headers["Content-Type"] = ctype
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw

    def test_flow(self):
        self.assertEqual(self.req("GET", "/api/ping")[1]["app"], "course-quiz")
        st, idx = self.req("GET", "/api/index")
        self.assertEqual(idx["courses"][0]["quizzes"][0]["id"], "ma1-test-w01")
        st, view = self.req("GET", "/api/quizzes/ma1-test-w01")
        self.assertEqual(st, 200)
        self.assertNotIn("model_answer", json.dumps(view))
        answers = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True},
                   "A4": {"text": "squares"}, "B1": {"value": False, "text": "step size too big"}, "B2": {"raw": "0,25"},
                   "B3": {"text": "MAE"}}
        st, res = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": answers, "started_at": "2026-09-14T10:00:00+02:00"})
        self.assertEqual(st, 201, res)
        self.assertEqual(res["totals"]["score"], 7)          # portions automatiques : 1+2+1+1+2
        self.assertEqual(res["totals"]["pending_points"], 8)  # A4 2 + B1 2 + B3 4
        st2, res2 = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {}})
        self.assertNotEqual(res["attempt_id"], res2["attempt_id"])
        self.assertEqual(len(list((self.qdir / "attempts").glob("*.json"))), 2)
        st, got = self.req("GET", f"/api/attempts/{res['attempt_id']}")
        self.assertEqual(got["attempt"]["status"], "submitted")
        st, patched = self.req("PATCH", f"/api/attempts/{res['attempt_id']}/self",
                               {"grades": {"A4": {"criteria": ["r1"]}, "B1": {"criteria": ["r1", "r2"]}, "B3": {"criteria": ["r1"]}}})
        self.assertEqual(st, 200, patched)
        self.assertEqual(patched["attempt"]["totals"]["score"], 11)
        self.assertEqual(patched["attempt"]["status"], "self_graded")

    def test_security(self):
        self.assertEqual(self.req("POST", "/api/quizzes/ma1-test-w01/attempts", b"{}", ctype="text/plain")[0], 415)
        self.assertEqual(self.req("GET", "/api/index", host="evil.example")[0], 403)
        self.assertEqual(self.req("GET", "/api/attempts/..%2F..%2Fetc%2Fpasswd")[0], 404)
        self.assertEqual(self.req("GET", "/vendor/katex/../../scripts/quizlib.py")[0], 404)
        self.assertEqual(self.req("GET", "/assets/../scripts/quizlib.py")[0], 404)
        self.assertEqual(self.req("PATCH", "/api/attempts/ma1-test-w01@20000101-000000/self", {"grades": {}})[0], 404)
        self.assertEqual(self.req("GET", "/api/quizzes/unknown")[0], 404)

    def test_pages(self):
        st, body = self.req("GET", "/q/ma1-test-w01")
        self.assertEqual(st, 200)
        self.assertIn(b"app.js", body)
        self.assertEqual(self.req("GET", "/assets/app.js")[0], 200)


class TestSlot(unittest.TestCase):
    def test_versions(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            course = tmp / "Ma1" / "Test"
            s = ql.slot(course, [3], root=tmp)
            self.assertEqual((s["label"], s["id"]), ("W03", "ma1-test-w03"))
            (course / "quizzes" / "W03" / "attempts").mkdir(parents=True)
            (course / "quizzes" / "W03" / "attempts" / "20260101-000000.json").write_text("{}")
            s = ql.slot(course, [3], root=tmp)
            self.assertEqual((s["label"], s["id"]), ("W03-v2", "ma1-test-w03-v2"))
            self.assertEqual(ql.slot(course, [1, 2], root=tmp)["label"], "W01-W02")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
