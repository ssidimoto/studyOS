"""Tests de scripts/stats.py (GET /api/stats : pages de cours, thématiques ; profil du chat) :
python3 -m unittest discover -s tests -p 'test_stats.py'

Toutes les valeurs attendues sont calculées à la main à partir de tests/fixture-quiz.json
(A1 single 1 pt, A2 multi 2, A3 tf 1, A4 open 2, B1 tf 1+2, B2 numeric 2, B3 open 4)."""
import copy
import hashlib
import http.client
import json
import os
import shutil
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
import sandbox  # noqa: E402
import serve  # noqa: E402
import stats  # noqa: E402
import test_quiz as base  # noqa: E402  (module importé, pas ses classes : pas de double exécution)

ANSWERS = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True},
           "A4": {"text": "squares"}, "B1": {"value": False, "text": "step size too big"}, "B2": {"raw": "0,25"},
           "B3": {"text": "MAE"}}
W01, W02, L01 = "ma1-test-w01", "ma1-test-w02", "ba3-legacy-l01"
OLD, NEW, EMPTY, REV, LEG = (f"{W01}@20260901-100000", f"{W01}@20260910-100000", f"{W01}@20260912-100000",
                             f"{W02}@20260914-130000", f"{L01}@20260905-100000")
KPI_KEYS = {"quizzes", "parts_total", "parts_done", "attempts", "attempts_answered", "study_time_s", "avg_percent",
            "pending_points", "pending_attempts", "reviewed", "hints", "mastery", "last_activity"}
M_KEYS = {"score", "max", "pending", "graded_max", "percent", "level"}
QT_KEYS = {"quiz_id", "question_id", "part", "type", "prompt", "max_points", "score", "pending", "correct", "attempt_id"}


def M(score, mx, pending, percent, lvl):
    return {"score": score, "max": mx, "pending": pending, "graded_max": mx - pending, "percent": percent, "level": lvl}


def MP(m, core, deep):
    return {**m, "by_part": {"core": core, "deep": deep}}


NONE = M(0, 0, 0, None, "non_evalue")


def write_attempt(qdir, quiz, stem, answers, submitted, started=None, parts=None, hints=None,
                  self_grades=None, review=None, legacy=False):
    att = ql.new_attempt(quiz, qdir / "quiz.json", answers, started_at=started, submitted_at=submitted,
                         parts=parts, hints=hints)
    att["attempt_id"] = f"{quiz['id']}@{stem}"
    if self_grades:
        ql.apply_self(quiz, att, self_grades)
    if review:
        ql.apply_review(quiz, att, {"attempt_id": att["attempt_id"], **review})
    if legacy:  # tentative ancienne : ni parts ni hints
        del att["parts"], att["hints"]
    ql.write_json_atomic(qdir / "attempts" / f"{stem}.json", att)
    return att


