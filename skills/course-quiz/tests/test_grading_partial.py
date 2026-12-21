"""Tests des demi-points de la correction par Claude (couche claude.partial) :
python3 -m unittest discover <skill>/tests -p 'test_grading_partial.py'

Couvre quizlib (rubric_score, question_result, apply_claude_question, apply_review, compute, calibration), stats avec
des scores décimaux (x.5) et la non-régression : sans `partial`, les scores sont strictement ceux d'avant — comparés
à un instantané du calcul d'origine (fonctions `old_*`), sur les fixtures et, si elles existent, sur les vraies
tentatives de ~/Documents/EPFL (lecture seule). Le correcteur lui-même est testé dans test_autograde.py.

Valeurs attendues calculées à la main à partir de tests/fixture-quiz.json
(A1 single 1 pt, A2 multi 2, A3 tf 1, A4 open 2 [r1 1, r2 1], B1 tf 1+2 [r1 1, r2 1], B2 numeric 2, B3 open 4
[r1 1, r2 2, r3 1])."""
import copy
import itertools
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import sandbox  # noqa: E402
import stats  # noqa: E402
import test_quiz as base  # noqa: E402  (module importé, pas ses classes : pas de double exécution)

ANSWERS = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True},
           "A4": {"text": "squares"}, "B1": {"value": False, "text": "step size too big"}, "B2": {"raw": "0,25"},
           "B3": {"text": "MAE"}}
SEED = sandbox.real_root()           # QUIZ_TEST_REAL_ROOT (ou son alias QUIZ_TEST_SEED), sinon ~/Documents/EPFL


def attempt_of(quiz, answers=ANSWERS, parts=None):
    att = ql.new_attempt(quiz, HERE / "fixture-quiz.json", answers, parts=parts)
    att["attempt_id"] = f"{quiz['id']}@20260101-000000"
    return att


def review(questions, summary="ok"):
    return {"questions": questions, "summary": summary}


# --------------------------------------------------------------------------- rubric_score, partial_credits

class TestRubricScore(unittest.TestCase):
    def setUp(self):
        self.quiz = base.fixture()
        self.b3 = base.q_by_id(self.quiz, "B3")      # r1 1 pt, r2 2 pt, r3 1 pt
        self.a4 = base.q_by_id(self.quiz, "A4")      # r1 1 pt, r2 1 pt

    def test_without_partial_is_unchanged(self):
        self.assertEqual(ql.rubric_score(self.b3, ["r1", "r3"]), 2.0)
        self.assertEqual(ql.rubric_score(self.b3, ["r2", "r2", "r1"]), 3.0)         # doublons comptés une fois
        self.assertEqual(ql.rubric_score(self.b3, ["r9", "r1"]), 1.0)               # id inconnu ignoré, comme avant
        self.assertEqual(ql.rubric_score(self.b3, []), 0.0)
        self.assertEqual(ql.rubric_score(self.b3, None), 0.0)
        self.assertEqual(ql.rubric_score(self.b3, ["r1"], None), 1.0)
        self.assertEqual(ql.rubric_score(self.b3, ["r1"], {}), 1.0)

    def test_points_times_credit(self):
        self.assertEqual(ql.rubric_score(self.b3, ["r3"], {"r1": 0.5, "r2": 0.5}), 1 + 0.5 + 1)   # 2.5
        self.assertEqual(ql.rubric_score(self.b3, [], {"r1": 0.5, "r2": 0.5, "r3": 0.5}), 2.0)
        self.assertEqual(ql.rubric_score(self.b3, ["r1", "r2", "r3"]), 4.0)
        self.assertEqual(ql.rubric_score(self.a4, ["r2"], {"r1": 0.5}), 1.5)
        self.assertEqual(ql.rubric_score(self.b3, [], {"r2": 0.25}), 0.5)            # tout crédit de ]0,1[ est accepté
        self.assertEqual(ql.rubric_score(self.b3, [], {"r1": 1 / 3}), 0.33)           # arrondi à 0,01
        self.assertEqual(ql.rubric_score(self.b3, [], {"r2": 2 / 3}), 1.33)
        self.assertIsInstance(ql.rubric_score(self.b3, [], {"r1": 0.5}), float)

    def test_invalid_partial_is_an_error(self):
        for partial, needle in (({"r1": 0.5}, "à la fois"),                          # r1 dans criteria ET partial
                                ({"r9": 0.5}, "inconnu"), ({"r2": 0}, "invalide"), ({"r2": 1}, "invalide"),
                                ({"r2": -0.1}, "invalide"), ({"r2": 1.5}, "invalide"), ({"r2": True}, "invalide"),
                                ({"r2": "0.5"}, "invalide"), ({"r2": None}, "invalide"),
                                ({"r2": float("nan")}, "invalide"), ({"r2": math.inf}, "invalide"),
                                (["r2"], "objet"), ("r2=0.5", "objet"), (0.5, "objet")):
            with self.assertRaisesRegex(ValueError, needle, msg=partial):
                ql.rubric_score(self.b3, ["r1"], partial)
        self.assertEqual(ql.rubric_score(self.b3, ["r1"], {"r2": 0.5}), 2.0)

    def test_partial_credits_helper(self):
        self.assertEqual(ql.partial_credits(self.b3, ["r1"], {"r3": 0.5, "r2": 0.5}), {"r2": 0.5, "r3": 0.5})  # ordre du barème
        self.assertEqual(ql.partial_credits(self.b3, [], None), {})
        self.assertEqual(ql.partial_credits(self.b3, [], {}), {})
        self.assertEqual(ql.partial_credits(self.b3, [], {"r1": 1}, strict=False), {})   # lecture : jamais d'exception
        self.assertEqual(ql.partial_credits(self.b3, ["r1"], {"r1": 0.5, "r2": 0.5, "r9": 0.5, "r3": "x"}, strict=False),
                         {"r2": 0.5})                                                    # criteria l'emporte
        self.assertEqual(ql.partial_credits(self.b3, [], "n'importe quoi", strict=False), {})
        with self.assertRaisesRegex(ValueError, "^B3: "):
            ql.partial_credits(self.b3, [], {"r9": 0.5}, qid="B3")


