"""Fondation de quizlib : noms de label réservés, dossiers réservés ignorés par scan / index / stats / quiz.py,
course_slug / find_course / course_dir_of.

    python3 -m unittest discover -s tests -p 'test_foundation_quizlib.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import quizlib as ql  # noqa: E402
import stats  # noqa: E402
import test_quiz as base  # noqa: E402

QUIZ_PY = HERE.parent / "scripts" / "quiz.py"
NOTE = base.NOTE


def make_quiz(label, course, created="2026-01-01T10:00:00+00:00", rel=""):
    """Quiz de la fixture, rattaché au cours `course` (bloc `course` de quiz.json)."""
    quiz = base.fixture()
    quiz["id"] = "-".join(filter(None, [(course.get("semester") or ""), course.get("id") or Path(rel).name, label])).lower()
    quiz["course"] = course
    quiz["scope"] = {"label": label, "weeks": [1]}
    quiz["created_at"] = created
    return quiz


def put_quiz(root, rel, label, course, created="2026-01-01T10:00:00+00:00"):
    """Écrit <root>/<rel>/quizzes/<label>/quiz.json ; renvoie le dossier du quiz."""
    qdir = Path(root) / rel / "quizzes" / label
    qdir.mkdir(parents=True)
    ql.write_json_atomic(qdir / "quiz.json", make_quiz(label, course, created, rel))
    return qdir


def run_cli(*args):
    return subprocess.run([sys.executable, str(QUIZ_PY), *args], capture_output=True, text=True, timeout=60)


class TestReservedLabels(unittest.TestCase):
    def test_is_reserved_label(self):
        for label in ("slides", "Slides", "SLIDES", "notes", "Notes", "NOTES", ".trash", ".cheatsheet-history", ".anything", ".",
                      "cheatsheet", "Cheatsheet", "cheatsheet-old", "cheatsheet.md", "cheatsheet2"):
            self.assertTrue(ql.is_reserved_label(label), label)
        for label in ("W01", "W01-v2", "W01-W07-terms", "slides2", "my-slides", "my-cheatsheet", "trash", "notes2", "my-notes", "", None, 3):
            self.assertFalse(ql.is_reserved_label(label), repr(label))
        self.assertEqual(ql.RESERVED_LABELS, {"slides", "notes", ".trash", "cheatsheet", ".cheatsheet-history"})

    def test_slot_refuses_reserved_label(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            for label in ("slides", ".trash", "cheatsheet", ".cheatsheet-history", ".hidden", "Cheatsheet-W01"):
                with self.assertRaises(ValueError, msg=label) as cm:
                    ql.slot(tmp / "Ma1" / "X", [1], label, tmp)
                self.assertIn("réservé", str(cm.exception))
                self.assertIn(label, str(cm.exception))
            res = ql.slot(tmp / "Ma1" / "X", [1], "mon-quiz", tmp)           # un label ordinaire passe
            self.assertEqual(res["label"], "mon-quiz")
        finally:
            shutil.rmtree(tmp)

    def test_skeleton_refuses_reserved_label(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            with self.assertRaises(ValueError) as cm:
                ql.skeleton(tmp / "Ma1" / "X", NOTE, [1], label="slides", root=tmp, vault=HERE)
            self.assertIn("réservé", str(cm.exception))
            quiz, s = ql.skeleton(tmp / "Ma1" / "X", NOTE, [1], root=tmp, vault=HERE)
            self.assertEqual(s["label"], "W01")
        finally:
            shutil.rmtree(tmp)

    def test_cli_label_refused(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            course = tmp / "Ma1" / "X"
            for cmd in (("slot", str(course), "--week", "1", "--label", "slides"),
                        ("skeleton", str(course), str(NOTE), "--week", "1", "--label", ".trash", "--vault", str(HERE))):
                res = run_cli(*cmd, "--root", str(tmp))
                self.assertNotEqual(res.returncode, 0, cmd)
                self.assertIn("ERREUR", res.stderr + res.stdout)
                self.assertIn("réservé", res.stderr + res.stdout)
            self.assertFalse((course / "quizzes").exists())
            res = run_cli("slot", str(course), "--week", "1", "--root", str(tmp))
            self.assertEqual(res.returncode, 0, res.stderr)
        finally:
            shutil.rmtree(tmp)


class TestReservedDirsIgnored(unittest.TestCase):
    """scan / index / stats / quiz.py ls, concepts, themes ne prennent jamais un dossier réservé pour un quiz."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        course = {"id": "CorpStrat", "name": "Corporate Strategy", "semester": "Ma1", "dir": "Ma1/CorpStrat"}
        cls.qdir = put_quiz(cls.tmp, "Ma1/CorpStrat", "W01", course)
        quizzes = cls.qdir.parent
        # dossiers réservés, avec les pièges : un quiz.json valide planté au mauvais niveau
        (quizzes / "slides").mkdir()
        (quizzes / "slides" / "manifest.json").write_text('{"version": 1, "decks": []}', encoding="utf-8")
        (quizzes / "slides" / "W01.pdf").write_bytes(b"%PDF-1.4 fake")
        shutil.copy(cls.qdir / "quiz.json", quizzes / "slides" / "quiz.json")
        (quizzes / ".trash" / "W09-20260101-000000").mkdir(parents=True)
        shutil.copy(cls.qdir / "quiz.json", quizzes / ".trash" / "quiz.json")
        shutil.copy(cls.qdir / "quiz.json", quizzes / ".trash" / "W09-20260101-000000" / "quiz.json")
        (quizzes / ".cheatsheet-history").mkdir()
        (quizzes / ".cheatsheet-history" / "20260101-000000.md").write_text("# old", encoding="utf-8")
        shutil.copy(cls.qdir / "quiz.json", quizzes / ".cheatsheet-history" / "quiz.json")
        (quizzes / "notes").mkdir()
        (quizzes / "notes" / "index.json").write_text('{"version": 1, "notes": {}}', encoding="utf-8")
        shutil.copy(cls.qdir / "quiz.json", quizzes / "notes" / "quiz.json")
        (quizzes / "cheatsheet.md").write_text("# Cheat sheet", encoding="utf-8")
        (quizzes / "cheatsheet").mkdir()
        shutil.copy(cls.qdir / "quiz.json", quizzes / "cheatsheet" / "quiz.json")
        (quizzes / ".hidden").mkdir()
        shutil.copy(cls.qdir / "quiz.json", quizzes / ".hidden" / "quiz.json")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_scan(self):
        entries = ql.scan(self.tmp)
        self.assertEqual([e["dir"].name for e in entries], ["W01"])

    def test_quiz_json_paths(self):
        self.assertEqual([p.parent.name for p in ql.quiz_json_paths(self.tmp / "Ma1" / "CorpStrat")], ["W01"])

    def test_index_and_find(self):
        idx = ql.index(self.tmp)
        self.assertEqual([(c["key"], [q["dir"] for q in c["quizzes"]]) for c in idx["courses"]],
                         [("Ma1/CorpStrat", ["Ma1/CorpStrat/quizzes/W01"])])
        self.assertEqual(ql.find_quiz(self.tmp, ql.load_json(self.qdir / "quiz.json")["id"])["dir"], self.qdir)

    def test_stats(self):
        data = stats.build(self.tmp)
        self.assertEqual(data["errors"] if "errors" in data else [], [])
        courses = [c for s in data["semesters"] for c in s["courses"]]
        self.assertEqual([[q["label"] for q in c["quizzes"]] for c in courses], [["W01"]])

    def test_cli_ls_concepts_themes(self):
        res = run_cli("ls", "--json", "--root", str(self.tmp))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([q["dir"].split("/")[-1] for q in json.loads(res.stdout)], ["W01"])
        res = run_cli("concepts", str(self.tmp / "Ma1" / "CorpStrat"), "--json", "--root", str(self.tmp))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual({q for c in json.loads(res.stdout) for q in c["quizzes"]}, {"ma1-corpstrat-w01"})
        res = run_cli("themes", str(self.tmp / "Ma1" / "CorpStrat"), "--json", "--root", str(self.tmp))
        self.assertEqual({q for t in json.loads(res.stdout) for q in t["quizzes"]}, {"ma1-corpstrat-w01"})

    def test_slot_not_confused_by_reserved_dirs(self):
        """Le prochain quiz W01 devient W01-v2 (il a des tentatives ou non) sans jamais s'appuyer sur un dossier réservé."""
        res = ql.slot(self.tmp / "Ma1" / "CorpStrat", [1], None, self.tmp)
        self.assertEqual(res["label"], "W01")
        self.assertTrue(res["has_quiz"])


