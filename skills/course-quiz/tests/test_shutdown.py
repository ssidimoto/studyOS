"""Arrêt du serveur (serve.py main) : SIGTERM / SIGHUP font exécuter les hooks atexit, donc plus de `claude` orphelin.

Les appels à `claude` (cheat sheet, correction automatique) sont lancés avec start_new_session=True : Ctrl+C sur le serveur ne
les atteint pas, c'est le hook atexit de chaque module qui les tue. Or un SIGTERM (bin/stop-quizz) ou un SIGHUP (terminal
fermé) tue Python SANS exécuter atexit : l'appel en cours restait, orphelin, sans délai d'expiration.

Serveur lancé par tests/sandbox.py (racine temporaire, faux claude lent), jamais le serveur vivant. Les processus `claude` du test
sont retrouvés par leur pid (journal du faux claude) ou par l'environnement (chemin du journal, propre au test) ; seuls ceux-là
sont tués, par pid, dans le finally.

    python3 -m unittest discover -s tests -p 'test_shutdown.py'
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import sandbox as sbx  # noqa: E402

SLUG = "ma1-demo"                                  # cours de démonstration du bac à sable (--demo)


def alive(pid):
    try:
        os.kill(pid, 0)
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def fake_claudes(token):
    """pids des faux `claude` dont l'environnement contient `token` (le chemin du journal de CE test) : sert de filet quand le
    journal n'a pas pu être lu."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if token in (entry / "environ").read_bytes() and b"fake_claude.py" in (entry / "cmdline").read_bytes():
                found.append(int(entry.name))
        except OSError:
            continue
    return found


def wait_for(predicate, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


class TestSignalsRunTheExitHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.log = self.dir / "claude.jsonl"
        self.sb = sbx.Sandbox(seed=self.dir / "empty-seed", demo=True, port=0, env={
            "FAKE_CLAUDE_CHEAT": "slow", "FAKE_CLAUDE_SLEEP": "60", "FAKE_CLAUDE_MARK": str(self.dir / "mark"),
            "FAKE_CLAUDE_LOG": str(self.log), "QUIZ_CHEAT_TIMEOUT": "120"})
        self.claude = []

    def tearDown(self):
        """Ne tue que ce que ce test a lancé : le faux claude (par pid, après vérification de son environnement) puis le bac à sable."""
        try:
            for pid in set(self.claude) | set(fake_claudes(str(self.log).encode())):
                if alive(pid) and str(self.log).encode() in Path(f"/proc/{pid}/environ").read_bytes():
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except OSError:
                        os.kill(pid, signal.SIGKILL)
        finally:
            self.sb.stop()

    def start_a_slow_addition(self):
        """Serveur démarré, un ajout de cheat sheet en cours (le faux claude attend 60 s) ; renvoie le pid du faux claude."""
        self.sb.start()
        req = urllib.request.Request(f"{self.sb.url}/api/courses/{SLUG}/cheatsheet/add", method="POST",
                                     data=json.dumps({"text": "an excerpt that keeps Claude busy"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 202)
        self.assertTrue(wait_for(lambda: self.log.exists() and self.log.read_text().strip(), 15), "le faux claude n'a pas démarré")
        pid = json.loads(self.log.read_text().splitlines()[0])["pid"]
        self.claude.append(pid)
        self.assertTrue(alive(pid))
        self.assertNotEqual(os.getpgid(pid), os.getpgid(self.sb.pid))        # start_new_session : hors du groupe du serveur
        return pid

    def assert_clean_exit_after(self, signum, pid):
        os.kill(self.sb.pid, signum)                                         # au serveur seul : pas au groupe, pas à `claude`
        self.assertTrue(wait_for(lambda: self.sb.proc.poll() is not None, 10), "le serveur ne s'arrête pas")
        self.assertTrue(wait_for(lambda: not alive(pid), 3),
                        f"le claude du test (pid {pid}) a survécu à l'arrêt du serveur : orphelin sans délai d'expiration")
        self.assertEqual(self.sb.proc.returncode, 0, "arrêt demandé : code 0, pas une mort par signal")

    def test_sigterm_kills_the_claude_calls(self):
        """bin/stop-quizz envoie SIGTERM."""
        self.assert_clean_exit_after(signal.SIGTERM, self.start_a_slow_addition())

    def test_sighup_kills_the_claude_calls(self):
        """Fermeture du terminal."""
        self.assert_clean_exit_after(signal.SIGHUP, self.start_a_slow_addition())

    @unittest.skipUnless(signal.getsignal(signal.SIGINT) is signal.default_int_handler,
                         "SIGINT ignoré dans ce processus (lancé en arrière-plan par un shell) : Python n'y installe pas KeyboardInterrupt")
    def test_ctrl_c_still_does_the_same(self):
        self.assert_clean_exit_after(signal.SIGINT, self.start_a_slow_addition())

    def test_a_server_started_under_nohup_ignores_sighup_as_asked(self):
        """`nohup` laisse SIGHUP ignoré : le gestionnaire ne doit pas le remplacer, sinon fermer le terminal arrêterait un serveur
        lancé pour survivre."""
        real = subprocess.Popen

        def popen(*args, **kwargs):
            return real(*args, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN), **kwargs)

        with mock.patch.object(sbx.subprocess, "Popen", popen):
            self.sb.start()
        os.kill(self.sb.pid, signal.SIGHUP)
        time.sleep(1.0)
        self.assertIsNone(self.sb.proc.poll(), "le serveur lancé sous nohup s'est arrêté sur SIGHUP")
        self.assertEqual(self.sb.get("/api/ping")[0], 200)
        os.kill(self.sb.pid, signal.SIGTERM)                                 # SIGTERM, lui, l'arrête toujours
        self.assertTrue(wait_for(lambda: self.sb.proc.poll() is not None, 10))
        self.assertEqual(self.sb.proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