# --------------------------------------------------------------------------- question_result

class TestQuestionResult(unittest.TestCase):
    def setUp(self):
        self.quiz = base.fixture()
        self.b3 = base.q_by_id(self.quiz, "B3")
        self.b1 = base.q_by_id(self.quiz, "B1")

    def result(self, q, answer, **layers):
        return ql.question_result(q, answer, {"self" if k == "self_" else k: v for k, v in layers.items()})

    def test_claude_partial(self):
        r = self.result(self.b3, {"text": "x"}, claude={"criteria": ["r3"], "partial": {"r1": 0.5, "r2": 0.5}})
        self.assertEqual((r["score"], r["rubric_score"], r["rubric_by"], r["pending"]), (2.5, 2.5, "claude", 0.0))
        self.assertEqual(r["rubric_credit"], {"r1": 0.5, "r2": 0.5, "r3": 1})
        r = self.result(self.b3, {"text": "x"}, claude={"criteria": [], "partial": {"r2": 0.5}})
        self.assertEqual((r["score"], r["rubric_credit"]), (1.0, {"r1": 0, "r2": 0.5, "r3": 0}))

    def test_tf_adds_verdict_and_cap_ignores_partial(self):
        answer = {"value": False, "text": "step size"}
        r = self.result(self.b1, answer, claude={"criteria": ["r2"], "partial": {"r1": 0.5}})
        self.assertEqual((r["auto_score"], r["rubric_score"], r["score"]), (1.0, 1.5, 2.5))
        capped = {"value": True, "text": "step size"}                                  # verdict faux : plafond
        r = self.result(self.b1, capped, claude={"criteria": ["r2"], "partial": {"r1": 0.5}})
        self.assertEqual((r["rubric_by"], r["rubric_score"], r["score"]), ("cap", 0.0, 0.0))
        self.assertEqual(r["rubric_credit"], {"r1": 0, "r2": 0})

    def test_absent_partial_is_old_behavior(self):
        for claude in ({"criteria": ["r1", "r3"]}, {"criteria": ["r1", "r3"], "partial": None},
                       {"criteria": ["r1", "r3"], "partial": {}}):
            r = self.result(self.b3, {"text": "x"}, claude=claude)
            self.assertEqual((r["score"], r["rubric_by"]), (2.0, "claude"), claude)
            self.assertEqual(r["rubric_credit"], {"r1": 1, "r2": 0, "r3": 1})

    def test_partial_ignored_without_criteria_list(self):
        r = self.result(self.b3, {"text": "x"}, claude={"partial": {"r1": 0.5}})
        self.assertEqual((r["score"], r["pending"], r["rubric_by"], r["rubric_credit"]), (0.0, 4.0, None, None))
        r = self.result(self.b3, {"text": "x"}, claude={"partial": {"r1": 0.5}}, self_={"criteria": ["r2"]})
        self.assertEqual((r["score"], r["rubric_by"]), (2.0, "self"))

    def test_self_layer_stays_binary(self):
        r = self.result(self.b3, {"text": "x"}, self_={"criteria": ["r2"], "partial": {"r1": 0.5}})
        self.assertEqual((r["score"], r["rubric_by"], r["rubric_credit"]), (2.0, "self", {"r1": 0, "r2": 1, "r3": 0}))

    def test_claude_wins_over_self(self):
        r = self.result(self.b3, {"text": "x"}, claude={"criteria": [], "partial": {"r1": 0.5}},
                        self_={"criteria": ["r1", "r2", "r3"]})
        self.assertEqual((r["score"], r["rubric_by"]), (0.5, "claude"))

    def test_credit_shapes(self):
        pending = self.result(self.b3, {"text": "x"})
        self.assertEqual((pending["pending"], pending["rubric_by"], pending["rubric_credit"]), (4.0, None, None))
        empty = self.result(self.b3, {"text": "  "})
        self.assertEqual((empty["rubric_by"], empty["rubric_credit"]), ("empty", {"r1": 0, "r2": 0, "r3": 0}))
        auto_only = self.result(base.q_by_id(self.quiz, "A1"), {"choice": "b"})
        self.assertNotIn("rubric_credit", auto_only)                                    # pas de barème → pas de clé

    def test_unreadable_partial_on_disk_never_raises(self):
        for partial in ({"r1": 2}, {"r9": 0.5}, {"r1": "x"}, ["r1"], "r1", 3, {"r1": 0.5}):
            claude = {"criteria": ["r1"], "partial": partial}                             # dernier cas : r1 aussi dans criteria
            r = self.result(self.b3, {"text": "x"}, claude=claude)
            self.assertEqual((r["score"], r["rubric_by"]), (1.0, "claude"), partial)
            self.assertEqual(r["rubric_credit"]["r1"], 1)
        r = self.result(self.b3, {"text": "x"}, claude={"criteria": [], "partial": {"r1": 0.5, "r2": 7}})
        self.assertEqual(r["score"], 0.5)                                                # l'entrée valide reste comptée