class TestCourseSlugAndFind(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.outside = Path(tempfile.mkdtemp())
        t = cls.tmp
        put_quiz(t, "Ma1/Alpha", "W01", {"id": "alpha", "name": "Alpha", "semester": "Ma1", "dir": "Ma1/Alpha"},
                 created="2026-01-01T10:00:00+00:00")
        put_quiz(t, "Ma1/Alpha", "W02", {"id": "Alpha", "name": "Alpha course", "semester": "Ma1", "dir": "Ma1/Alpha"},
                 created="2026-02-01T10:00:00+00:00")
        put_quiz(t, "Ba3/Beta", "W01", {"id": "Beta-X", "name": "Beta", "semester": "Ba3", "dir": "Ba3/Beta"})
        put_quiz(t, "Gamma", "W01", {"name": "Gamma"})                                   # ni id, ni semestre, ni dir
        put_quiz(t, "Ma2/Delta", "W01", {"id": "delta", "semester": "Ma2"})              # pas de dir ni de nom
        (t / "Ma1" / "Alpha" / "quizzes" / "slides").mkdir()
        # cours dont le dossier quizzes/ est un lien symbolique vers l'extérieur de la racine
        (cls.outside / "W01").mkdir()
        ql.write_json_atomic(cls.outside / "W01" / "quiz.json",
                             make_quiz("W01", {"id": "evil", "semester": "Ma1", "dir": "Ma1/Evil"}))
        try:
            (t / "Ma1" / "Evil").mkdir()
            (t / "Ma1" / "Evil" / "quizzes").symlink_to(cls.outside, target_is_directory=True)
            cls.symlinks = True
        except OSError:
            cls.symlinks = False

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)
        shutil.rmtree(cls.outside, ignore_errors=True)

    def test_course_slug_rule(self):
        self.assertEqual(ql.course_slug({"semester": "Ma1", "id": "CorpStrat"}), "ma1-corpstrat")
        self.assertEqual(ql.course_slug({"id": "Gamma"}), "gamma")
        self.assertEqual(ql.course_slug({"semester": "Ba3"}), "ba3")
        self.assertEqual(ql.course_slug(None), "")
        self.assertEqual(ql.course_slug({}), "")
        self.assertEqual(stats.course_slug({"semester": "Ma1", "id": "CorpStrat"}), "ma1-corpstrat")

    def test_every_stats_slug_resolves_to_the_same_course(self):
        """/c/<slug> (stats.py, barre latérale) et find_course (modules serveur) désignent le même cours."""
        data = stats.build(self.tmp)
        courses = [c for s in data["semesters"] for c in s["courses"]]
        self.assertGreaterEqual(len(courses), 4)
        for c in courses:
            found = ql.find_course(self.tmp, c["slug"])
            if c["key"] == "Ma1/Evil":
                continue                                                                # voir test_symlink_escape
            self.assertIsNotNone(found, c["slug"])
            self.assertEqual((found["key"], found["id"], found["semester"], found["name"]),
                             (c["key"], c["id"], c["semester"], c["name"]), c["slug"])

    def test_find_course_paths(self):
        found = ql.find_course(self.tmp, "ma1-alpha")
        self.assertEqual(found["dir"], (self.tmp / "Ma1" / "Alpha").resolve())
        self.assertEqual(found["quizzes_dir"], (self.tmp / "Ma1" / "Alpha" / "quizzes").resolve())
        self.assertTrue(found["dir"].is_absolute())
        self.assertEqual(found["name"], "Alpha course")                                  # quiz le plus récent d'abord
        gamma = ql.find_course(self.tmp, "gamma")                                        # repli : nom du dossier
        self.assertEqual((gamma["key"], gamma["id"], gamma["semester"], gamma["name"]), ("Gamma", "gamma", None, "Gamma"))
        delta = ql.find_course(self.tmp, "ma2-delta")
        self.assertEqual((delta["key"], delta["name"]), ("Ma2/Delta", "Ma2/Delta"))

    def test_unknown_or_hostile_slugs(self):
        for slug in ("nope", "", "..", "../x", "ma1-alpha/../..", "MA1-ALPHA", "ma1-alpha\n", None, 3, ["ma1-alpha"],
                     "ma1", "alpha", "ma1-"):
            self.assertIsNone(ql.find_course(self.tmp, slug), repr(slug))

    def test_symlink_escape(self):
        if not self.symlinks:
            self.skipTest("liens symboliques indisponibles")
        self.assertIsNone(ql.find_course(self.tmp, "ma1-evil"))
        entry = next(e for e in ql.scan(self.tmp) if e["quiz"] and e["quiz"]["id"] == "ma1-evil-w01")
        self.assertIsNone(ql.course_dir_of(self.tmp, entry))

    def test_course_dir_of(self):
        entry = next(e for e in ql.scan(self.tmp) if e["quiz"]["id"] == "ma1-alpha-w01")
        want = (self.tmp / "Ma1" / "Alpha").resolve()
        self.assertEqual(ql.course_dir_of(self.tmp, entry), want)
        self.assertEqual(ql.course_dir_of(self.tmp, entry["quiz"]), want)               # quiz (dict avec id)
        self.assertEqual(ql.course_dir_of(self.tmp, {"id": "gamma-w01"}), (self.tmp / "Gamma").resolve())
        for bad in ({"id": "inconnu"}, {}, None, "ma1-alpha-w01", {"id": 3}):
            self.assertIsNone(ql.course_dir_of(self.tmp, bad), repr(bad))


if __name__ == "__main__":
    unittest.main()
