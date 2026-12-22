"""Temps actif par quiz : active_s / duration_kind, attempt_time (règle des 3 h), time_s de l'index et de stats
(l'accumulateur de temps actif d'app.js est testé sous node dans test_timer_ui.py) :
python3 -m unittest discover <skill>/tests -p 'test_active_time.py'
"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import serve  # noqa: E402
import stats  # noqa: E402
import test_autograde as tag  # noqa: E402  (module importé, pas ses classes : pas de double exécution)
import test_quiz as base  # noqa: E402

ANSWERS = {"A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": True},
           "A4": {"text": "squares"}, "B1": {"value": False, "text": "step size too big"}, "B2": {"raw": "0,25"},
           "B3": {"text": "MAE"}}
# Durées (duration_s) des 22 tentatives réelles de la racine EPFL au moment de la fonctionnalité : 4 d'entre elles
# (937007 s ≈ 11 j, 7039598 s ≈ 81 j, 80104 s ≈ 22 h, 70643 s ≈ 20 h) sont des durées mur-à-mur absurdes.
REAL_DURATIONS = [4199, 4083, 937007, 1446, 7039598, 713, 10083, 1521, 2890, 80104, 2638, 602, 1609, 1122, 1763, 2473,
                  4627, 1984, 3456, 70643, 2647, 16]


def make_root(tmp, labels=("W01",), course="Test", semester="Ma1"):
    """Racine <tmp>/root avec un cours et un quiz (fixture) par label ; renvoie (root, {label: dossier})."""
    root = Path(tmp) / "root"
    dirs = {}
    for label in labels:
        quiz = base.fixture()
        quiz["id"] = f"{semester}-{course}-{label}".lower()
        quiz["course"] = {"id": course.lower(), "name": course, "semester": semester, "dir": f"{semester}/{course}"}
        quiz["scope"] = {"label": label, "weeks": [1]}
        qdir = root / semester / course / "quizzes" / label
        ql.write_json_atomic(qdir / "quiz.json", quiz)
        dirs[label] = qdir
    return root, dirs


def add_attempt(qdir, answers=ANSWERS, **kw):
    quiz = ql.load_json(qdir / "quiz.json")
    att = ql.new_attempt(quiz, qdir / "quiz.json", answers, **kw)
    path, attempt_id = ql.create_attempt_file(qdir, quiz["id"], att)
    return attempt_id, path


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)


# --------------------------------------------------------------------------- durée d'une tentative

class TestActiveSeconds(unittest.TestCase):
    def new(self, **kw):
        quiz = base.fixture()
        return ql.new_attempt(quiz, HERE / "fixture-quiz.json", ANSWERS,
                              started_at="2026-09-14T10:00:00+02:00", submitted_at="2026-09-14T10:10:00+02:00", **kw)

    def test_valid_active_replaces_wall_clock(self):
        att = self.new(active_s=95)
        self.assertEqual((att["duration_s"], att["duration_kind"]), (95, "active"))
        self.assertEqual(att["started_at"], "2026-09-14T10:00:00+02:00")      # started_at reste écrit
        self.assertEqual(self.new(active_s=0)["duration_s"], 0)               # 0 s est un temps actif valide
        self.assertEqual(self.new(active_s=0)["duration_kind"], "active")

    def test_cap_at_a_day(self):
        att = self.new(active_s=10 ** 9)
        self.assertEqual((att["duration_s"], att["duration_kind"]), (ql.ACTIVE_MAX_S, "active"))
        self.assertEqual(self.new(active_s=86400)["duration_s"], 86400)

    def test_invalid_active_falls_back_to_wall_clock(self):
        for bad in (True, False, "95", "", -1, -86400, 12.5, 95.0, None, [], {}, float("nan")):
            att = self.new(active_s=bad)
            self.assertEqual(att["duration_s"], 600, repr(bad))                # mur-à-mur : 10 min
            self.assertNotIn("duration_kind", att, repr(bad))

    def test_absent_is_legacy_behaviour(self):
        att = self.new()
        self.assertEqual(att["duration_s"], 600)
        self.assertNotIn("duration_kind", att)

    def test_active_without_started_at(self):
        quiz = base.fixture()
        att = ql.new_attempt(quiz, HERE / "fixture-quiz.json", ANSWERS, active_s=42)
        self.assertEqual((att["duration_s"], att["duration_kind"], att["started_at"]), (42, "active", None))
        att = ql.new_attempt(quiz, HERE / "fixture-quiz.json", ANSWERS)
        self.assertIsNone(att["duration_s"])

    def test_totals_unchanged(self):
        self.assertEqual(self.new(active_s=5)["totals"], self.new()["totals"])


class TestAttemptTime(unittest.TestCase):
    def test_active(self):
        at = ql.attempt_time
        self.assertEqual(at({"duration_s": 54 * 60, "duration_kind": "active"}), 3240)
        self.assertEqual(at({"duration_s": 0, "duration_kind": "active"}), 0)
        self.assertEqual(at({"duration_s": 5 * 3600, "duration_kind": "active"}), 18000)   # > 3 h mais actif : conservé
        self.assertEqual(at({"duration_s": 10 ** 7, "duration_kind": "active"}), ql.ACTIVE_MAX_S)

    def test_legacy_three_hour_rule(self):
        at = ql.attempt_time
        self.assertEqual(at({"duration_s": 10800}), 10800)
        self.assertIsNone(at({"duration_s": 10801}))
        self.assertIsNone(at({"duration_s": 937007}))
        self.assertEqual(at({"duration_s": 1446, "duration_kind": "wall"}), 1446)          # genre inconnu = ancien
        self.assertIsNone(at({"duration_s": 20000, "duration_kind": "wall"}))

    def test_unknown_or_malformed(self):
        at = ql.attempt_time
        for att in (None, [], "x", {}, {"duration_s": None}, {"duration_s": "12"}, {"duration_s": True}, {"duration_s": -5},
                    {"duration_s": float("nan")}, {"duration_s": float("inf"), "duration_kind": "active"},
                    {"duration_s": -1, "duration_kind": "active"}):
            self.assertIsNone(at(att), repr(att))

    def test_huge_integer_does_not_raise(self):
        """Un entier gigantesque (fichier édité à la main) faisait lever OverflowError (math.isfinite) et tombait
        index() / stats pour toute la racine : durée inconnue (ancienne) ou plafonnée (active), jamais d'exception."""
        at = ql.attempt_time
        for d in (10 ** 400, 2 ** 1100, -(10 ** 400)):
            for kind in ({}, {"duration_kind": "active"}, {"duration_kind": "wall"}):
                got = at({"duration_s": d, **kind})
                if d > 0 and kind.get("duration_kind") == "active":
                    self.assertEqual(got, ql.ACTIVE_MAX_S, (d, kind))
                else:
                    self.assertIsNone(got, (d, kind))
        self.assertIsNone(at({"duration_s": 1e309}))                                       # JSON « 1e309 » → inf

    def test_huge_integer_does_not_break_index_and_stats(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        root, dirs = make_root(tmp, ("W01",))
        attempt_id, path = add_attempt(dirs["W01"], active_s=60)
        att = ql.load_json(path)
        att["duration_s"] = 10 ** 400                                                     # JSON valide, édité à la main
        att["duration_kind"] = "active"
        ql.write_json_atomic(path, att)
        (course,) = ql.index(root)["courses"]                                            # ne doit pas lever
        self.assertEqual(course["quizzes"][0]["time_s"], ql.ACTIVE_MAX_S)
        self.assertIsNotNone(stats.build(root))

    def test_real_attempts_of_the_root(self):
        """Sur les 22 durées réelles : les 4 durées absurdes (11 j, 81 j, 22 h, 20 h) sortent, les 18 autres restent."""
        self.assertEqual(len(REAL_DURATIONS), 22)
        times = [ql.attempt_time({"duration_s": d}) for d in REAL_DURATIONS]
        self.assertEqual([d for d, t in zip(REAL_DURATIONS, times) if t is None], [937007, 7039598, 80104, 70643])
        self.assertEqual([t for t in times if t is not None], [d for d in REAL_DURATIONS if d <= 10800])
        self.assertEqual(len([t for t in times if t is not None]), 18)
        self.assertLessEqual(max(t for t in times if t is not None), 10800)


class TestIndexAndStatsTime(TmpCase):
    def setUp(self):
        super().setUp()
        self.root, dirs = make_root(self.tmp, ("W01", "W02"))
        self.w1, self.w2 = dirs["W01"], dirs["W02"]
        stamp = {"started_at": "2026-09-14T10:00:00+02:00"}
        add_attempt(self.w1, active_s=600, **stamp)                                                     # actif : 600
        add_attempt(self.w1, submitted_at="2026-09-14T10:20:00+02:00", **stamp)                         # ancien : 1200
        legacy = ql.new_attempt(base.fixture(), self.w1 / "quiz.json", ANSWERS, **stamp,
                                submitted_at="2026-12-08T21:44:11+01:00")                               # ancien : 85 j
        ql.create_attempt_file(self.w1, "ma1-test-w01", legacy)
        add_attempt(self.w2, answers={})                                                                 # durée inconnue

    def test_index_time_s(self):
        idx = ql.index(self.root)
        quizzes = {q["id"]: q for c in idx["courses"] for q in c["quizzes"]}
        w1, w2 = quizzes["ma1-test-w01"], quizzes["ma1-test-w02"]
        self.assertEqual([a["time_s"] for a in w1["attempts"]], [600, 1200, None])
        self.assertEqual(w1["time_s"], 1800)                                                            # None ignoré
        self.assertEqual([a["time_s"] for a in w2["attempts"]], [None])
        self.assertEqual(w2["time_s"], 0)
        self.assertGreater(w1["attempts"][2]["duration_s"], 10 ** 6)                                    # brut conservé

    def test_stats_time_s_and_study(self):
        data = stats.build(self.root)
        course = data["semesters"][0]["courses"][0]
        by_id = {q["id"]: q for q in course["quizzes"]}
        self.assertEqual(by_id["ma1-test-w01"]["time_s"], 1800)
        self.assertEqual(by_id["ma1-test-w02"]["time_s"], 0)
        self.assertEqual(course["kpis"]["study_time_s"], 1800)       # jamais la durée brute (85 jours)
        self.assertEqual(data["kpis"]["study_time_s"], 1800)

    def test_legacy_attempt_without_new_fields_still_counts(self):
        _, path = add_attempt(self.w2, started_at="2026-09-14T10:00:00+02:00", submitted_at="2026-09-14T10:05:00+02:00")
        att = ql.load_json(path)
        self.assertNotIn("duration_kind", att)
        self.assertEqual(ql.index(self.root)["courses"][0]["quizzes"][1]["time_s"], 300)


# --------------------------------------------------------------------------- HTTP

class TestActiveSecondsHttp(tag.Base):
    """POST /api/quizzes/<id>/attempts avec active_s, sur un serveur réel (racine temporaire, pas de correction automatique)."""

    def setUp(self):
        super().setUp()
        self.server = serve.make_server(self.root, 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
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
        try:
            return r.status, json.loads(content)
        except ValueError:
            return r.status, content

    def test_active_s_over_http(self):
        os.environ["QUIZ_AUTOGRADE"] = "0"
        url = "/api/quizzes/ma1-test-w01/attempts"
        started = "2020-01-01T10:00:00+01:00"                                  # mur-à-mur : des années
        cases = [({"active_s": 125}, 125, "active"), ({"active_s": 0}, 0, "active"),
                 ({"active_s": 10 ** 9}, ql.ACTIVE_MAX_S, "active"),
                 ({"active_s": -5}, "wall", None), ({"active_s": "90"}, "wall", None), ({"active_s": True}, "wall", None),
                 ({"active_s": 1.5}, "wall", None), ({}, "wall", None)]
        for extra, duration, kind in cases:
            st, res = self.req("POST", url, {"answers": ANSWERS, "started_at": started, **extra})
            self.assertEqual(st, 201, (extra, res))
            att = ql.load_json(self.qdir / "attempts" / f"{res['attempt_id'].split('@')[1]}.json")
            if duration == "wall":
                self.assertGreater(att["duration_s"], 10 ** 8, extra)
                self.assertNotIn("duration_kind", att, extra)
            else:
                self.assertEqual((att["duration_s"], att["duration_kind"]), (duration, kind), extra)
        # l'index n'additionne que les durées fiables : 125 + 0 + 86400 ; les mur-à-mur de 6 ans sont ignorées
        st, idx = self.req("GET", "/api/index")
        self.assertEqual(idx["courses"][0]["quizzes"][0]["time_s"], 125 + ql.ACTIVE_MAX_S)
        st, data = self.req("GET", "/api/stats")
        self.assertEqual(data["semesters"][0]["courses"][0]["quizzes"][0]["time_s"], 125 + ql.ACTIVE_MAX_S)


class TestAttemptFileWrites(TmpCase):
    """create_attempt_file : écriture complète ou rien, jamais sans le dossier du quiz ; surrogates isolées retirées des réponses."""

    def setUp(self):
        super().setUp()
        self.root, dirs = make_root(self.tmp, ("W01",))
        self.qdir = dirs["W01"]
        self.quiz = ql.load_json(self.qdir / "quiz.json")

    def attempt(self, answers):
        return ql.new_attempt(self.quiz, self.qdir / "quiz.json", answers)

    def test_lone_surrogate_is_stripped_and_the_file_is_valid_json(self):
        """JSON.stringify écrit « \\ud800 » pour une surrogate isolée : json.dump échouait APRÈS la création du fichier
        (tentative tronquée de 432 octets, signalée en erreur par /api/index et la connexion coupée)."""
        att = self.attempt({"A4": {"text": "a\ud800b"}, "B2": {"raw": "1\udfff2"}, "B1": {"value": True, "text": "\ud83d"}})
        self.assertEqual(att["answers"]["A4"]["text"], "ab")
        self.assertEqual(att["answers"]["B2"]["raw"], "12")
        self.assertNotIn("text", att["answers"]["B1"])                  # il ne restait que la surrogate : pas de texte vide
        path, attempt_id = ql.create_attempt_file(self.qdir, self.quiz["id"], att)
        self.assertEqual(ql.load_json(path)["answers"]["A4"]["text"], "ab")
        self.assertEqual(ql.load_json(path)["attempt_id"], attempt_id)

    def test_astral_characters_survive(self):
        att = self.attempt({"A4": {"text": "emoji \U0001F600 and é"}})
        self.assertEqual(att["answers"]["A4"]["text"], "emoji \U0001F600 and é")

    def test_an_encoding_error_leaves_no_file(self):
        """Même si une valeur impossible à encoder passait malgré tout : rien n'est créé (pas de fichier tronqué, pas de temporaire)."""
        att = self.attempt({"A4": {"text": "ok"}})
        att["note"] = "bad \ud800"
        with self.assertRaises(UnicodeEncodeError):
            ql.create_attempt_file(self.qdir, self.quiz["id"], att)
        self.assertEqual(sorted(p.name for p in (self.qdir / "attempts").iterdir()), [])

    def test_missing_quiz_folder_is_not_recreated(self):
        """Quiz déplacé à la corbeille entre la recherche et l'écriture : attempts/ ne revient pas, sans quiz.json."""
        att = self.attempt({"A4": {"text": "ok"}})
        shutil.rmtree(self.qdir)
        with self.assertRaises(FileNotFoundError):
            ql.create_attempt_file(self.qdir, self.quiz["id"], att)
        self.assertFalse(self.qdir.exists())

    def test_names_never_collide_and_no_temporary_is_left(self):
        paths = [ql.create_attempt_file(self.qdir, self.quiz["id"], self.attempt({"A4": {"text": str(i)}}))[0] for i in range(5)]
        self.assertEqual(len(set(paths)), 5)
        self.assertEqual(sorted(p.name for p in (self.qdir / "attempts").iterdir()), sorted(p.name for p in paths))
        for p in paths:
            self.assertEqual(ql.load_json(p)["attempt_id"], f"{self.quiz['id']}@{p.stem}")


class TestSurrogateOverHttp(tag.Base):
    def test_attempt_with_a_lone_surrogate_is_201_and_readable(self):
        os.environ["QUIZ_AUTOGRADE"] = "0"
        server = serve.make_server(self.root, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        c.request("POST", "/api/quizzes/ma1-test-w01/attempts", body=b'{"answers":{"B3":{"text":"a\\ud800b"}}}',
                  headers={"Host": f"127.0.0.1:{server.server_address[1]}", "Content-Type": "application/json"})
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
        self.assertEqual(r.status, 201, body)
        saved = ql.load_json(self.qdir / "attempts" / (body["attempt_id"].split("@")[1] + ".json"))
        self.assertEqual(saved["answers"]["B3"]["text"], "ab")
        self.assertEqual(len(ql.attempt_paths(self.qdir)), 1)


if __name__ == "__main__":
    unittest.main()