# --------------------------------------------------------------------------- apply_claude_question

class TestApplyClaudeQuestion(unittest.TestCase):
    def setUp(self):
        self.quiz = base.fixture()

    def layer(self, att, qid):
        return att["grading"][qid]["claude"]

    def test_writes_partial_and_score(self):
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "B3", ["r2"], " ok ", {"r1": 0.5})
        claude = self.layer(att, "B3")
        self.assertEqual((claude["criteria"], claude["partial"], claude["score"], claude["feedback"]),
                         (["r2"], {"r1": 0.5}, 2.5, "ok"))
        self.assertEqual(list(claude), ["criteria", "partial", "score", "feedback", "at"])
        self.assertEqual(att["grading"]["B3"]["result"]["score"], 2.5)
        self.assertEqual(att["grading"]["B3"]["result"]["rubric_credit"], {"r1": 0.5, "r2": 1, "r3": 0})
        self.assertEqual(att["status"], "reviewed")
        json.dumps(att)                                                                  # sérialisable

    def test_partial_only_criteria_empty(self):
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "A4", [], "à moitié", {"r1": 0.5, "r2": 0.5})
        self.assertEqual((self.layer(att, "A4")["criteria"], self.layer(att, "A4")["score"]), ([], 1.0))
        self.assertIsInstance(self.layer(att, "A4")["criteria"], list)                   # already_graded en dépend

    def test_no_partial_keeps_old_layer_shape(self):
        for partial in (None, {}):
            att = attempt_of(self.quiz)
            ql.apply_claude_question(self.quiz, att, "A4", ["r1"], "ok", partial)
            self.assertEqual(list(self.layer(att, "A4")), ["criteria", "score", "feedback", "at"])
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "A4", ["r1"], "ok")                      # ancienne signature
        self.assertEqual(self.layer(att, "A4")["score"], 1.0)

    def test_rubric_order_and_replacement(self):
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "B3", ["r3"], "ok", {"r2": 0.5, "r1": 0.5})
        self.assertEqual(list(self.layer(att, "B3")["partial"]), ["r1", "r2"])           # ordre du barème
        ql.apply_claude_question(self.quiz, att, "B3", ["r1"], "ok2")                    # remplace, sans partial résiduel
        self.assertNotIn("partial", self.layer(att, "B3"))
        self.assertEqual(self.layer(att, "B3")["score"], 1.0)

    def test_errors(self):
        for criteria, partial, needle in ((["r1"], {"r1": 0.5}, "à la fois"), ([], {"r9": 0.5}, "inconnu"),
                                          ([], {"r1": 1}, "invalide"), ([], {"r1": 0}, "invalide"),
                                          ([], {"r1": "½"}, "invalide"), ([], [0.5], "objet"),
                                          (["r9"], None, "critères invalides")):
            att = attempt_of(self.quiz)
            with self.assertRaisesRegex(ValueError, needle, msg=(criteria, partial)):
                ql.apply_claude_question(self.quiz, att, "B3", criteria, "ok", partial)
            self.assertNotIn("claude", att["grading"]["B3"])                              # rien n'est écrit
        att = attempt_of(self.quiz)
        with self.assertRaisesRegex(ValueError, "feedback vide"):
            ql.apply_claude_question(self.quiz, att, "B3", [], " ", {"r1": 0.5})
        with self.assertRaisesRegex(ValueError, "pas de barème"):
            ql.apply_claude_question(self.quiz, att, "A1", [], "ok", {"r1": 0.5})

    def test_autograde_sees_partial_only_as_graded(self):
        import autograde as ag
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "A4", [], "ok", {"r1": 0.5})
        self.assertNotIn("A4", [q["id"] for q in ag.graded_questions(self.quiz, att)])
        self.assertTrue(ag.already_graded(att["grading"]["A4"]))


