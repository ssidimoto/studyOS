#!/usr/bin/env python3
"""Bac à sable de course-quiz : un serveur isolé, sur une racine temporaire, avec un faux `claude`.

Sert aux agents et aux vérifications de bout en bout : jamais le serveur vivant (ports 8765–8774), jamais
~/Documents/EPFL en écriture.

  python3 tests/sandbox.py [--seed ~/Documents/EPFL] [--port 8790|auto|0] [--with-slides] [--demo] [--env K=V …]
      crée une racine temporaire (course-quiz-sandbox-*), y COPIE les arborescences */quizzes et */*/quizzes de la
      racine source (lue en lecture seule ; fichiers > 5 Mo exclus sauf --with-slides ; liens symboliques ignorés),
      lance serve.py dessus et imprime UNE ligne JSON : {"url", "root", "pid", "port"}. Le serveur reste actif.
  python3 tests/sandbox.py --stop <pid|racine>
      arrête SEULEMENT le serveur lancé par ce script et supprime la racine temporaire.

Environnement du serveur : QUIZ_CLAUDE_BIN=tests/fake_claude.py (aucun appel à la vraie CLI ; FAKE_CLAUDE_* hérités
ou donnés par --env), QUIZ_CHAT_CWD=<racine>/.course-quiz, QUIZ_CLAUDE_PROJECTS=<racine>/.claude-projects,
QUIZ_ROOT=<racine>, QUIZ_QUIET=1, QUIZ_GRADE_TIMEOUT court. Avant de rendre la main, le script VÉRIFIE
GET /api/ping : api == serve.API_VERSION (le code de ce dossier, pas un serveur plus ancien) et root == la racine du bac ;
sinon il tue son propre processus, nettoie et sort avec le code 2.

API Python (tests unitaires) :  with Sandbox(seed=..., port=0) as sb: sb.url, sb.root, sb.port, sb.pid, sb.get("/api/ping")
port : entier (exact, jamais 8765–8774), 0 (port libre choisi par l'OS), "auto" (premier libre de 8790 à 8799).
"""
import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"


def real_root():
    """Racine « réelle » des tests de rétrocompatibilité (lue en lecture seule, jamais modifiée) : $QUIZ_TEST_REAL_ROOT,
    sinon son alias $QUIZ_TEST_SEED, sinon ~/Documents/EPFL. Les tests qui en dépendent sont sautés si elle est absente."""
    given = os.environ.get("QUIZ_TEST_REAL_ROOT") or os.environ.get("QUIZ_TEST_SEED")
    return Path(given).expanduser() if given else Path.home() / "Documents" / "EPFL"

sys.path.insert(0, str(SCRIPTS))

PREFIX = "course-quiz-sandbox-"
MARKER = ".sandbox.json"
LOG = ".sandbox-server.log"
LIVE_PORTS = range(8765, 8775)            # serveur vivant de l'utilisateur : jamais touché
DEFAULT_PORT = 8790
AUTO_PORTS = range(8790, 8800)
MAX_COPY = 5_000_000                      # octets : au-delà, un fichier n'est pas copié (slides) sauf --with-slides
SCAN_SPAN = 10                            # serve.py essaie port … port + 9
STARTED = re.compile(r"course-quiz : (http://127\.0\.0\.1:(\d+))")


class SandboxError(RuntimeError):
    """Démarrage ou vérification impossible (le CLI sort alors avec le code 2)."""


def expected_api():
    import serve
    return serve.API_VERSION


# --------------------------------------------------------------------------- copie de la racine source

def quiz_trees(seed):
    """Dossiers quizzes/ d'une racine source : <seed>/<a>/quizzes et <seed>/<a>/<b>/quizzes (hors noms cachés)."""
    seed = Path(seed)
    found = []
    if not seed.is_dir():
        return found
    for a in sorted(seed.iterdir()):
        if a.name.startswith(".") or a.is_symlink() or not a.is_dir():
            continue
        if (a / "quizzes").is_dir() and not (a / "quizzes").is_symlink():
            found.append((a / "quizzes").relative_to(seed))
        for b in sorted(a.iterdir()):
            if b.name.startswith(".") or b.is_symlink() or not b.is_dir():
                continue
            if (b / "quizzes").is_dir() and not (b / "quizzes").is_symlink():
                found.append((b / "quizzes").relative_to(seed))
    return found


def _ignore(limit):
    def ignore(directory, names):
        skip = []
        for name in names:
            path = Path(directory) / name
            try:
                if path.is_symlink() or (limit is not None and path.is_file() and path.stat().st_size > limit):
                    skip.append(name)
            except OSError:
                skip.append(name)
        return skip
    return ignore


