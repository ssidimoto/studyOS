"""Suppression d'un quiz (corbeille) : trash_quiz / trash_ls / trash_restore, CLI quiz.py trash-ls / trash-restore,
DELETE /api/quizzes/<id> (200, 404, 409, Origin étrangère 403) (le menu contextuel est contrôlé dans test_timer_ui.py) :
python3 -m unittest discover <skill>/tests -p 'test_trash.py'
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import autograde as ag  # noqa: E402
import serve  # noqa: E402
import stats  # noqa: E402
import test_autograde as tag  # noqa: E402  (module importé, pas ses classes : pas de double exécution)
from test_active_time import ANSWERS, TmpCase, add_attempt, make_root  # noqa: E402

QUIZ_PY = HERE.parent / "scripts" / "quiz.py"


# --------------------------------------------------------------------------- corbeille (bibliothèque)

class TestTrashQuiz(TmpCase):
    STAMP = "20261221-101500"

    def setUp(self):
        super().setUp()
        self.root, dirs = make_root(self.tmp, ("W01", "W02"))
        self.w1, self.w2 = dirs["W01"], dirs["W02"]
        add_attempt(self.w1)
        add_attempt(self.w1, answers={})
        self.before = {p.relative_to(self.w1).as_posix(): p.read_bytes() for p in self.w1.rglob("*") if p.is_file()}

    def test_moves_the_folder_untouched(self):
        res = ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)
        self.assertEqual(res, {"quiz_id": "ma1-test-w01", "trashed_to": f"Ma1/Test/quizzes/.trash/W01-{self.STAMP}",
                               "attempts": 2})
        self.assertFalse(self.w1.exists())
        dest = self.root / res["trashed_to"]
        after = {p.relative_to(dest).as_posix(): p.read_bytes() for p in dest.rglob("*") if p.is_file()}
        self.assertEqual(after, self.before)                       # rien perdu, rien modifié
        self.assertTrue(self.w2.is_dir())                          # les autres quiz ne bougent pas

    def test_default_stamp_format(self):
        res = ql.trash_quiz(self.root, "ma1-test-w01")
        self.assertRegex(res["trashed_to"], r"^Ma1/Test/quizzes/\.trash/W01-\d{8}-\d{6}$")

    def test_name_collision_gets_a_suffix(self):
        first = ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)["trashed_to"]
        make_root(self.tmp, ("W01",))                              # le quiz revient (même label), même seconde
        second = ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)["trashed_to"]
        third_dir = make_root(self.tmp, ("W01",))[1]["W01"]
        add_attempt(third_dir)
        third = ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)
        self.assertEqual([first, second, third["trashed_to"]],
                         [f"Ma1/Test/quizzes/.trash/W01-{self.STAMP}{s}" for s in ("", "-2", "-3")])
        self.assertEqual(third["attempts"], 1)
        self.assertTrue(all((self.root / p).is_dir() for p in (first, second, third["trashed_to"])))

    def test_unknown_quiz(self):
        for bad in ("nope", "", None, 3, "../W01", "ma1-test-w01/../w02", "W01"):
            with self.assertRaises(ql.QuizNotFound, msg=repr(bad)):
                ql.trash_quiz(self.root, bad)
        self.assertTrue(self.w1.is_dir() and self.w2.is_dir())
        self.assertFalse((self.root / "Ma1" / "Test" / "quizzes" / ".trash").exists())

    def test_busy_attempt_refuses_and_changes_nothing(self):
        busy_ids = []

        def busy(attempt_id):
            busy_ids.append(attempt_id)
            return attempt_id.endswith(ql.attempt_paths(self.w1)[1].stem)

        with self.assertRaises(ql.QuizBusy):
            ql.trash_quiz(self.root, "ma1-test-w01", busy=busy)
        self.assertEqual(busy_ids[0], f"ma1-test-w01@{ql.attempt_paths(self.w1)[0].stem}")
        self.assertTrue(self.w1.is_dir())
        self.assertFalse((self.root / "Ma1" / "Test" / "quizzes" / ".trash").exists())
        self.assertEqual(ql.trash_quiz(self.root, "ma1-test-w01", busy=lambda a: False, stamp=self.STAMP)["attempts"], 2)

    def test_trashed_quiz_vanishes_everywhere(self):
        ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)
        trashed = self.root / "Ma1" / "Test" / "quizzes" / ".trash" / f"W01-{self.STAMP}"
        self.assertTrue((trashed / "quiz.json").is_file())
        self.assertEqual([e["dir"].name for e in ql.scan(self.root)], ["W02"])
        self.assertIsNone(ql.find_quiz(self.root, "ma1-test-w01"))
        self.assertIsNone(ql.find_attempt(self.root, f"ma1-test-w01@{ql.attempt_paths(trashed)[0].stem}"))
        ids = [q["id"] for c in ql.index(self.root)["courses"] for q in c["quizzes"]]
        self.assertEqual(ids, ["ma1-test-w02"])
        course = stats.build(self.root)["semesters"][0]["courses"][0]
        self.assertEqual([q["id"] for q in course["quizzes"]], ["ma1-test-w02"])
        self.assertEqual(course["kpis"]["attempts"], 0)
        self.assertEqual(ql.quiz_json_paths(self.root / "Ma1" / "Test"), [self.w2 / "quiz.json"])
        # le label libéré peut resservir : slot() ne tient pas compte de la corbeille
        self.assertEqual(ql.slot(self.root / "Ma1" / "Test", [1], root=self.root)["label"], "W01")

    def test_reserved_trash_folder_never_scanned_even_with_a_stray_quiz_json(self):
        stray = self.root / "Ma1" / "Test" / "quizzes" / ".trash"
        stray.mkdir()
        shutil.copy(self.w2 / "quiz.json", stray / "quiz.json")
        self.assertEqual(sorted(e["dir"].name for e in ql.scan(self.root)), ["W01", "W02"])

    def test_refuses_a_non_directory_trash(self):
        (self.root / "Ma1" / "Test" / "quizzes" / ".trash").write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            ql.trash_quiz(self.root, "ma1-test-w01")
        self.assertTrue(self.w1.is_dir())

    def test_refuses_a_trash_that_leaves_the_root(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        try:
            (self.root / "Ma1" / "Test" / "quizzes" / ".trash").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        with self.assertRaises(ValueError):
            ql.trash_quiz(self.root, "ma1-test-w01")
        self.assertTrue(self.w1.is_dir())
        self.assertEqual(list(outside.iterdir()), [])

    def test_quiz_dir_symlink_leaving_the_root_is_refused(self):
        outside = self.tmp / "outside-quiz"
        shutil.copytree(self.w2, outside)
        link = self.root / "Ma1" / "Test" / "quizzes" / "W03"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        quiz = ql.load_json(outside / "quiz.json")
        quiz["id"] = "ma1-test-w03"
        ql.write_json_atomic(outside / "quiz.json", quiz)
        with self.assertRaises(ValueError):
            ql.trash_quiz(self.root, "ma1-test-w03")
        self.assertTrue((outside / "quiz.json").is_file())


    def test_quiz_dir_symlink_inside_the_root_is_refused_cleanly(self):
        """Un dossier de quiz qui est un lien (cible DANS la racine) : os.replace levait IsADirectoryError (500) et un
        .trash vide restait derrière. Refus net (QuizRefused) avant toute création, la cible n'est pas touchée."""
        elsewhere = self.root / "Ma1" / "Test" / "elsewhere"
        shutil.copytree(self.w2, elsewhere)
        quiz = ql.load_json(elsewhere / "quiz.json")
        quiz["id"] = "ma1-test-wsym"
        ql.write_json_atomic(elsewhere / "quiz.json", quiz)
        link = self.root / "Ma1" / "Test" / "quizzes" / "Wsym"
        try:
            link.symlink_to(Path("..") / "elsewhere", target_is_directory=True)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        trash = self.root / "Ma1" / "Test" / "quizzes" / ".trash"
        self.assertFalse(trash.exists())
        with self.assertRaisesRegex(ql.QuizRefused, "lien symbolique"):
            ql.trash_quiz(self.root, "ma1-test-wsym")
        self.assertFalse(trash.exists())                           # pas de .trash vide laissé derrière
        self.assertTrue(link.is_symlink())
        self.assertTrue((elsewhere / "quiz.json").is_file())

    def test_duplicate_id_is_refused_and_nothing_moves(self):
        """Deux dossiers déclarent le même id (copie à la main) : avant, le PREMIER dans l'ordre alphabétique partait, pas
        forcément celui que l'utilisateur avait cliqué. Désormais refus net, rien n'est déplacé ni créé."""
        twin = self.w1.parent / "W01-copie"
        shutil.copytree(self.w1, twin)                            # même quiz.json, même id
        with self.assertRaises(ql.QuizAmbiguous) as ctx:
            ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)
        self.assertIsInstance(ctx.exception, ql.QuizRefused)
        self.assertIn("W01-copie", str(ctx.exception))
        self.assertTrue(self.w1.is_dir() and twin.is_dir())
        self.assertFalse((self.w1.parent / ".trash").exists())
        self.assertEqual(len(ql.find_quizzes(self.root, "ma1-test-w01")), 2)
        shutil.rmtree(twin)                                       # l'ambiguïté levée, la suppression passe
        self.assertEqual(ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)["attempts"], 2)

    def test_scan_skips_a_quiz_moved_away_during_the_sweep(self):
        """scan() liste avec glob puis lit chaque quiz.json : un DELETE entre les deux donnait une entrée fantôme
        {quiz: None, error: « [Errno 2] … chemin absolu »}, vue dans /api/index comme un quiz cassé."""
        real = ql.load_json
        calls = []

        def vanishing(path):
            if not calls and Path(path).parent.name == "W01":
                calls.append(path)
                ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)     # déplacé après le glob, avant la lecture
            return real(path)
        with mock.patch.object(ql, "load_json", vanishing):
            entries = ql.scan(self.root)
        self.assertEqual(calls and 1, 1)
        self.assertEqual([e["quiz"]["id"] for e in entries], ["ma1-test-w02"])
        self.assertTrue(all(e["error"] is None for e in entries))

    def test_index_and_stats_survive_a_quiz_trashed_while_they_run(self):
        real = ql.load_json
        done = []

        def vanishing(path):
            # l'une des tentatives de W01 disparaît (dossier déplacé) entre attempt_paths() et sa lecture
            if not done and Path(path).parent.name == "attempts" and Path(path).parent.parent.name == "W01":
                done.append(path)
                ql.trash_quiz(self.root, "ma1-test-w01", stamp=self.STAMP)
            return real(path)
        with mock.patch.object(ql, "load_json", vanishing):
            out = ql.index(self.root)
            self.assertTrue(done)
        quizzes = [q for c in out["courses"] for q in c["quizzes"]]
        self.assertTrue(all(q.get("error") is None or "Errno" not in str(q["error"]) for q in quizzes), quizzes)
        self.assertFalse(any(a.get("error") for q in quizzes for a in q["attempts"]))

    def test_failed_move_leaves_no_empty_trash(self):
        self.assertFalse((self.root / "Ma1" / "Test" / "quizzes" / ".trash").exists())
        with mock.patch.object(ql.os, "replace", side_effect=PermissionError("boom")):
            with self.assertRaises(PermissionError):
                ql.trash_quiz(self.root, "ma1-test-w01")
        self.assertTrue(self.w1.is_dir())
        self.assertFalse((self.root / "Ma1" / "Test" / "quizzes" / ".trash").exists())