# --------------------------------------------------------------------------- apply_review

class TestApplyReviewPartial(unittest.TestCase):
    def setUp(self):
        self.quiz = base.fixture()
        self.att = attempt_of(self.quiz)
        self.full = {"A4": {"criteria": ["r1"], "partial": {"r2": 0.5}, "feedback": "A4 ok"},
                     "B1": {"criteria": [], "partial": {"r1": 0.5, "r2": 0.5}},
                     "B3": {"criteria": ["r2"], "partial": {"r3": 0.5}}}

    def apply(self, questions, att=None):
        att = att or self.att
        ql.apply_review(self.quiz, att, review(questions))
        return att

    def test_valid_review(self):
        att = self.apply(self.full)
        g = att["grading"]
        self.assertEqual((g["A4"]["claude"]["criteria"], g["A4"]["claude"]["partial"], g["A4"]["claude"]["score"]),
                         (["r1"], {"r2": 0.5}, 1.5))
        self.assertEqual((g["B1"]["claude"]["score"], g["B1"]["claude"]["partial"]), (1.0, {"r1": 0.5, "r2": 0.5}))
        self.assertEqual((g["B3"]["claude"]["score"], g["B3"]["result"]["rubric_credit"]),
                         (2.5, {"r1": 0, "r2": 1, "r3": 0.5}))
        # A1 1 + A2 2 + A3 1 + A4 1.5 + B1 (verdict 1 + 1.0) + B2 2 + B3 2.5
        self.assertEqual((att["totals"]["score"], att["totals"]["max"], att["totals"]["pending_points"]), (12.0, 15.0, 0.0))
        self.assertEqual(att["status"], "reviewed")
        self.assertEqual(att["claude_review"]["summary"], "ok")
        again = copy.deepcopy(att)                                                       # idempotent
        ql.apply_review(self.quiz, again, review(self.full))
        self.assertEqual(again["totals"], att["totals"])

    def test_partial_optional_and_empty(self):
        att = self.apply({"A4": {"criteria": ["r1"]}, "B1": {"criteria": [], "partial": {}},
                          "B3": {"criteria": ["r1"], "partial": None}})
        for qid in ("A4", "B1", "B3"):
            self.assertNotIn("partial", att["grading"][qid]["claude"], qid)
        self.assertEqual(att["grading"]["B3"]["claude"]["score"], 1.0)

    def test_rejected(self):
        ok = {"A4": {"criteria": [], "partial": {"r1": 0.5}}, "B1": {"criteria": []}, "B3": {"criteria": []}}
        self.assertEqual(self.apply(copy.deepcopy(ok), attempt_of(self.quiz))["grading"]["A4"]["claude"]["score"], 0.5)
        cases = (({"r1": 0.5}, ["r1"], "à la fois"),            # id dans criteria ET partial
                 ({"r9": 0.5}, [], "inconnu"), ({"r1": 0}, [], "invalide"), ({"r1": 1}, [], "invalide"),
                 ({"r1": 1.2}, [], "invalide"), ({"r1": "0.5"}, [], "invalide"), ({"r1": True}, [], "invalide"),
                 (["r1"], [], "objet"), ("r1", [], "objet"), (0.5, [], "objet"))
        for partial, criteria, needle in cases:
            questions = copy.deepcopy(ok)
            questions["A4"] = {"criteria": criteria, "partial": partial}
            att = attempt_of(self.quiz)
            with self.assertRaisesRegex(ValueError, f"A4: .*{needle}", msg=partial):
                ql.apply_review(self.quiz, att, review(questions))
            self.assertNotIn("claude", att["grading"]["A4"])                              # review refusée en bloc
            self.assertIsNone(att["claude_review"])

    def test_rejected_structure(self):
        base_q = {"A4": {"criteria": []}, "B1": {"criteria": []}, "B3": {"criteria": []}}
        att = attempt_of(self.quiz)
        with self.assertRaisesRegex(ValueError, "A4: partial sans criteria"):
            ql.apply_review(self.quiz, att, review({**base_q, "A4": {"partial": {"r1": 0.5}}}))
        with self.assertRaisesRegex(ValueError, "A1: partial sur une question sans barème"):
            ql.apply_review(self.quiz, att, review({**base_q, "A1": {"partial": {"r1": 0.5}, "feedback": "x"}}))
        with self.assertRaisesRegex(ValueError, "A4: .*inconnu.*\n?"):
            ql.apply_review(self.quiz, att, review({**base_q, "A4": {"criteria": [], "partial": {"r7": 0.5}}}))
        with self.assertRaises(ValueError) as cm:                                         # toutes les erreurs d'un coup
            ql.apply_review(self.quiz, att, review({"A4": {"criteria": ["r1"], "partial": {"r1": 0.5}},
                                                    "B1": {"criteria": [], "partial": {"r2": 2}}, "B3": {"criteria": []}}))
        self.assertIn("A4:", str(cm.exception))
        self.assertIn("B1:", str(cm.exception))

    def test_capped_tf_accepts_partial_but_scores_zero(self):
        answers = dict(ANSWERS, B1={"value": True, "text": "step size"})                  # verdict faux → plafond
        att = attempt_of(self.quiz, answers)
        ql.apply_review(self.quiz, att, review({"A4": {"criteria": []}, "B3": {"criteria": []},
                                                "B1": {"criteria": [], "partial": {"r1": 0.5}}}))
        self.assertEqual((att["grading"]["B1"]["result"]["rubric_by"], att["grading"]["B1"]["result"]["score"]),
                         ("cap", 0.0))

    def test_review_replaces_autograde_partial(self):
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "A4", [], "auto", {"r1": 0.5})
        ql.apply_review(self.quiz, att, review({"A4": {"criteria": ["r1", "r2"]}, "B1": {"criteria": []},
                                                "B3": {"criteria": []}}))
        self.assertNotIn("partial", att["grading"]["A4"]["claude"])
        self.assertEqual(att["grading"]["A4"]["result"]["score"], 2.0)

    def test_out_of_scope_partial_refused(self):
        att = attempt_of(self.quiz, parts=["core"])
        with self.assertRaisesRegex(ValueError, "B3: question hors du périmètre"):
            ql.apply_review(self.quiz, att, review({"A4": {"criteria": []}, "B3": {"criteria": [], "partial": {"r1": 0.5}}}))