def copy_seed(seed, dest, with_slides=False):
    """Copie les arborescences quizzes/ de `seed` dans `dest` (lecture seule côté source) ; renvoie les chemins copiés."""
    copied = []
    for rel in quiz_trees(seed):
        shutil.copytree(Path(seed) / rel, Path(dest) / rel, symlinks=False, ignore=_ignore(None if with_slides else MAX_COPY))
        copied.append(str(rel))
    return copied


def add_demo(dest):
    """Petit quiz de démonstration (fixture des tests) dans <dest>/Ma1/Demo/quizzes/W01."""
    import quizlib as ql
    quiz = json.loads((HERE / "fixture-quiz.json").read_text(encoding="utf-8"))
    quiz["id"] = "ma1-demo-w01"
    quiz["course"] = {"id": "Demo", "name": "Demo course", "semester": "Ma1", "dir": "Ma1/Demo", "moc": None}
    quiz["scope"] = {"label": "W01", "weeks": [1]}
    quiz["title"] = "Demo course — Week 1: sandbox quiz"
    target = Path(dest) / "Ma1" / "Demo" / "quizzes" / "W01"
    target.mkdir(parents=True, exist_ok=True)
    ql.write_json_atomic(target / "quiz.json", quiz)
    return str(target.relative_to(dest))


# --------------------------------------------------------------------------- ports et processus

def port_overlaps_live(port):
    """Vrai si serve.py, lancé avec --port <port>, essaierait un port du serveur vivant (port … port + 9)."""
    return port <= LIVE_PORTS[-1] and port + SCAN_SPAN - 1 >= LIVE_PORTS[0]


def port_is_free(port):
    """Le port est-il disponible pour serve.py ? Même réglage que lui (SO_REUSEADDR : les connexions en TIME_WAIT d'un
    serveur arrêté à l'instant ne comptent pas)."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def pick_port(port):
    """Port à utiliser : exact (libre, hors plage vive), 0 → libre choisi par l'OS, "auto" → premier libre de 8790–8799."""
    if port in (None, "auto"):
        for p in AUTO_PORTS:
            if port_is_free(p):
                return p
        raise SandboxError(f"aucun port libre entre {AUTO_PORTS[0]} et {AUTO_PORTS[-1]} : des bacs à sable tournent déjà "
                           "(python3 tests/sandbox.py --stop <pid>)")
    port = int(port)
    if port == 0:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
    if port_overlaps_live(port):
        raise SandboxError(f"port {port} refusé : serve.py essaierait aussi {LIVE_PORTS[0]}–{LIVE_PORTS[-1]}, la plage du "
                           "serveur course-quiz vivant (jamais utilisée par le bac à sable)")
    if not 1 <= port <= 65535:
        raise SandboxError(f"port invalide : {port}")
    if not port_is_free(port):
        raise SandboxError(f"le port {port} est déjà occupé (un serveur course-quiz vivant, ou un autre bac à sable ?) : "
                           "choisir un autre --port, ou --port auto")
    return port


def cmdline_of(pid):
    try:
        raw = Path(f"/proc/{int(pid)}/cmdline").read_bytes()
    except (OSError, ValueError):
        return None
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]


def is_our_server(pid, root):
    """Le processus <pid> est-il bien un serve.py lancé sur cette racine (/proc/<pid>/cmdline) ?"""
    args = cmdline_of(pid)
    if not args:
        return False
    try:
        at = args.index("--root")
    except ValueError:
        return False
    return any(Path(a).name == "serve.py" for a in args) and at + 1 < len(args) and Path(args[at + 1]).resolve() == Path(root).resolve()