class TestTrashRestore(TmpCase):
    def setUp(self):
        super().setUp()
        self.root, dirs = make_root(self.tmp, ("W01", "W02"))
        self.w1 = dirs["W01"]
        add_attempt(self.w1)
        self.name = f"W01-20261221-101500"
        ql.trash_quiz(self.root, "ma1-test-w01", stamp="20261221-101500")

    def test_ls(self):
        (item,) = ql.trash_ls(self.root)
        self.assertEqual((item["name"], item["label"], item["quiz_id"], item["attempts"], item["trashed_at"]),
                         (self.name, "W01", "ma1-test-w01", 1, "2026-12-21 10:15:00"))
        self.assertEqual(item["dir"], self.root / "Ma1" / "Test" / "quizzes" / ".trash" / self.name)

    def test_label_of(self):
        self.assertEqual(ql.trash_label("W01-20261221-101500"), "W01")
        self.assertEqual(ql.trash_label("W01-v2-20261221-101500-3"), "W01-v2")
        self.assertEqual(ql.trash_label("odd"), "odd")

    def test_restore_round_trip(self):
        res = ql.trash_restore(self.root, self.name)
        self.assertEqual(res, {"quiz_id": "ma1-test-w01", "restored_to": "Ma1/Test/quizzes/W01"})
        self.assertEqual([e["dir"].name for e in ql.scan(self.root)], ["W01", "W02"])
        self.assertEqual(len(ql.attempt_paths(self.w1)), 1)
        self.assertEqual(ql.trash_ls(self.root), [])

    def test_restore_never_overwrites(self):
        make_root(self.tmp, ("W01",))                                  # un nouveau W01 a pris la place
        with self.assertRaisesRegex(ValueError, "existe déjà"):
            ql.trash_restore(self.root, self.name)
        self.assertEqual(len(ql.trash_ls(self.root)), 1)

    def test_restore_refuses_a_duplicate_id(self):
        shutil.rmtree(self.root / "Ma1" / "Test" / "quizzes" / "W02")
        _, dirs = make_root(self.tmp, ("W09",))                        # autre dossier, même id que le quiz en corbeille
        quiz = ql.load_json(dirs["W09"] / "quiz.json")
        quiz["id"] = "ma1-test-w01"
        ql.write_json_atomic(dirs["W09"] / "quiz.json", quiz)
        with self.assertRaisesRegex(ValueError, "déjà l'id"):
            ql.trash_restore(self.root, self.name)

    def test_restore_unknown_or_suspicious_name(self):
        for bad in ("nope", "", "../W01", "W01", f"Ma1/Test/quizzes/.trash/{self.name}"):
            with self.assertRaises(ql.QuizNotFound, msg=repr(bad)):
                ql.trash_restore(self.root, bad)