# --------------------------------------------------------------------------- compute : totaux décimaux

class TestComputeDecimals(unittest.TestCase):
    def setUp(self):
        self.quiz = base.fixture()

    def graded(self):
        att = attempt_of(self.quiz)
        ql.apply_self(self.quiz, att, {"A4": {"criteria": ["r1"]}, "B3": {"criteria": ["r1", "r2"]}})   # binaire
        ql.apply_review(self.quiz, att, review({
            "A4": {"criteria": [], "partial": {"r1": 0.5}, "feedback": "a"},
            "B1": {"criteria": [], "partial": {"r1": 0.5, "r2": 0.5}},
            "B3": {"criteria": ["r2"], "partial": {"r1": 0.5}}}))
        return att

    def test_totals(self):
        t = self.graded()["totals"]
        # A1 1 + A2 2 + A3 1 + A4 0.5 + B1 (1 + 1) + B2 2 + B3 2.5 = 11 / 15
        self.assertEqual((t["score"], t["max"], t["pending_points"], t["percent"]), (11.0, 15.0, 0.0, 73.3))
        self.assertEqual((t["by_part"]["core"]["score"], t["by_part"]["core"]["percent"]), (4.5, 75.0))
        self.assertEqual((t["by_part"]["deep"]["score"], t["by_part"]["deep"]["percent"]), (6.5, 72.2))
        self.assertEqual(t["by_theme"]["loss-functions"], {"score": 4.0, "max": 7.0, "pending": 0.0})   # A3 + A4 + B3
        self.assertEqual(t["by_theme"]["gradient-descent"], {"score": 7.0, "max": 8.0, "pending": 0.0})
        self.assertEqual(t["by_concept"]["loss-robustness"], {"score": 4.0, "max": 7.0, "pending": 0.0})  # A3 A4 B3
        self.assertEqual(t["by_concept"]["gd-update"], {"score": 3.5, "max": 5.0, "pending": 0.0})        # A1 1 + B3 2.5
        self.assertAlmostEqual(sum(v["score"] for v in t["by_theme"].values()), t["score"])
        self.assertAlmostEqual(sum(v["max"] for v in t["by_theme"].values()), t["max"])

    def test_calibration_uses_partial_for_claude_only(self):
        cal = self.graded()["totals"]["calibration"]
        # A4 : auto-correction r1 = 1 vs Claude ½ ; B3 : r1+r2 = 3 vs Claude 2.5 (r2 2 + r1 ½)
        self.assertEqual(cal, {"questions": 2, "self": 4.0, "claude": 3.0, "max": 6.0})

    def test_compute_is_idempotent_and_float_clean(self):
        att = self.graded()
        again = ql.compute(self.quiz, copy.deepcopy(att))
        self.assertEqual(again["totals"], att["totals"])
        self.assertEqual(again["grading"], att["grading"])
        for text in (json.dumps(att["totals"]), json.dumps(att["grading"])):
            self.assertNotRegex(text, r"\d\.\d{3,}")                                      # pas de 0.30000000000000004

    def test_sum_of_thirds_rounds_cleanly(self):
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "B3", [], "x", {"r1": 1 / 3, "r2": 1 / 3, "r3": 1 / 3})
        self.assertEqual(att["grading"]["B3"]["claude"]["score"], 1.33)                   # 0.33 + 0.67 + 0.33 → 1.33
        self.assertEqual(att["grading"]["B3"]["result"]["score"], 1.33)

    def test_mastery_percent_and_pending(self):
        att = attempt_of(self.quiz)
        ql.apply_claude_question(self.quiz, att, "A4", [], "x", {"r2": 0.5})
        t = att["totals"]
        self.assertEqual((t["pending_points"], t["score"]), (6.0, 7.5))                    # B1 justif 2 + B3 4 en attente
        self.assertEqual(t["max"], 15.0)


