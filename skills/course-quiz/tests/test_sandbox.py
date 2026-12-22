"""tests/sandbox.py : racine temporaire + serveur isolé (démarrage, vérification du ping, arrêt, refus de ports vifs).

Racines sources temporaires et ports éphémères uniquement : jamais ~/Documents/EPFL, jamais 8765–8774, jamais 8790.

    python3 -m unittest discover -s tests -p 'test_sandbox.py'
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import sandbox as sbx  # noqa: E402
import serve  # noqa: E402
import test_quiz as base  # noqa: E402

SANDBOX_PY = HERE / "sandbox.py"


def tree_hash(root):
    """{chemin relatif: sha256} de tous les fichiers (et liens) sous root : pour prouver que la source n'est pas modifiée."""
    out = {}
    for p in sorted(Path(root).rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_symlink():
            out[rel] = "link:" + os.readlink(p)
        elif p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        else:
            out[rel] = "dir"
    return out


def sandbox_dirs():
    """Bacs à sable présents dans le dossier temporaire COURANT : celui du test (voir SeedCase.setUp), pas /tmp."""
    return {p.name for p in Path(tempfile.gettempdir()).glob(f"{sbx.PREFIX}*")}


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def wait_dead(pid, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return not alive(pid)


def run_cli(*args):
    return subprocess.run([sys.executable, str(SANDBOX_PY), *args], capture_output=True, text=True, timeout=90)


class SeedCase(unittest.TestCase):
    """Racine source temporaire : un cours avec quiz, tentative, slides (un petit PDF, un gros), lien symbolique."""

    def setUp(self):
        # Dossier temporaire PROPRE au test (TMPDIR, vu aussi par les sous-processus : --stop retrouve ses racines par pid) : les
        # bacs à sable créés ici y vivent, ceux qu'un autre agent ou un autre lancement crée en parallèle dans /tmp ne sont jamais
        # comptés. Avant, tearDown comparait /tmp/course-quiz-sandbox-* avant / après et échouait dès qu'un autre en créait un.
        own = Path(tempfile.mkdtemp(prefix="cq-test-sandbox-")).resolve()
        old_dir, old_env = tempfile.tempdir, os.environ.get("TMPDIR")
        tempfile.tempdir = str(own)
        os.environ["TMPDIR"] = str(own)

        def restore():
            tempfile.tempdir = old_dir
            if old_env is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old_env
            shutil.rmtree(own, True)

        self.addCleanup(restore)                       # enregistré en premier : exécuté en dernier, après tous les nettoyages du test
        self.own_tmp = own
        self.before = sandbox_dirs()
        self.assertEqual(self.before, set())
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.seed = self.tmp / "seed"
        qdir = self.seed / "Ma1" / "Alpha" / "quizzes" / "W01"
        (qdir / "attempts").mkdir(parents=True)
        quiz = base.fixture()
        quiz["id"] = "ma1-alpha-w01"
        quiz["course"] = {"id": "Alpha", "name": "Alpha", "semester": "Ma1", "dir": "Ma1/Alpha"}
        (qdir / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        slides = qdir.parent / "slides"
        slides.mkdir()
        (slides / "manifest.json").write_text('{"version": 1, "decks": []}', encoding="utf-8")
        (slides / "small.pdf").write_bytes(b"%PDF-1.4 small")
        (slides / "big.pdf").write_bytes(b"0" * (sbx.MAX_COPY + 10))
        (self.seed / "Ma1" / "Alpha" / "Notes.md").write_text("# notes", encoding="utf-8")      # hors quizzes/ : pas copié
        (self.seed / ".course-quiz").mkdir()
        (self.seed / ".course-quiz" / "chats.json").write_text("{}", encoding="utf-8")
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("secret", encoding="utf-8")
        try:
            (qdir.parent / "link").symlink_to(self.outside, target_is_directory=True)
            (qdir / "attempts" / "evil.json").symlink_to(self.outside / "secret.txt")
        except OSError:
            pass
        self.source_hash = tree_hash(self.seed)

    def tearDown(self):
        self.assertEqual(sandbox_dirs() - self.before, set(), "un bac à sable temporaire est resté sur le disque")
        self.assertEqual(tree_hash(self.seed), self.source_hash, "la racine source a été modifiée")


class TestSandboxApi(SeedCase):
    def test_start_verify_stop(self):
        with sbx.Sandbox(seed=self.seed, port=0) as sb:
            pid, root = sb.pid, sb.root
            self.assertTrue(alive(pid))
            self.assertEqual(root.parent, self.own_tmp)                                       # le dossier temporaire du test
            self.assertTrue(root.name.startswith(sbx.PREFIX))
            self.assertEqual(sb.info(), {"url": sb.url, "root": str(root), "pid": pid, "port": sb.port})
            self.assertNotIn(sb.port, range(8765, 8775))
            st, ping = sb.get("/api/ping")
            self.assertEqual(st, 200)
            self.assertEqual(ping["api"], serve.API_VERSION)
            self.assertEqual(ping["api"], 4)
            self.assertEqual(Path(ping["root"]).resolve(), root)
            for feature in ("slides", "cheatsheet", "trash"):
                self.assertIn(feature, ping["features"])
            st, idx = sb.get("/api/index")
            self.assertEqual([q["id"] for c in idx["courses"] for q in c["quizzes"]], ["ma1-alpha-w01"])
            # copie : quizzes/ seulement, fichiers > 5 Mo et liens symboliques exclus
            q = root / "Ma1" / "Alpha" / "quizzes"
            self.assertEqual((q / "W01" / "quiz.json").read_bytes(), (self.seed / "Ma1/Alpha/quizzes/W01/quiz.json").read_bytes())
            self.assertTrue((q / "slides" / "small.pdf").is_file())
            self.assertFalse((q / "slides" / "big.pdf").exists())
            self.assertFalse((q / "link").exists())
            self.assertFalse((q / "W01" / "attempts" / "evil.json").exists())
            self.assertFalse((root / "Ma1" / "Alpha" / "Notes.md").exists())
            self.assertFalse((root / ".course-quiz" / "chats.json").exists())
            # environnement du serveur
            env = dict(kv.split("=", 1) for kv in Path(f"/proc/{pid}/environ").read_text().split("\0") if "=" in kv)
            self.assertEqual(env["QUIZ_CLAUDE_BIN"], str(HERE / "fake_claude.py"))
            self.assertEqual(env["QUIZ_CHAT_CWD"], str(root / ".course-quiz"))
            self.assertEqual(env["QUIZ_CLAUDE_PROJECTS"], str(root / ".claude-projects"))
            self.assertEqual((env["QUIZ_ROOT"], env["QUIZ_QUIET"], env["QUIZ_AUTOGRADE"]), (str(root), "1", "1"))
            self.assertTrue(float(env["QUIZ_GRADE_TIMEOUT"]) <= 60)
            self.assertTrue(os.access(HERE / "fake_claude.py", os.X_OK))
        self.assertTrue(wait_dead(pid))
        self.assertFalse(root.exists())

    def test_with_slides_copies_big_files(self):
        with sbx.Sandbox(seed=self.seed, port=0, with_slides=True) as sb:
            self.assertTrue((sb.root / "Ma1/Alpha/quizzes/slides/big.pdf").is_file())

    def test_demo_quiz_when_source_is_empty(self):
        for seed in (self.tmp / "vide", self.tmp / "inexistante"):
            if seed.name == "vide":
                seed.mkdir()
            with sbx.Sandbox(seed=seed, port=0) as sb:
                st, idx = sb.get("/api/index")
                self.assertEqual([q["id"] for c in idx["courses"] for q in c["quizzes"]], ["ma1-demo-w01"], seed.name)
                st, quiz = sb.get("/api/quizzes/ma1-demo-w01")
                self.assertEqual(st, 200)
        with sbx.Sandbox(seed=self.seed, port=0, demo=True) as sb:                        # --demo en plus de la source
            st, idx = sb.get("/api/index")
            self.assertEqual(sorted(q["id"] for c in idx["courses"] for q in c["quizzes"]), ["ma1-alpha-w01", "ma1-demo-w01"])

    def test_extra_env(self):
        with sbx.Sandbox(seed=self.seed, port=0, env={"FAKE_CLAUDE_GRADE": "half"}) as sb:
            env = Path(f"/proc/{sb.pid}/environ").read_text().split("\0")
            self.assertIn("FAKE_CLAUDE_GRADE=half", env)

    def test_fake_claude_is_used_for_autograde(self):
        """Une réponse rédigée soumise est corrigée par fake_claude (jamais la vraie CLI)."""
        with sbx.Sandbox(seed=self.seed, port=0) as sb:
            quiz = base.fixture()
            answers = {q["id"]: {"text": "some written answer"} for q in quiz["questions"] if q["type"] == "open"}
            req = urllib.request.Request(sb.url + "/api/quizzes/ma1-alpha-w01/attempts", method="POST",
                                         data=json.dumps({"answers": answers}).encode(),
                                         headers={"Content-Type": "application/json", "Origin": sb.url})
            with urllib.request.urlopen(req, timeout=10) as r:
                body = json.load(r)
            self.assertIn("autograde", body)
            attempt_id = body["attempt_id"]
            deadline = time.time() + 20
            job = None
            while time.time() < deadline:
                st, data = sb.get(f"/api/attempts/{attempt_id}")
                job = data.get("autograde")
                if job and job.get("state") in ("done", "failed"):
                    break
                time.sleep(0.2)
            self.assertEqual(job["state"], "done", job)
            self.assertTrue(job.get("cost_usd") is not None)


class TestOwnTempDir(SeedCase):
    def test_a_foreign_sandbox_directory_in_tmp_is_never_counted(self):
        """Déterminisme : un autre lancement crée un course-quiz-sandbox-* dans le /tmp réel pendant le test, tearDown ne le voit pas."""
        real_tmp = Path(self.own_tmp.parent)
        self.assertNotEqual(real_tmp, self.own_tmp)
        foreign = Path(tempfile.mkdtemp(prefix=sbx.PREFIX, dir=real_tmp))
        self.addCleanup(shutil.rmtree, foreign, True)
        self.assertNotIn(foreign.name, sandbox_dirs())
        self.assertEqual(sandbox_dirs() - self.before, set())
        with sbx.Sandbox(seed=self.seed, port=0) as sb:
            self.assertEqual(sandbox_dirs(), {sb.root.name})
            self.assertEqual(sb.root.parent, self.own_tmp)


class TestSandboxRefusals(SeedCase):
    def test_live_port_range_refused_before_anything_is_created(self):
        for port in (8765, 8770, 8774, 8760, 8756):
            with self.assertRaises(sbx.SandboxError, msg=port) as cm:
                sbx.Sandbox(seed=self.seed, port=port).start()
            self.assertIn("8765", str(cm.exception))
        self.assertTrue(sbx.port_overlaps_live(8756) and sbx.port_overlaps_live(8774))
        self.assertFalse(sbx.port_overlaps_live(8755) or sbx.port_overlaps_live(8775) or sbx.port_overlaps_live(8790))

    def test_auto_port_stays_out_of_live_range(self):
        port = sbx.pick_port("auto")
        self.assertIn(port, sbx.AUTO_PORTS)
        self.assertNotIn(port, range(8765, 8775))

    def test_busy_port_held_by_a_running_course_quiz_is_refused(self):
        os.environ["QUIZ_QUIET"] = "1"
        other = serve.make_server(self.tmp, 0)                                          # « serveur vivant » : autre racine
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        port = other.server_address[1]
        with self.assertRaises(sbx.SandboxError) as cm:
            sbx.Sandbox(seed=self.seed, port=port).start()
        self.assertIn("occupé", str(cm.exception))
        res = run_cli("--seed", str(self.seed), "--port", str(port))
        self.assertEqual(res.returncode, 2, res.stdout)
        self.assertIn("occupé", res.stderr)
        self.assertEqual(res.stdout, "")

    def test_verification_fails_on_wrong_api_and_cleans_up(self):
        sb = sbx.Sandbox(seed=self.seed, port=0)
        sb.expected_api = 3                                                              # le serveur répond 4
        with self.assertRaises(sbx.SandboxError) as cm:
            sb.start()
        self.assertIn("api=4", str(cm.exception))
        self.assertIn("attendu 3", str(cm.exception))
        self.assertIsNone(sb.pid)
        self.assertFalse(sb.root.exists())

    def test_server_that_exits_is_reported(self):
        sb = sbx.Sandbox(seed=self.seed, port=0, timeout=5)
        real_launch = sb._launch

        def broken_launch(port):
            real_launch(port)
            sb.proc.terminate()                                                          # le serveur meurt aussitôt
            sb.proc.wait(5)

        sb._launch = broken_launch
        with self.assertRaises(sbx.SandboxError) as cm:
            sb.start()
        self.assertIn("arrêté", str(cm.exception))
        self.assertFalse(sb.root.exists())


class TestSandboxCli(SeedCase):
    def start(self, *extra):
        res = run_cli("--seed", str(self.seed), "--port", "0", *extra)
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, res.stdout)                                      # UNE ligne JSON
        info = json.loads(lines[0])
        self.assertEqual(sorted(info), ["pid", "port", "root", "url"])
        self.addCleanup(lambda: run_cli("--stop", info["root"]))
        return info

    def test_start_then_stop_by_pid(self):
        info = self.start()
        with urllib.request.urlopen(info["url"] + "/api/ping", timeout=5) as r:
            ping = json.load(r)
        self.assertEqual((ping["api"], Path(ping["root"]).resolve()), (4, Path(info["root"])))
        self.assertTrue(alive(info["pid"]))                                              # survit à la fin du script
        res = run_cli("--stop", str(info["pid"]))
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual((out["stopped"], out["removed"]), (info["pid"], info["root"]))
        self.assertTrue(wait_dead(info["pid"]))
        self.assertFalse(Path(info["root"]).exists())
        self.assertEqual(run_cli("--stop", str(info["pid"])).returncode, 2)               # déjà arrêté : inconnu

    def test_stop_by_root(self):
        info = self.start("--env", "FAKE_CLAUDE_GRADE=half")
        self.assertIn("FAKE_CLAUDE_GRADE=half", Path(f"/proc/{info['pid']}/environ").read_text().split("\0"))
        res = run_cli("--stop", info["root"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(wait_dead(info["pid"]))
        self.assertFalse(Path(info["root"]).exists())

    def test_stop_refuses_anything_that_is_not_a_sandbox(self):
        home_probe = self.tmp / "probe"
        home_probe.mkdir()
        (home_probe / "x.txt").write_text("x", encoding="utf-8")
        look_alike = Path(tempfile.mkdtemp(prefix=sbx.PREFIX))                          # bon nom, mais sans marqueur
        self.addCleanup(shutil.rmtree, look_alike, True)
        wrong = Path(tempfile.mkdtemp(prefix=sbx.PREFIX))                               # marqueur qui désigne une autre racine
        self.addCleanup(shutil.rmtree, wrong, True)
        (wrong / sbx.MARKER).write_text(json.dumps({"root": str(self.seed), "pid": os.getpid()}), encoding="utf-8")
        for target in (str(home_probe), str(self.seed), str(Path.home()), "/tmp", "/", str(look_alike), str(wrong), "1",
                       str(os.getpid()), "pas-un-pid-ni-un-chemin"):
            res = run_cli("--stop", target)
            self.assertEqual(res.returncode, 2, target)
            self.assertIn("pas un bac à sable", res.stderr, target)
        self.assertTrue((home_probe / "x.txt").is_file())
        self.assertTrue(look_alike.is_dir() and wrong.is_dir() and self.seed.is_dir())
        self.assertTrue(alive(os.getpid()))
        self.assertEqual(self.source_hash, tree_hash(self.seed))
        shutil.rmtree(look_alike)
        shutil.rmtree(wrong)

    def test_stop_never_kills_an_unrelated_process(self):
        """Marqueur valide mais pid réaffecté à un autre programme : la racine est supprimée, le processus reste."""
        sleeper = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()))
        root = Path(tempfile.mkdtemp(prefix=sbx.PREFIX)).resolve()
        self.addCleanup(shutil.rmtree, root, True)
        (root / sbx.MARKER).write_text(json.dumps({"root": str(root), "pid": sleeper.pid, "port": 1}), encoding="utf-8")
        res = run_cli("--stop", str(root))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIsNone(json.loads(res.stdout)["stopped"])
        self.assertFalse(root.exists())
        self.assertIsNone(sleeper.poll())

    def test_live_port_refused_by_cli(self):
        for port in ("8765", "8774", "8760"):
            res = run_cli("--seed", str(self.seed), "--port", port)
            self.assertEqual(res.returncode, 2, port)
            self.assertIn("refusé", res.stderr)
        res = run_cli("--seed", str(self.seed), "--port", "abc")
        self.assertEqual(res.returncode, 2)


class TestPure(unittest.TestCase):
    def test_quiz_trees(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            for rel in ("Ma1/A/quizzes", "Ba3/B/quizzes", "C/quizzes", ".hidden/quizzes", "Ma1/.x/quizzes", "Ma1/D/notes"):
                (tmp / rel).mkdir(parents=True)
            self.assertEqual(sorted(str(p) for p in sbx.quiz_trees(tmp)), ["Ba3/B/quizzes", "C/quizzes", "Ma1/A/quizzes"])
            self.assertEqual(sbx.quiz_trees(tmp / "absent"), [])
        finally:
            shutil.rmtree(tmp)

    def test_is_sandbox_root_guard(self):
        self.assertFalse(sbx.is_sandbox_root(Path.home()))
        self.assertFalse(sbx.is_sandbox_root(Path("/")))
        self.assertFalse(sbx.is_sandbox_root(Path("/nonexistent/course-quiz-sandbox-x")))


if __name__ == "__main__":
    unittest.main()