class TestTrashCli(TmpCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(QUIZ_PY), *args, "--root", str(self.root)], capture_output=True,
                              text=True, timeout=60)

    def test_ls_and_restore(self):
        self.root, dirs = make_root(self.tmp, ("W01",))
        add_attempt(dirs["W01"])
        res = self.run_cli("trash-ls")
        self.assertEqual((res.returncode, res.stdout.strip()), (0, "Corbeille vide."))
        ql.trash_quiz(self.root, "ma1-test-w01", stamp="20261221-101500")
        res = self.run_cli("trash-ls")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("W01-20261221-101500  [ma1-test-w01]", res.stdout)
        self.assertIn("1 tentative(s)", res.stdout)
        listed = json.loads(self.run_cli("trash-ls", "--json").stdout)
        self.assertEqual([e["name"] for e in listed], ["W01-20261221-101500"])
        res = self.run_cli("trash-restore", "W01-20261221-101500")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ma1-test-w01 restauré : Ma1/Test/quizzes/W01", res.stdout)
        self.assertTrue((dirs["W01"] / "quiz.json").is_file())
        res = self.run_cli("trash-restore", "W01-20261221-101500")
        self.assertEqual(res.returncode, 1)
        self.assertIn("n'est pas dans la corbeille", res.stdout)

    def test_restore_conflict_is_an_error_not_a_crash(self):
        self.root, dirs = make_root(self.tmp, ("W01",))
        ql.trash_quiz(self.root, "ma1-test-w01", stamp="20261221-101500")
        make_root(self.tmp, ("W01",))
        res = self.run_cli("trash-restore", "W01-20261221-101500")
        self.assertEqual(res.returncode, 1)
        self.assertIn("ERREUR", res.stdout)