# --------------------------------------------------------------------------- stats avec scores décimaux

class TestStatsDecimals(unittest.TestCase):
    def test_stats_with_half_points(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        quiz = base.fixture()
        qdir = tmp / "Ma1" / "Test" / "quizzes" / "W01"
        ql.write_json_atomic(qdir / "quiz.json", quiz)
        att = ql.new_attempt(quiz, qdir / "quiz.json", ANSWERS, submitted_at="2026-09-10T10:00:00+02:00",
                             started_at="2026-09-10T09:30:00+02:00")
        att["attempt_id"] = f"{quiz['id']}@20260910-100000"
        ql.apply_review(quiz, att, review({"A4": {"criteria": [], "partial": {"r1": 0.5}},
                                           "B1": {"criteria": [], "partial": {"r1": 0.5, "r2": 0.5}},
                                           "B3": {"criteria": ["r2"], "partial": {"r1": 0.5}}}))
        ql.write_json_atomic(qdir / "attempts" / "20260910-100000.json", att)
        data = stats.build(tmp)
        self.assertEqual(data["errors"], [])
        (course,) = [c for s in data["semesters"] for c in s["courses"]]
        m = course["mastery"]
        self.assertEqual((m["score"], m["max"], m["pending"], m["percent"], m["level"]), (11.0, 15.0, 0.0, 73.3, "en_cours"))
        self.assertEqual((m["by_part"]["core"]["score"], m["by_part"]["deep"]["score"]), (4.5, 6.5))
        themes = {t["id"]: t for t in course["themes"]}
        self.assertEqual((themes["loss-functions"]["mastery"]["score"], themes["loss-functions"]["mastery"]["percent"]),
                         (4.0, 57.1))
        self.assertEqual((themes["gradient-descent"]["mastery"]["score"], themes["gradient-descent"]["mastery"]["level"]),
                         (7.0, "maitrise"))                                              # 87.5 %
        qts = {qt["question_id"]: qt for t in course["themes"] for qt in t["questions"]}
        self.assertEqual((qts["A4"]["score"], qts["A4"]["max_points"], qts["A4"]["correct"]), (0.5, 2.0, False))
        self.assertEqual((qts["B3"]["score"], qts["B3"]["correct"]), (2.5, False))         # pas plein → pas « correct »
        self.assertEqual((qts["A1"]["score"], qts["A1"]["correct"]), (1.0, True))
        self.assertEqual(course["kpis"]["pending_points"], 0.0)


# --------------------------------------------------------------------------- non-régression

def old_rubric_score(q, criteria):
    """Instantané de quizlib.rubric_score d'avant les demi-points (ba85227)."""
    pts = {r["id"]: float(r["points"]) for r in ql.rubric_of(q)}
    return round(sum(pts[c] for c in set(criteria or []) if c in pts), 2)


def old_question_result(q, answer, layers):
    """Instantané de quizlib.question_result d'avant les demi-points (ba85227)."""
    layers = layers or {}
    claude, self_ = layers.get("claude") or {}, layers.get("self") or {}
    amax, rmax = ql.auto_max(q), ql.rubric_max(q)
    res = {"max": amax + rmax, "auto_max": amax, "rubric_max": rmax, "pending": 0.0, "rubric_by": None}
    auto_score = 0.0
    if amax > 0:
        auto = ql.auto_grade(q, answer)
        auto_score = auto["score"]
        res["correct"] = auto["correct"]
        ov = claude.get("override_auto")
        if isinstance(ov, dict) and ql._num(ov.get("score")):
            auto_score = max(0.0, min(amax, float(ov["score"])))
            res["auto_overridden"] = True
    res["auto_score"] = auto_score
    rub = None
    if rmax > 0:
        text = (answer or {}).get("text", "")
        if q.get("type") == "tf" and auto_score <= 0:
            rub, res["rubric_by"] = 0.0, "cap"
        elif isinstance(claude.get("criteria"), list):
            rub, res["rubric_by"] = old_rubric_score(q, claude["criteria"]), "claude"
        elif isinstance(self_.get("criteria"), list):
            rub, res["rubric_by"] = old_rubric_score(q, self_["criteria"]), "self"
        elif not (isinstance(text, str) and text.strip()):
            rub, res["rubric_by"] = 0.0, "empty"
        else:
            res["pending"] = rmax
    res["rubric_score"] = rub
    res["score"] = round(auto_score + (rub or 0.0), 2)
    return res


def assert_same_as_old(test, quiz, attempt, label=""):
    """compute (nouveau) sur une copie ≡ calcul d'origine : question par question, totaux, calibration.
    Seule différence admise : la clé `rubric_credit` ajoutée au `result` de chaque question à barème."""
    computed = ql.compute(quiz, copy.deepcopy(attempt))
    scope = ql.scope_questions(quiz, ql.attempt_parts(attempt))
    total = mx = pending = 0.0
    cal = {"questions": 0, "self": 0.0, "claude": 0.0, "max": 0.0}
    for q in scope:
        layers = (attempt.get("grading") or {}).get(q["id"]) or {}
        ref = old_question_result(q, (attempt.get("answers") or {}).get(q["id"]), layers)
        got = computed["grading"][q["id"]]["result"]
        got = {k: v for k, v in got.items() if k != "rubric_credit"}
        test.assertEqual(got, {k: ref[k] for k in ("score", "max", "pending", "rubric_by")}, f"{label} {q['id']}")
        total, mx, pending = total + ref["score"], mx + ref["max"], pending + ref["pending"]
        if isinstance((layers.get("self") or {}).get("criteria"), list) \
                and isinstance((layers.get("claude") or {}).get("criteria"), list):
            cal["questions"] += 1
            cal["self"] += old_rubric_score(q, layers["self"]["criteria"])
            cal["claude"] += old_rubric_score(q, layers["claude"]["criteria"])
            cal["max"] += ref["rubric_max"]
    t = computed["totals"]
    test.assertEqual((t["score"], t["max"], t["pending_points"]), (round(total, 2), round(mx, 2), round(pending, 2)), label)
    test.assertEqual(t["calibration"], {k: round(v, 2) if isinstance(v, float) else v for k, v in cal.items()}, label)
    return computed


class TestNoRegression(unittest.TestCase):
    """Sans `partial`, les scores sont strictement ceux d'avant (fixtures puis vraies tentatives)."""

    def test_old_layers_grid_on_fixture(self):
        quiz = base.fixture()
        checked = 0
        subsets = {qid: [list(c) for n in range(len(ids) + 1) for c in itertools.combinations(ids, n)]
                   for qid, ids in (("A4", ["r1", "r2"]), ("B1", ["r1", "r2"]), ("B3", ["r1", "r2", "r3"]))}
        answers_variants = (ANSWERS, dict(ANSWERS, B1={"value": True, "text": "plafond"}),
                            dict(ANSWERS, A4={"text": ""}, B3={"text": " "}), {"A1": {"choice": "a"}})
        for answers in answers_variants:
            for a4, b1, b3 in itertools.product(subsets["A4"][:3], subsets["B1"], subsets["B3"][::2]):
                for layers in ("claude", "self", "both", "none"):
                    att = attempt_of(quiz, answers)
                    for qid, crit in (("A4", a4), ("B1", b1), ("B3", b3)):
                        g = att["grading"].setdefault(qid, {})
                        if layers in ("claude", "both"):
                            g["claude"] = {"criteria": list(crit), "feedback": "x"}
                        if layers in ("self", "both"):
                            g["self"] = {"criteria": list(reversed(crit))}
                    assert_same_as_old(self, quiz, att, f"{layers} {answers.get('B1')} {a4} {b1} {b3}")
                    checked += 1
        self.assertGreater(checked, 400)

    def test_override_auto_and_old_review_on_fixture(self):
        quiz = base.fixture()
        att = attempt_of(quiz)
        ql.apply_review(quiz, att, {"summary": "s", "questions": {
            "A4": {"criteria": ["r1"], "feedback": "f"}, "B1": {"criteria": ["r1", "r2"]}, "B3": {"criteria": []},
            "B2": {"override_auto": {"score": 1, "reason": "clé"}}}})
        computed = assert_same_as_old(self, quiz, att, "review")
        self.assertEqual(computed["totals"]["score"], att["totals"]["score"])
        self.assertNotIn("partial", json.dumps(att["grading"]))                          # aucune clé nouvelle sans partial

    def test_golden_fixture_scores(self):
        """Valeurs figées (calculées avec le code d'avant) : A4 r1 → 1, B1 r1+r2 → 1+2, B3 r1+r3 → 2."""
        quiz = base.fixture()
        att = attempt_of(quiz)
        ql.apply_claude_question(quiz, att, "A4", ["r1"], "f")
        ql.apply_claude_question(quiz, att, "B1", ["r1", "r2"], "f")
        ql.apply_claude_question(quiz, att, "B3", ["r1", "r3"], "f")
        t = att["totals"]
        self.assertEqual((t["score"], t["max"], t["percent"]), (1 + 2 + 1 + 1 + 3 + 2 + 2, 15.0, 80.0))
        self.assertEqual(t["by_part"]["core"], {"score": 5.0, "max": 6.0, "pending": 0.0, "percent": 83.3})
        self.assertEqual(t["by_part"]["deep"], {"score": 7.0, "max": 9.0, "pending": 0.0, "percent": 77.8})

    @unittest.skipUnless(SEED.is_dir() and sandbox.quiz_trees(SEED),
                         "pas de tentatives réelles à comparer (QUIZ_TEST_REAL_ROOT ou ~/Documents/EPFL)")
    def test_real_attempts_unchanged(self):
        """Tentatives réelles, copiées dans un dossier temporaire (la source reste en lecture seule) : mêmes scores
        que le calcul d'origine. Les tentatives qui portent déjà des demi-points sont écartées (le calcul d'origine
        ne les connaît pas : ce sont justement celles qui doivent différer)."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        n = 0
        for tree in sandbox.quiz_trees(SEED):
            for qdir in sorted((SEED / tree).iterdir()):
                if not (qdir / "quiz.json").is_file():
                    continue
                dest = tmp / tree / qdir.name
                (dest / "attempts").mkdir(parents=True)
                shutil.copy2(qdir / "quiz.json", dest / "quiz.json")
                for apath in sorted((qdir / "attempts").glob("*.json")):
                    shutil.copy2(apath, dest / "attempts" / apath.name)
        for qpath in sorted(tmp.glob("**/quiz.json")):
            try:
                quiz = ql.load_json(qpath)
            except (OSError, ValueError):
                continue
            for apath in sorted((qpath.parent / "attempts").glob("*.json")):
                try:
                    attempt = ql.load_json(apath)
                except (OSError, ValueError):
                    continue
                grading = attempt.get("grading") if isinstance(attempt.get("grading"), dict) else {}
                uses_partial = any(isinstance(g, dict) and isinstance(g.get("claude"), dict)
                                   and g["claude"].get("partial") for g in grading.values())
                if uses_partial or not isinstance(attempt.get("answers"), dict):
                    continue
                assert_same_as_old(self, quiz, attempt, str(apath.relative_to(tmp)))
                n += 1
        if not n:
            self.skipTest("aucune tentative sans demi-points dans la source")


if __name__ == "__main__":
    unittest.main()