def make_root(tmp):
    """Ma1/Test (W01 avec 3 tentatives, W02 avec 1 tentative corrigée par Claude) + Ba3/Legacy (quiz sans thèmes)."""
    w01 = base.fixture()
    d01 = tmp / "Ma1" / "Test" / "quizzes" / "W01"
    ql.write_json_atomic(d01 / "quiz.json", w01)
    # OLD : tentative ancienne complète ; A4 → r1 (1/2), B1 → aucun critère (1/3), B3 en attente (4 pts)
    old = write_attempt(d01, w01, "20260901-100000", ANSWERS, "2026-09-01T10:00:00+02:00", "2026-09-01T09:30:00+02:00",
                        self_grades={"A4": {"criteria": ["r1"]}, "B1": {"criteria": []}}, legacy=True)
    old.update(status="reviewed", totals={"score": 99, "max": 1})  # caches périmés : stats doit recalculer
    ql.write_json_atomic(d01 / "attempts" / "20260901-100000.json", old)
    # NEW : Concept seule, plus récente ; A1 faux 0/1, A2 à moitié 1/2, A3 1/1, A4 auto-corrigée 2/2
    write_attempt(d01, w01, "20260910-100000", {"A1": {"choice": "a"}, "A2": {"choices": ["a"]}, "A3": {"value": True},
                                                "A4": {"text": "x"}},
                  "2026-09-10T10:00:00+02:00", "2026-09-10T09:50:00+02:00", parts=["core"], hints={"A1": 2, "A2": 1},
                  self_grades={"A4": {"criteria": ["r1", "r2"]}})
    # EMPTY : Approfondir seule, encore plus récente mais sans aucune réponse
    write_attempt(d01, w01, "20260912-100000", {}, "2026-09-12T10:00:00+02:00", parts=["deep"])

    w02 = base.fixture()
    w02.update(id=W02, created_at="2026-09-14T12:00:00+02:00", scope={"label": "W02", "weeks": [2]},
               keywords=["Gradient descent", "Momentum"])
    w02["themes"][0].update(label="Descente de gradient", keywords=["Learning Rate"])
    w02["concepts"][0]["label"] = "Règle de mise à jour"
    d02 = tmp / "Ma1" / "Test" / "quizzes" / "W02"
    ql.write_json_atomic(d02 / "quiz.json", w02)
    # REV : Concept seule, corrigée par Claude ; A1 1/1, A2 2/2, A3 faux 0/1, A4 r1 1/2
    write_attempt(d02, w02, "20260914-130000", {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]},
                                                "A3": {"value": False}, "A4": {"text": "squared errors"}},
                  "2026-09-14T13:00:00+02:00", "2026-09-14T12:40:00+02:00", parts=["core"], hints={"A4": 1},
                  review={"questions": {"A4": {"criteria": ["r1"], "feedback": "Incomplet."}}, "summary": "Bien."})

    leg = base.fixture()
    leg.update(id=L01, scope={"label": "L01", "weeks": [1]},
               course={"id": "legacy", "name": "Legacy course", "semester": "Ba3", "dir": "Ba3/Legacy", "moc": ""})
    del leg["themes"], leg["keywords"]
    for q in leg["questions"]:
        if q["id"] != "A1":  # A1 garde un theme non déclaré par son quiz : il va aussi sous _autres
            del q["theme"]
    dl = tmp / "Ba3" / "Legacy" / "quizzes" / "L01"
    ql.write_json_atomic(dl / "quiz.json", leg)
    # LEG : tentative complète, seule A1 répondue (1/1) → Approfondir vide
    write_attempt(dl, leg, "20260905-100000", {"A1": {"choice": "b"}}, "2026-09-05T10:00:00+02:00",
                  "2026-09-05T09:55:00+02:00", parts=["core", "deep"])


def tree_hash(root):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob("*")) if p.is_file()}


class TestStatsBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        make_root(cls.tmp)
        before = tree_hash(cls.tmp)
        cls.data = stats.build(cls.tmp)
        cls.read_only = before == tree_hash(cls.tmp)
        cls.courses = {c["key"]: c for s in cls.data["semesters"] for c in s["courses"]}
        cls.test = cls.courses["Ma1/Test"]
        cls.legacy = cls.courses["Ba3/Legacy"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def quiz(self, course, qid):
        return next(q for q in course["quizzes"] if q["id"] == qid)

    def theme(self, course, tid):
        return next(t for t in course["themes"] if t["id"] == tid)

    def concept(self, course, cid):
        return next(c for t in course["themes"] for c in t["concepts"] if c["id"] == cid)

    def test_module(self):
        self.assertFalse(hasattr(stats, "STUB"))
        self.assertEqual(stats.course_slug({"semester": "Ma1", "id": "CorpStrat"}), "ma1-corpstrat")
        for pct, lvl in ((None, "non_evalue"), (100, "maitrise"), (80, "maitrise"), (79.9, "en_cours"),
                         (50, "en_cours"), (49.9, "a_revoir"), (0, "a_revoir")):
            self.assertEqual(stats.level(pct), lvl, pct)
        self.assertTrue(self.read_only, "build ne doit rien écrire")
        json.dumps(self.data)

    def test_shape_and_order(self):
        d = self.data
        self.assertEqual(set(d), {"schema_version", "generated_at", "levels", "kpis", "errors", "semesters"})
        self.assertEqual((d["schema_version"], d["levels"], d["errors"]), (1, {"maitrise": 80, "en_cours": 50}, []))
        self.assertEqual([(s["key"], s["label"]) for s in d["semesters"]], [("Ba3", "Ba3"), ("Ma1", "Ma1")])
        self.assertEqual([[c["key"] for c in s["courses"]] for s in d["semesters"]], [["Ba3/Legacy"], ["Ma1/Test"]])
        t = self.test
        self.assertEqual((t["slug"], t["id"], t["name"], t["semester"]), ("ma1-test", "test", "Test course", "Ma1"))
        self.assertEqual(self.legacy["slug"], "ba3-legacy")
        self.assertEqual(set(t), {"key", "slug", "id", "name", "semester", "kpis", "mastery", "trend", "weakest",
                                  "keywords", "themes", "quizzes", "notes_count"})
        self.assertEqual(t["notes_count"], 1)                          # la cheat sheet, toujours présente ; les notes sont comptées par quizlib.notes_count
        self.assertEqual([q["id"] for q in t["quizzes"]], [W01, W02])
        q = self.quiz(t, W01)
        self.assertEqual({k: q[k] for k in ("title", "label", "created_at", "keywords", "themes", "questions",
                                            "max_points", "attempts")},
                         {"title": "Test course — Week 1: Optimization basics", "label": "W01",
                          "created_at": "2026-09-14T10:00:00+02:00", "keywords": base.fixture()["keywords"],
                          "themes": ["gradient-descent", "loss-functions"], "questions": 7, "max_points": 15,
                          "attempts": 3})

    def test_pending_excluded_from_denominator(self):
        deep = self.quiz(self.test, W01)["mastery"]["by_part"]["deep"]
        # OLD sur Approfondir : B1 1/3, B2 2/2, B3 0/4 dont 4 en attente → 3 / (9 − 4) = 60 %
        self.assertEqual(deep, M(3, 9, 4, 60.0, "en_cours"))
        self.assertEqual(self.quiz(self.test, W01)["parts"]["deep"]["last_percent"], 60.0)
        # W01 : Concept de NEW (4/6) + Approfondir de OLD (3/9, 4 en attente) → 7 / 11
        self.assertEqual(self.quiz(self.test, W01)["mastery"],
                         MP(M(7, 15, 4, 63.6, "en_cours"), M(4, 6, 0, 66.7, "en_cours"), deep))

    def test_retained_attempt_per_part(self):
        parts = self.quiz(self.test, W01)["parts"]
        self.assertEqual(parts["core"], {"status": "auto_corrige", "questions": 4, "points": 6.0, "minutes": 10,
                                         "attempts": 2, "best_percent": 83.3, "last_percent": 66.7,
                                         "last_attempt_id": NEW, "last_at": "2026-09-10T10:00:00+02:00", "hints": 3})
        # EMPTY est plus récente et couvre Approfondir, mais vide → OLD reste retenue
        self.assertEqual(parts["deep"], {"status": "soumis", "questions": 3, "points": 9.0, "minutes": 15,
                                         "attempts": 2, "best_percent": 60.0, "last_percent": 60.0,
                                         "last_attempt_id": OLD, "last_at": "2026-09-01T10:00:00+02:00", "hints": 0})
        rows = {(r["quiz_id"], r["question_id"]): r for r in self.concept(self.test, "gd-update")["questions"]}
        self.assertEqual(list(rows), [(W01, "A1"), (W01, "B3"), (W02, "A1")])
        self.assertEqual(rows[(W01, "A1")], {"quiz_id": W01, "question_id": "A1", "part": "core", "skill": "define",
                                             "score": 0, "max": 1, "pending": 0, "correct": False, "attempt_id": NEW,
                                             "at": "2026-09-10T10:00:00+02:00", "hints": 2})
        self.assertEqual(rows[(W01, "B3")], {"quiz_id": W01, "question_id": "B3", "part": "deep", "skill": "synthesize",
                                             "score": 0, "max": 4, "pending": 4, "correct": None, "attempt_id": OLD,
                                             "at": "2026-09-01T10:00:00+02:00", "hints": 0})
        self.assertIs(rows[(W02, "A1")]["correct"], True)

    def test_empty_part_not_started(self):
        deep = self.quiz(self.legacy, L01)["parts"]["deep"]
        self.assertEqual(deep, {"status": "non_commence", "questions": 3, "points": 9.0, "minutes": 15, "attempts": 1,
                                "best_percent": None, "last_percent": None, "last_attempt_id": None, "last_at": None,
                                "hints": 0})
        w02 = self.quiz(self.test, W02)
        self.assertEqual((w02["parts"]["deep"]["status"], w02["parts"]["deep"]["attempts"]), ("non_commence", 0))
        self.assertEqual(w02["mastery"], MP(M(4, 6, 0, 66.7, "en_cours"), M(4, 6, 0, 66.7, "en_cours"), NONE))

    def test_statuses(self):
        self.assertEqual(self.quiz(self.test, W02)["parts"]["core"]["status"], "corrige_claude")
        self.assertEqual(self.quiz(self.legacy, L01)["parts"]["core"]["status"], "auto_corrige")
        # OLD porte status "reviewed" en cache, mais sans couche claude : recalculée → soumis
        self.assertEqual(self.quiz(self.test, W01)["parts"]["deep"]["status"], "soumis")

    def test_themes_and_multi_concept_question(self):
        t = self.test
        self.assertEqual([th["id"] for th in t["themes"]], ["gradient-descent", "loss-functions"])
        gd, loss = self.theme(t, "gradient-descent"), self.theme(t, "loss-functions")
        self.assertEqual(gd["label"], "Descente de gradient")  # quiz le plus récent (W02)
        self.assertEqual(gd["keywords"], ["Learning Rate", "first-order method"])
        self.assertEqual((gd["quizzes"], loss["quizzes"]), ([W01, W02], [W01, W02]))
        # gradient-descent : W01 A1 0/1, A2 1/2, B1 1/3, B2 2/2 + W02 A1 1/1, A2 2/2
        self.assertEqual(gd["mastery"], MP(M(7, 11, 0, 63.6, "en_cours"), M(4, 6, 0, 66.7, "en_cours"),
                                           M(3, 5, 0, 60.0, "en_cours")))
        # loss-functions : W01 A3 1/1, A4 2/2, B3 0/4 (4 en attente) + W02 A3 0/1, A4 1/2 ; B3 compté une fois
        self.assertEqual(loss["mastery"], MP(M(4, 10, 4, 66.7, "en_cours"), M(4, 6, 0, 66.7, "en_cours"),
                                             M(0, 4, 4, None, "non_evalue")))
        self.assertEqual(gd["mastery"]["max"] + loss["mastery"]["max"], t["mastery"]["max"])
        self.assertEqual(t["mastery"], MP(M(11, 21, 4, 64.7, "en_cours"), M(8, 12, 0, 66.7, "en_cours"),
                                          M(3, 9, 4, 60.0, "en_cours")))
        self.assertEqual([c["id"] for c in gd["concepts"]], ["gd-update", "step-size"])
        self.assertEqual([c["id"] for c in loss["concepts"]], ["loss-robustness"])
        # B3 (loss-robustness + gd-update) compte entièrement pour chacun de ses concepts
        gdu = self.concept(t, "gd-update")
        self.assertEqual(gdu["label"], "Règle de mise à jour")
        self.assertEqual(gdu["mastery"], MP(M(1, 6, 4, 50.0, "en_cours"), M(1, 2, 0, 50.0, "en_cours"),
                                            M(0, 4, 4, None, "non_evalue")))
        self.assertEqual(self.concept(t, "loss-robustness")["mastery"],
                         MP(M(4, 10, 4, 66.7, "en_cours"), M(4, 6, 0, 66.7, "en_cours"), M(0, 4, 4, None, "non_evalue")))
        self.assertEqual(self.concept(t, "step-size")["mastery"],
                         MP(M(6, 9, 0, 66.7, "en_cours"), M(3, 4, 0, 75.0, "en_cours"), M(3, 5, 0, 60.0, "en_cours")))

    def test_theme_questions_answered_or_not(self):
        """theme.questions : toutes les questions du thème, ordre du cours, résultat de la tentative retenue ou null."""
        def rows(course, tid):
            return [(q["quiz_id"], q["question_id"], q["part"], q["type"], q["max_points"], q["score"], q["pending"],
                     q["correct"], q["attempt_id"]) for q in self.theme(course, tid)["questions"]]
        # W01 : Concept retenue = NEW, Approfondir retenue = OLD (EMPTY vide) ; W02 : Concept = REV, Approfondir jamais faite
        self.assertEqual(rows(self.test, "gradient-descent"), [
            (W01, "A1", "core", "single", 1, 0, 0, False, NEW),
            (W01, "A2", "core", "multi", 2, 1, 0, False, NEW),
            (W01, "B1", "deep", "tf", 3, 1, 0, False, OLD),
            (W01, "B2", "deep", "numeric", 2, 2, 0, True, OLD),
            (W02, "A1", "core", "single", 1, 1, 0, True, REV),
            (W02, "A2", "core", "multi", 2, 2, 0, True, REV),
            (W02, "B1", "deep", "tf", 3, None, None, None, None),
            (W02, "B2", "deep", "numeric", 2, None, None, None, None)])
        self.assertEqual(rows(self.test, "loss-functions"), [
            (W01, "A3", "core", "tf", 1, 1, 0, True, NEW),
            (W01, "A4", "core", "open", 2, 2, 0, True, NEW),
            (W01, "B3", "deep", "open", 4, 0, 4, None, OLD),  # en attente de correction
            (W02, "A3", "core", "tf", 1, 0, 0, False, REV),
            (W02, "A4", "core", "open", 2, 1, 0, False, REV),
            (W02, "B3", "deep", "open", 4, None, None, None, None)])
        gd = self.theme(self.test, "gradient-descent")
        self.assertEqual(set(gd["questions"][0]), QT_KEYS)
        self.assertEqual(gd["questions"][0]["prompt"], base.q_by_id(base.fixture(), "A1")["prompt"])  # Markdown complet
        # chaque question du cours apparaît exactement une fois, tous thèmes confondus
        everything = [(q["quiz_id"], q["question_id"]) for th in self.test["themes"] for q in th["questions"]]
        self.assertEqual(len(everything), len(set(everything)))
        self.assertEqual(len(everything), sum(q["questions"] for q in self.test["quizzes"]))
        # quiz sans thèmes : tout sous _autres ; LEG couvre les deux parties mais seule Concept est non vide
        self.assertEqual(rows(self.legacy, "_autres"), [
            (L01, "A1", "core", "single", 1, 1, 0, True, LEG),
            (L01, "A2", "core", "multi", 2, 0, 0, False, LEG),
            (L01, "A3", "core", "tf", 1, 0, 0, False, LEG),
            (L01, "A4", "core", "open", 2, 0, 0, False, LEG),
            (L01, "B1", "deep", "tf", 3, None, None, None, None),
            (L01, "B2", "deep", "numeric", 2, None, None, None, None),
            (L01, "B3", "deep", "open", 4, None, None, None, None)])

    def test_autres_theme_for_quiz_without_themes(self):
        lg = self.legacy
        self.assertEqual(len(lg["themes"]), 1)
        th = lg["themes"][0]
        self.assertEqual({k: th[k] for k in ("id", "label", "keywords", "quizzes")},
                         {"id": "_autres", "label": "Other", "keywords": [], "quizzes": [L01]})
        self.assertEqual([c["id"] for c in th["concepts"]], ["gd-update", "step-size", "loss-robustness"])
        self.assertEqual(th["mastery"], MP(M(1, 6, 0, 16.7, "a_revoir"), M(1, 6, 0, 16.7, "a_revoir"), NONE))
        self.assertEqual(self.quiz(lg, L01)["themes"], ["_autres"])
        self.assertEqual(lg["keywords"], [])

    def test_kpis(self):
        test = {"quizzes": 2, "parts_total": 4, "parts_done": 3, "attempts": 4, "attempts_answered": 3,
                "study_time_s": 1800 + 600 + 1200, "avg_percent": 64.5,  # (66,7 + 60 + 66,7) / 3
                "pending_points": 4, "pending_attempts": 1, "reviewed": 1, "hints": 3 + 1,
                "mastery": M(11, 21, 4, 64.7, "en_cours"), "last_activity": "2026-09-14T13:00:00+02:00"}
        legacy = {"quizzes": 1, "parts_total": 2, "parts_done": 1, "attempts": 1, "attempts_answered": 1,
                  "study_time_s": 300, "avg_percent": 16.7, "pending_points": 0, "pending_attempts": 0, "reviewed": 0,
                  "hints": 0, "mastery": M(1, 6, 0, 16.7, "a_revoir"), "last_activity": "2026-09-05T10:00:00+02:00"}
        self.assertEqual(self.test["kpis"], test)
        self.assertEqual(self.legacy["kpis"], legacy)
        self.assertEqual([s["kpis"] for s in self.data["semesters"]], [legacy, test])
        self.assertEqual(self.data["kpis"], {
            "quizzes": 3, "parts_total": 6, "parts_done": 4, "attempts": 5, "attempts_answered": 4,
            "study_time_s": 3900, "avg_percent": 52.5,  # (66,7 + 60 + 66,7 + 16,7) / 4 = 52,525
            "pending_points": 4, "pending_attempts": 1, "reviewed": 1, "hints": 4,
            "mastery": M(12, 27, 4, 52.2, "en_cours"), "last_activity": "2026-09-14T13:00:00+02:00"})

    def test_trend(self):
        self.assertEqual(self.test["trend"], [
            {"at": "2026-09-01T10:00:00+02:00", "attempt_id": OLD, "quiz_id": W01, "quiz_label": "W01",
             "parts": ["core", "deep"], "percent": 72.7},  # 8 / (15 − 4)
            {"at": "2026-09-10T10:00:00+02:00", "attempt_id": NEW, "quiz_id": W01, "quiz_label": "W01",
             "parts": ["core"], "percent": 66.7},
            {"at": "2026-09-14T13:00:00+02:00", "attempt_id": REV, "quiz_id": W02, "quiz_label": "W02",
             "parts": ["core"], "percent": 66.7}])
        self.assertEqual([(p["attempt_id"], p["percent"]) for p in self.legacy["trend"]], [(LEG, 6.7)])  # 1 / 15

    def test_weakest(self):
        weak = self.test["weakest"]
        self.assertEqual([(w["concept_id"], w["theme_id"], w["mastery"]["percent"]) for w in weak],
                         [("gd-update", "gradient-descent", 50.0), ("step-size", "gradient-descent", 66.7),
                          ("loss-robustness", "loss-functions", 66.7)])
        self.assertEqual(weak[0]["label"], "Règle de mise à jour")
        self.assertEqual(weak[0]["mastery"], M(1, 6, 4, 50.0, "en_cours"))
        self.assertEqual(weak[0]["reread"], [{"quiz_id": W01, "question_id": "A1",
                                              "heading": "Gradient descent › Update rule", "pages": "p2"}])
        self.assertEqual(weak[1]["reread"], [
            {"quiz_id": W01, "question_id": "A2", "heading": "Step size", "pages": "p3–4"},
            {"quiz_id": W01, "question_id": "B1", "heading": "Gradient descent › Step size", "pages": "p3–4"}])
        self.assertEqual(weak[2]["reread"], [
            {"quiz_id": W02, "question_id": "A3", "heading": "Loss functions", "pages": "p5"},
            {"quiz_id": W02, "question_id": "A4", "heading": "Loss functions", "pages": "p5"}])
        lw = self.legacy["weakest"]
        self.assertEqual([(w["concept_id"], w["theme_id"], w["mastery"]["percent"]) for w in lw],
                         [("step-size", "_autres", 0.0), ("loss-robustness", "_autres", 0.0), ("gd-update", "_autres", 100.0)])
        self.assertEqual([r["question_id"] for r in lw[0]["reread"]], ["A2"])  # A2 sans réponse : ratée
        self.assertEqual(lw[2]["reread"], [])

    def test_keywords(self):
        kws = {k["word"]: k for k in self.test["keywords"]}
        self.assertEqual(list(kws), ["Gradient descent", "Momentum", "Learning Rate", "step size", "L-smooth", "MSE",
                                     "MAE", "outliers", "first-order method"])
        self.assertEqual(kws["Gradient descent"], {"word": "Gradient descent", "quizzes": [W01, W02], "themes": [],
                                                   "mastery": M(11, 21, 4, 64.7, "en_cours")})
        self.assertEqual(kws["Momentum"]["mastery"], M(4, 6, 0, 66.7, "en_cours"))
        self.assertEqual(kws["step size"]["mastery"], M(7, 15, 4, 63.6, "en_cours"))  # quiz W01
        self.assertEqual(kws["Learning Rate"], {"word": "Learning Rate", "quizzes": [W01, W02],
                                                "themes": ["gradient-descent"], "mastery": M(7, 11, 0, 63.6, "en_cours")})
        self.assertEqual((kws["first-order method"]["quizzes"], kws["first-order method"]["themes"]),
                         ([W01], ["gradient-descent"]))
        self.assertEqual(kws["first-order method"]["mastery"], M(7, 11, 0, 63.6, "en_cours"))  # thème, pas le quiz

    def test_profile(self):
        self.assertEqual(stats.student_profile(self.tmp, "Ma1/Test"), "\n".join([
            "Profil de révision — Test course (Ma1) : maîtrise 64,7 % (en cours) ; Concept 66,7 %, Approfondir 60 % ;"
            " 3/4 parties faites, 3 tentative(s). 4 pt en attente de correction.",
            "Thèmes les plus faibles : Descente de gradient 63,6 % ; Loss functions 66,7 %.",
            "Concepts à revoir : Règle de mise à jour (50 %) ; Choice of the step size (66,7 %) ;"
            " Robustness of MSE vs MAE to outliers (66,7 %).",
            "Parties non commencées : W02 Approfondir."]))
        one = stats.student_profile(self.tmp, "Ma1/Test", limit=1)
        self.assertIn("Thèmes les plus faibles : Descente de gradient 63,6 %.", one)
        self.assertIn("Concepts à revoir : Règle de mise à jour (50 %).", one)
        glob = stats.student_profile(self.tmp)
        self.assertTrue(glob.startswith("Profil de révision — 2 cours : maîtrise 52,2 % (en cours) ; "
                                        "Concept 50 %, Approfondir 60 % ; 4/6 parties faites"), glob)
        self.assertIn("Legacy course › Choice of the step size (0 %)", glob)
        self.assertIn("Test course › Descente de gradient 63,6 %", glob)
        self.assertNotIn("Other", glob)
        self.assertIn("Legacy course › L01 Approfondir ; Test course › W02 Approfondir.", glob)
        self.assertLessEqual(len(glob), 900)
        self.assertEqual(stats.student_profile(self.tmp, "Ma1/Inconnu"), "")
        mastered = copy.deepcopy(self.data)
        self.theme(mastered["semesters"][1]["courses"][0], "gradient-descent")["mastery"].update(percent=90.0, level="maitrise")
        self.assertIn("Thèmes les plus faibles : Loss functions 66,7 %.", stats.profile_text(mastered, "Ma1/Test"))
        # plafond de 900 caractères même avec des libellés très longs
        big = copy.deepcopy(self.data)
        for c in big["semesters"][1]["courses"]:
            for t in c["themes"]:
                t["label"] = "T" * 300
                for k in t["concepts"]:
                    k["label"] = "C" * 300
        with mock.patch.object(stats, "build", return_value=big):
            text = stats.student_profile("ignoré", limit=20)
        self.assertLessEqual(len(text), 900)
        self.assertTrue(text.startswith("Profil de révision — 2 cours"))

    def test_http_stats(self):
        os.environ["QUIZ_QUIET"] = "1"
        server = serve.make_server(self.tmp, 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/api/stats", headers={"Host": f"127.0.0.1:{port}"})
            r = c.getresponse()
            body = r.read()
            c.close()
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "application/json; charset=utf-8"))
        data = json.loads(body)
        self.assertEqual(set(data["kpis"]), KPI_KEYS)
        self.assertEqual(set(data["kpis"]["mastery"]), M_KEYS)
        course = data["semesters"][1]["courses"][0]
        self.assertEqual(set(course["mastery"]), M_KEYS | {"by_part"})
        self.assertEqual(set(course["themes"][0]), {"id", "label", "keywords", "mastery", "quizzes", "concepts",
                                                    "questions"})
        self.assertEqual(set(course["themes"][0]["questions"][0]), QT_KEYS)
        self.assertEqual(set(course["themes"][0]["concepts"][0]), {"id", "label", "mastery", "questions"})
        self.assertEqual(set(course["quizzes"][0]), {"id", "title", "label", "created_at", "keywords", "themes",
                                                     "questions", "max_points", "attempts", "parts", "mastery", "time_s"})
        self.assertEqual(set(course["weakest"][0]), {"concept_id", "label", "theme_id", "mastery", "reread"})
        self.assertEqual(set(course["keywords"][0]), {"word", "quizzes", "themes", "mastery"})
        expected = json.loads(json.dumps(self.data))
        for d in (data, expected):
            d.pop("generated_at")
        self.assertEqual(data, expected)