# --------------------------------------------------------------------------- HTTP

class TestDeleteHttp(tag.Base):
    """Serveur réel sur une racine temporaire ; le faux claude sert au scénario « correction en cours »."""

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

    def test_delete_moves_the_quiz(self):
        os.environ["QUIZ_AUTOGRADE"] = "0"
        for _ in range(2):
            st, res = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": ANSWERS, "active_s": 60})
            self.assertEqual(st, 201, res)
        st, res = self.req("DELETE", "/api/quizzes/ma1-test-w01")
        self.assertEqual(st, 200, res)
        self.assertEqual(set(res), {"quiz_id", "trashed_to", "attempts"})
        self.assertEqual((res["quiz_id"], res["attempts"]), ("ma1-test-w01", 2))
        self.assertRegex(res["trashed_to"], r"^Ma1/Test/quizzes/\.trash/W01-\d{8}-\d{6}$")
        self.assertFalse(self.qdir.exists())
        self.assertEqual(len(list((self.root / res["trashed_to"] / "attempts").glob("*.json"))), 2)
        self.assertEqual(self.req("GET", "/api/quizzes/ma1-test-w01")[0], 404)
        self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01")[0], 404)       # déjà parti
        st, idx = self.req("GET", "/api/index")
        self.assertEqual(idx["courses"], [])
        st, data = self.req("GET", "/api/stats")
        self.assertEqual(data["semesters"], [])

    def trash_right_after(self, name):
        """Remplace ql.<name> (find_quiz / find_attempt) : le quiz est retrouvé, PUIS déplacé à la corbeille avant que la requête
        n'écrive, ce qui reproduit sans thread la fenêtre entre la recherche (hors verrou) et l'écriture (sous verrou)."""
        real = getattr(ql, name)
        done = []

        def wrapper(root, ident):
            found = real(root, ident)
            if found and not done:
                done.append(True)
                ql.trash_quiz(root, "ma1-test-w01")
            return found
        patch = mock.patch.object(ql, name, wrapper)
        patch.start()
        self.addCleanup(patch.stop)
        return patch

    def test_attempt_posted_while_the_quiz_is_trashed_is_404_and_leaves_no_orphan(self):
        """Avant : create_attempt_file recréait quizzes/W01/attempts/ SANS quiz.json et la réponse était 201 (tentative invisible,
        restauration de la corbeille ensuite impossible : « W01 existe déjà »)."""
        os.environ["QUIZ_AUTOGRADE"] = "0"
        self.trash_right_after("find_quiz")
        st, err = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": ANSWERS, "active_s": 60})
        self.assertEqual((st, err), (404, {"error": "quiz not found"}))
        self.assertFalse(self.qdir.exists())                       # aucun dossier fantôme à la place du quiz
        trashed = list((self.root / "Ma1" / "Test" / "quizzes" / ".trash").iterdir())
        self.assertEqual(len(trashed), 1)
        self.assertTrue((trashed[0] / "quiz.json").is_file())
        self.assertEqual(ql.trash_restore(self.root, trashed[0].name)["restored_to"], "Ma1/Test/quizzes/W01")   # la restauration marche

    def test_self_grading_and_review_of_a_trashed_attempt_are_404(self):
        os.environ["QUIZ_AUTOGRADE"] = "0"
        attempt_id, _ = add_attempt(self.qdir)
        patch = self.trash_right_after("find_attempt")
        st, err = self.req("PATCH", f"/api/attempts/{attempt_id}/self", {"grades": {}})
        self.assertEqual((st, err), (404, {"error": "attempt not found"}))
        self.assertFalse(self.qdir.exists())
        ql.trash_restore(self.root, ql.trash_ls(self.root)[0]["name"])                 # le quiz revient, tentative comprise
        patch.stop()
        self.trash_right_after("find_attempt")
        st, err = self.req("POST", f"/api/attempts/{attempt_id}/review", {})
        self.assertEqual((st, err), (404, {"error": "attempt not found"}))

    def test_delete_symlinked_quiz_dir_is_409_not_500(self):
        os.environ["QUIZ_AUTOGRADE"] = "0"
        elsewhere = self.root / "Ma1" / "Test" / "elsewhere"
        shutil.copytree(self.qdir, elsewhere)
        quiz = ql.load_json(elsewhere / "quiz.json")
        quiz["id"] = "ma1-test-wsym"
        ql.write_json_atomic(elsewhere / "quiz.json", quiz)
        try:
            (self.root / "Ma1" / "Test" / "quizzes" / "Wsym").symlink_to(Path("..") / "elsewhere", target_is_directory=True)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        st, err = self.req("DELETE", "/api/quizzes/ma1-test-wsym")
        self.assertEqual(st, 409, err)
        self.assertIn("symbolic link", err["error"])
        self.assertFalse((self.root / "Ma1" / "Test" / "quizzes" / ".trash").exists())
        self.assertTrue((elsewhere / "quiz.json").is_file())

    def test_delete_with_a_duplicate_id_is_409_and_moves_nothing(self):
        twin = self.qdir.parent / "W01-copie"
        shutil.copytree(self.qdir, twin)
        st, err = self.req("DELETE", "/api/quizzes/ma1-test-w01")
        self.assertEqual(st, 409, err)
        self.assertIn("same quiz id", err["error"])
        self.assertNotIn(str(self.root), err["error"])                         # pas de chemin absolu
        self.assertTrue(self.qdir.is_dir() and twin.is_dir())
        self.assertFalse((self.qdir.parent / ".trash").exists())

    def test_delete_error_messages_do_not_leak_errno_or_paths_nor_repeat_the_ui_prefix(self):
        """L'interface écrit déjà « Couldn't move the quiz to the trash: » avant le message du serveur."""
        boom = PermissionError(13, "Permission denied", str(self.qdir / "attempts"))
        with mock.patch.object(ql, "trash_quiz", side_effect=boom):
            st, err = self.req("DELETE", "/api/quizzes/ma1-test-w01")
        self.assertEqual(st, 500)
        self.assertNotIn("Errno", err["error"])
        self.assertNotIn(str(self.root), err["error"])
        self.assertNotIn("Permission denied", err["error"])
        self.assertIn("nothing was changed", err["error"])
        self.assertTrue(self.qdir.is_dir())
        for message in (err["error"], self.req("DELETE", "/api/quizzes/nope")[1]["error"]):
            self.assertNotRegex(message.lower(), r"not moved to trash|move the quiz to the trash")

    def test_delete_unknown_and_wrong_shapes(self):
        for path in ("/api/quizzes/nope", "/api/quizzes/..%2F..%2Fx", "/api/quizzes/W01", "/api/quizzes/.trash"):
            self.assertEqual(self.req("DELETE", path)[0], 404, path)
        for path in ("/api/quizzes", "/api/quizzes/a/b", "/api/attempts/ma1-test-w01@20260101-000000"):
            self.assertEqual(self.req("DELETE", path)[0], 404, path)
        self.assertTrue(self.qdir.is_dir())

    def test_delete_guards(self):
        evil = {"Origin": "http://evil.example"}
        self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01", headers=evil)[0], 403)
        self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01", headers={"Origin": f"http://evil.example:{self.port}"})[0], 403)
        self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01", headers={"Host": "evil.example"})[0], 403)
        self.assertTrue((self.qdir / "quiz.json").is_file())                  # rien n'a bougé
        self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01", headers={"Origin": f"http://127.0.0.1:{self.port}"})[0], 200)

    def test_delete_while_grading_is_409_then_200(self):
        os.environ.update({"FAKE_CLAUDE_GRADE": "slow", "FAKE_CLAUDE_SLEEP": "1", "QUIZ_AUTOGRADE": "1"})
        st, res = self.req("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": ANSWERS})
        self.assertEqual(st, 201, res)
        self.assertIn(res["autograde"]["state"], ag.ACTIVE)
        st, err = self.req("DELETE", "/api/quizzes/ma1-test-w01")
        self.assertEqual(st, 409, err)
        self.assertIn("grading", err["error"])
        self.assertTrue(self.qdir.is_dir())                                    # rien n'a bougé
        self.assertEqual(len(ql.attempt_paths(self.qdir)), 1)
        self.assertEqual(self.grader.wait(res["attempt_id"], 20)["state"], "done")
        self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01")[0], 200)
        self.assertFalse(self.qdir.exists())

    def test_other_quizzes_are_not_blocked_by_a_grading(self):
        os.environ["QUIZ_AUTOGRADE"] = "0"
        other = self.root / "Ma1" / "Test" / "quizzes" / "W02"
        quiz = dict(self.quiz, id="ma1-test-w02", scope={"label": "W02", "weeks": [2]})
        ql.write_json_atomic(other / "quiz.json", quiz)
        mine = mock.patch.object(self.grader, "active", lambda attempt_id: attempt_id.startswith("ma1-test-w01@"))
        add_attempt(self.qdir)
        with mine:
            self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w01")[0], 409)
            self.assertEqual(self.req("DELETE", "/api/quizzes/ma1-test-w02")[0], 200)


if __name__ == "__main__":
    unittest.main()