def terminate(pid, root, grace=5.0):
    """SIGTERM (puis SIGKILL) au groupe de <pid> s'il s'agit bien du serveur de cette racine ; True si un processus a été arrêté."""
    if not is_our_server(pid, root):
        return False
    try:
        os.killpg(int(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            return False
    deadline = time.time() + grace
    while time.time() < deadline:
        if not Path(f"/proc/{int(pid)}").exists() or _zombie(pid):
            return True
        time.sleep(0.05)
    try:
        os.killpg(int(pid), signal.SIGKILL)
    except OSError:
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass
    return True


def _zombie(pid):
    try:
        return Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError, ValueError):
        return True


def is_sandbox_root(root):
    """Garde-fou avant toute suppression : sous le dossier temporaire, nom course-quiz-sandbox-*, marqueur présent."""
    root = Path(root)
    try:
        real = root.resolve()
        return (real.name.startswith(PREFIX) and real.parent == Path(tempfile.gettempdir()).resolve() and real.is_dir()
                and json.loads((real / MARKER).read_text(encoding="utf-8")).get("root") == str(real))
    except (OSError, ValueError, AttributeError):
        return False


# --------------------------------------------------------------------------- le bac à sable

class Sandbox:
    """Racine temporaire + serveur serve.py isolé. Utilisable comme gestionnaire de contexte."""

    def __init__(self, seed=None, port=DEFAULT_PORT, with_slides=False, demo=None, env=None, timeout=25.0):
        self.seed = Path(seed).expanduser() if seed else Path.home() / "Documents" / "EPFL"
        self.requested_port = port
        self.with_slides = with_slides
        self.demo = demo                     # None : seulement si la racine source ne fournit aucun quiz
        self.extra_env = dict(env or {})
        self.timeout = timeout
        self.root = None
        self.proc = None
        self.port = None
        self.url = None
        self.copied = []
        self.expected_api = None             # None : serve.API_VERSION de ce dossier

    @property
    def pid(self):
        return self.proc.pid if self.proc else None

    def info(self):
        return {"url": self.url, "root": str(self.root), "pid": self.pid, "port": self.port}

    # -- démarrage
    def start(self):
        port = pick_port(self.requested_port)             # refus avant de créer quoi que ce soit
        self.root = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
        try:
            self.copied = copy_seed(self.seed, self.root, self.with_slides)
            if self.demo or (self.demo is None and not self.copied):
                self.copied.append(add_demo(self.root))
            self._launch(port)
            self._verify(port)
        except BaseException:
            self.stop()
            raise
        return self

    def _env(self):
        env = dict(os.environ)
        env.update({
            "QUIZ_CLAUDE_BIN": str(HERE / "fake_claude.py"),
            "QUIZ_CHAT_CWD": str(self.root / ".course-quiz"),
            "QUIZ_CLAUDE_PROJECTS": str(self.root / ".claude-projects"),
            "QUIZ_ROOT": str(self.root),
            "QUIZ_QUIET": "1",
            "QUIZ_AUTOGRADE": "1",
            "QUIZ_GRADE_TIMEOUT": os.environ.get("QUIZ_GRADE_TIMEOUT") or "30",
            "PYTHONUNBUFFERED": "1",
        })
        env.update(self.extra_env)
        return env

    def _launch(self, port):
        log = self.root / LOG
        with open(log, "wb") as out:
            self.proc = subprocess.Popen(
                [sys.executable, "-u", str(SCRIPTS / "serve.py"), "--root", str(self.root), "--port", str(port)],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=self._env(),
                start_new_session=True, cwd=str(self.root))
        (self.root / MARKER).write_text(json.dumps({
            "root": str(self.root), "pid": self.proc.pid, "port": port, "seed": str(self.seed),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": "tests/sandbox.py"}), encoding="utf-8")

    def _log(self):
        try:
            return (self.root / LOG).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _verify(self, port):
        deadline = time.time() + self.timeout
        actual = None
        while time.time() < deadline:
            text = self._log()
            m = STARTED.search(text)
            if m:
                actual = int(m.group(2))
                break
            if "tourne déjà" in text:
                raise SandboxError(f"un serveur course-quiz tourne déjà sur le port {port} (ou voisin) : le bac à sable ne s'y "
                                   f"substitue pas.\n{text.strip()}")
            if self.proc.poll() is not None:
                raise SandboxError(f"serve.py s'est arrêté (code {self.proc.returncode}) :\n{text.strip()}")
            time.sleep(0.05)
        if actual is None:
            raise SandboxError(f"serve.py n'a pas démarré en {self.timeout:.0f} s :\n{self._log().strip()}")
        if actual != port:
            raise SandboxError(f"serve.py a pris le port {actual} au lieu de {port} (port occupé entre-temps ?)")
        if port_overlaps_live(port) or actual in LIVE_PORTS:
            raise SandboxError(f"port {actual} dans la plage du serveur vivant ({LIVE_PORTS[0]}–{LIVE_PORTS[-1]})")
        self.port = actual
        self.url = f"http://127.0.0.1:{actual}"
        ping = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.url}/api/ping", timeout=2) as r:
                    ping = json.load(r)
                break
            except (OSError, ValueError):
                time.sleep(0.05)
        want = self.expected_api if self.expected_api is not None else expected_api()
        if not isinstance(ping, dict) or ping.get("app") != "course-quiz":
            raise SandboxError(f"{self.url}/api/ping ne répond pas comme course-quiz : {ping!r}")
        if ping.get("api") != want:
            raise SandboxError(f"le serveur sur {self.url} répond api={ping.get('api')!r}, attendu {want} : ce n'est pas le code de "
                               "ce dossier (un ancien serveur occupe le port ?)")
        if Path(str(ping.get("root"))).resolve() != self.root:
            raise SandboxError(f"le serveur sur {self.url} sert la racine {ping.get('root')!r} au lieu de {self.root} : "
                               "ce n'est pas le bac à sable (un serveur vivant occupe le port ?)")

    # -- arrêt
    def stop(self):
        """Arrête SEULEMENT le processus lancé ici, puis supprime la racine temporaire (si c'est bien un bac à sable)."""
        proc, root = self.proc, self.root
        if proc is not None:
            if proc.poll() is None:
                terminate(proc.pid, root) or _kill_own(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if root is not None and root.exists():
            if root.parent == Path(tempfile.gettempdir()).resolve() and root.name.startswith(PREFIX):
                shutil.rmtree(root, ignore_errors=True)
        self.proc = None
        return self

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def get(self, path):
        """GET <url><path> → (statut, JSON ou octets)."""
        try:
            with urllib.request.urlopen(self.url + path, timeout=10) as r:
                status, body = r.status, r.read()
        except urllib.error.HTTPError as err:
            status, body = err.code, err.read()
        try:
            return status, json.loads(body)
        except ValueError:
            return status, body


def _kill_own(proc):
    """Dernier recours pour un Popen lancé ici dont /proc ne permet pas la vérification de ligne de commande."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        proc.terminate()
    return True


# --------------------------------------------------------------------------- --stop

def find_sandbox(target):
    """Racine d'un bac à sable désigné par son chemin ou par le pid de son serveur ; None si inconnu."""
    if re.fullmatch(r"\d+", str(target)):
        for marker in sorted(Path(tempfile.gettempdir()).glob(f"{PREFIX}*/{MARKER}")):
            try:
                if json.loads(marker.read_text(encoding="utf-8")).get("pid") == int(target):
                    return marker.parent.resolve()
            except (OSError, ValueError):
                continue
        return None
    return Path(target).expanduser().resolve()


def stop_sandbox(target):
    """Arrête le serveur d'un bac à sable et supprime sa racine ; renvoie un dict, ou lève SandboxError si `target`
    n'est pas un bac à sable créé par ce script (aucun processus tué, rien supprimé)."""
    root = find_sandbox(target)
    if root is None or not is_sandbox_root(root):
        raise SandboxError(f"« {target} » n'est pas un bac à sable lancé par tests/sandbox.py (racine {PREFIX}* sous "
                           f"{tempfile.gettempdir()} avec {MARKER}) : rien n'est arrêté ni supprimé")
    marker = json.loads((root / MARKER).read_text(encoding="utf-8"))
    pid = marker.get("pid")
    killed = terminate(pid, root) if isinstance(pid, int) else False
    shutil.rmtree(root)
    return {"stopped": pid if killed else None, "removed": str(root)}


# --------------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", default=str(Path.home() / "Documents" / "EPFL"),
                    help="racine source (lecture seule) dont */quizzes et */*/quizzes sont copiés")
    ap.add_argument("--port", default=str(DEFAULT_PORT), help="port : entier (défaut 8790), 0 (libre au choix de l'OS), auto (8790–8799)")
    ap.add_argument("--with-slides", action="store_true", help="copier aussi les fichiers de plus de 5 Mo (PDF des slides)")
    ap.add_argument("--demo", action="store_true", help="ajouter le quiz de démonstration même si la racine source en fournit")
    ap.add_argument("--env", action="append", default=[], metavar="CLE=VALEUR", help="variable d'environnement du serveur (ex. FAKE_CLAUDE_GRADE=half)")
    ap.add_argument("--timeout", type=float, default=25.0, help="secondes d'attente du démarrage")
    ap.add_argument("--stop", metavar="PID|RACINE", help="arrêter ce bac à sable et supprimer sa racine")
    args = ap.parse_args(argv)

    try:
        if args.stop:
            print(json.dumps(stop_sandbox(args.stop)))
            return 0
        extra = {}
        for item in args.env:
            key, sep, value = item.partition("=")
            if not sep or not key:
                ap.error(f"--env attend CLE=VALEUR, reçu {item!r}")
            extra[key] = value
        port = args.port if args.port == "auto" else int(args.port)
        sb = Sandbox(seed=args.seed, port=port, with_slides=args.with_slides, demo=True if args.demo else None,
                     env=extra, timeout=args.timeout)
        sb.start()
    except SandboxError as exc:
        print(f"sandbox : {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"sandbox : {exc}", file=sys.stderr)
        return 2
    print(json.dumps(sb.info()), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