class TestStatsRobustness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_empty_root_and_no_attempts(self):
        data = stats.build(self.tmp / "absent")
        self.assertEqual((data["semesters"], data["errors"]), ([], []))
        self.assertEqual(data["kpis"]["mastery"], NONE)
        self.assertEqual((data["kpis"]["avg_percent"], data["kpis"]["last_activity"]), (None, None))
        self.assertEqual(stats.student_profile(self.tmp), "")
        ql.write_json_atomic(self.tmp / "Ma1" / "Test" / "quizzes" / "W01" / "quiz.json", base.fixture())
        course = stats.build(self.tmp)["semesters"][0]["courses"][0]
        self.assertEqual((course["trend"], course["weakest"]), ([], []))
        self.assertTrue(all(k["mastery"] is None for k in course["keywords"]))
        self.assertEqual({p: s["status"] for p, s in course["quizzes"][0]["parts"].items()},
                         {"core": "non_commence", "deep": "non_commence"})
        self.assertEqual(course["kpis"]["parts_done"], 0)
        self.assertEqual(stats.student_profile(self.tmp), "")  # pas de tentative : rien à dire
        self.assertEqual(stats.student_profile(self.tmp, "Ma1/Test"), "")

    def test_same_second_attempts_follow_creation_order(self):
        quiz, qdir = base.fixture(), self.tmp / "Ma1" / "Test" / "quizzes" / "W01"
        ql.write_json_atomic(qdir / "quiz.json", quiz)
        at = "2026-09-15T00:21:39+02:00"
        write_attempt(qdir, quiz, "20260915-002139", {"A1": {"choice": "b"}}, at, parts=["core"])  # 1/6
        write_attempt(qdir, quiz, "20260915-002139-2", {"A1": {"choice": "a"}}, at)  # créée après : 0/6
        write_attempt(qdir, quiz, "20260915-002139-10", {"A1": {"choice": "b"}, "A3": {"value": True}}, at,
                      parts=["core"])  # la dernière : 2/6
        course = stats.build(self.tmp)["semesters"][0]["courses"][0]
        self.assertEqual([p["attempt_id"].split("@")[1] for p in course["trend"]],
                         ["20260915-002139", "20260915-002139-2", "20260915-002139-10"])
        core = course["quizzes"][0]["parts"]["core"]
        self.assertEqual((core["last_attempt_id"], core["last_percent"], core["best_percent"]),
                         ("ma1-test-w01@20260915-002139-10", 33.3, 33.3))

    def test_corrupt_files_are_reported(self):
        good = base.fixture()
        gdir = self.tmp / "Ma1" / "Test" / "quizzes" / "W01"
        ql.write_json_atomic(gdir / "quiz.json", good)
        write_attempt(gdir, good, "20260910-100000", {"A1": {"choice": "b"}}, "2026-09-10T10:00:00+02:00", parts=["core"])
        (gdir / "attempts" / "20260101-000000.json").write_text("{ pas du json", encoding="utf-8")
        (gdir / "attempts" / "20260102-000000.json").write_text("[]", encoding="utf-8")
        ql.write_json_atomic(gdir / "attempts" / "20260103-000000.json", {"answers": ["A1"]})
        broken = self.tmp / "Ma1" / "Broken" / "quizzes" / "W01"
        broken.mkdir(parents=True)
        (broken / "quiz.json").write_text("{ pas du json", encoding="utf-8")
        ql.write_json_atomic(self.tmp / "Ma1" / "List" / "quizzes" / "W01" / "quiz.json", [])
        ql.write_json_atomic(self.tmp / "Ma1" / "NoQs" / "quizzes" / "W01" / "quiz.json", {"id": "ma1-noqs-w01", "questions": 3})
        odd = base.fixture()
        odd.update(id="ma1-odd-w01", course={**odd["course"], "id": "odd", "dir": "Ma1/Odd"})
        base.q_by_id(odd, "B3")["theme"] = ["loss-functions", "gradient-descent"]  # thème malformé → _autres
        ql.write_json_atomic(self.tmp / "Ma1" / "Odd" / "quizzes" / "W01" / "quiz.json", odd)

        data = stats.build(self.tmp)
        json.dumps(data)
        errors = {e["path"]: e["error"] for e in data["errors"]}
        self.assertEqual(set(errors), {"Ma1/Broken/quizzes/W01/quiz.json", "Ma1/List/quizzes/W01/quiz.json",
                                       "Ma1/NoQs/quizzes/W01/quiz.json",
                                       "Ma1/Test/quizzes/W01/attempts/20260101-000000.json",
                                       "Ma1/Test/quizzes/W01/attempts/20260102-000000.json",
                                       "Ma1/Test/quizzes/W01/attempts/20260103-000000.json"})
        self.assertIn("JSON invalide", errors["Ma1/Broken/quizzes/W01/quiz.json"])
        self.assertIn("questions doit être une liste", errors["Ma1/NoQs/quizzes/W01/quiz.json"])
        courses = {c["key"]: c for s in data["semesters"] for c in s["courses"]}
        self.assertEqual(set(courses), {"Ma1/Test", "Ma1/Odd"})
        self.assertEqual((courses["Ma1/Test"]["kpis"]["attempts"], courses["Ma1/Test"]["kpis"]["parts_done"]), (1, 1))
        self.assertEqual([t["id"] for t in courses["Ma1/Odd"]["themes"]], ["gradient-descent", "loss-functions", "_autres"])
        self.assertEqual(data["kpis"]["quizzes"], 2)
        self.assertIsInstance(stats.student_profile(self.tmp), str)
        with mock.patch.object(ql, "compute", side_effect=TypeError("boom")):
            data = stats.build(self.tmp)
        self.assertEqual(data["kpis"]["attempts"], 0)
        self.assertTrue(any("tentative illisible (TypeError: boom)" in e["error"] for e in data["errors"]))


class TestRealRoot(unittest.TestCase):
    @unittest.skipUnless(sandbox.real_root().is_dir(), "racine réelle absente (QUIZ_TEST_REAL_ROOT ou ~/Documents/EPFL)")
    def test_build_real_root_read_only(self):
        root = sandbox.real_root()                                      # lecture seule, comme les autres tests de racine réelle
        data = stats.build(root)
        json.dumps(data)
        self.assertEqual(set(data["kpis"]), KPI_KEYS)
        profile = stats.student_profile(root)
        self.assertIsInstance(profile, str)
        self.assertLessEqual(len(profile), 900)


if __name__ == "__main__":
    unittest.main()
