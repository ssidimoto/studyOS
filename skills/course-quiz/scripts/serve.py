#!/usr/bin/env python3
"""Serveur local du skill course-quiz : passer les quiz, enregistrer les tentatives, suivre leur correction.

Usage: serve.py [--root ~/Documents/EPFL] [--port 8765] [--open]

Écoute uniquement sur 127.0.0.1. Si une instance tourne déjà sur le port, affiche son URL et quitte.

Les modules stats, chat_store et claude_local reçoivent le Handler et utilisent son API publique :
send, error, read_json, host_ok, origin_ok, path_parts, query, start_stream, stream_line, root.

Correction automatique (autograde.py) : à la soumission, les réponses rédigées sont corrigées par la CLI claude
locale dans un thread, question par question, sous WRITE_LOCK au moment d'écrire (QUIZ_AUTOGRADE=0 pour la couper).
L'élève peut remplacer la note d'une question par ses propres points : PATCH /api/attempts/<id>/points.

Préférences de l'interface (prefs.py) : GET / PUT /api/prefs, fichier <root>/.course-quiz/prefs.json.
"""
import argparse
import copy
import getpass
import http.client
import json
import os
import re
import sys
import threading
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402
import stats  # noqa: E402
import chat_store  # noqa: E402
import claude_local  # noqa: E402
import autograde  # noqa: E402
import prefs  # noqa: E402

try:
    import pwd
except ImportError:  # pragma: no cover — hors Unix
    pwd = None

APP = "course-quiz"
ASSETS = ql.SKILL_DIR / "assets"
STATIC = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8",
          "chat.js": "text/javascript; charset=utf-8", "chat.css": "text/css; charset=utf-8"}
KATEX_CANDIDATES = [os.environ.get("QUIZ_KATEX_DIR"), str(ASSETS / "vendor" / "katex"),
                    "/usr/share/code/resources/app/node_modules/katex/dist"]
KATEX_CDN = "https://cdn.jsdelivr.net/npm/katex@0.16.22/dist/"
MIME = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff2": "font/woff2",
        ".woff": "font/woff", ".ttf": "font/ttf"}
MAX_BODY = 1_000_000
WRITE_LOCK = threading.Lock()
API_VERSION = 3
FEATURES = ["parts", "themes", "stats", "chat", "autograde", "prefs"]
SEGMENT = re.compile(r"[A-Za-z0-9_.:-]{1,120}")
PART_WORDS = set(ql.PART_ALIASES) | ql.ALL_PART_WORDS


def is_shell(parts):
    """Chemins servis par la coquille SPA (app.html) ; la query string (?nouveau, ?retour=…) est ignorée."""
    if not parts:
        return True
    if parts[0] in ("q", "a") and len(parts) == 2:
        return True
    if parts[0] == "q" and len(parts) == 3 and parts[2] in PART_WORDS:
        return True
    if parts[0] == "c" and 2 <= len(parts) <= 4 and all(SEGMENT.fullmatch(p) for p in parts[1:]):
        return len(parts) == 2 or parts[2] == "thematiques"
    return False


def dashboard_redirect(parts):
    """Ancien tableau de bord (/dashboard[/<cours>[/…]]) → Location de la page qui le remplace, None si chemin invalide."""
    if parts[0] != "dashboard" or len(parts) > 4 or not all(SEGMENT.fullmatch(p) for p in parts[1:]):
        return None
    return f"/c/{parts[1]}" if len(parts) > 1 else "/"


def display_name():
    """Prénom d'affichage local : $QUIZ_USER_NAME, sinon 1er mot du champ GECOS, sinon login capitalisé ; None si rien."""
    env = os.environ.get("QUIZ_USER_NAME")
    if env is not None:
        return env.strip() or None
    gecos = ""
    if pwd is not None:
        try:
            gecos = pwd.getpwuid(os.getuid()).pw_gecos or ""
        except (KeyError, OSError):
            gecos = ""
    first = gecos.split(",")[0].split()
    if first:
        return first[0]
    try:
        login = getpass.getuser()
    except (KeyError, OSError):
        return None
    return login[:1].upper() + login[1:] if login else None


def katex_dir():
    for c in KATEX_CANDIDATES:
        if c and (Path(c) / "katex.min.js").is_file():
            return Path(c).resolve()
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "course-quiz/1"
    root = ql.EPFL_ROOT
    headers_sent = False
    streaming = False

    # -- utilitaires
    def log_message(self, fmt, *args):
        if os.environ.get("QUIZ_QUIET"):
            return
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def send(self, status, body=b"", ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def end_headers(self):
        self.headers_sent = True
        super().end_headers()

    def error(self, status, message):
        self.send(status, {"error": message})

    def host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def origin_ok(self):
        """Pas d'en-tête Origin → True ; sinon exactement http://127.0.0.1:<port> ou http://localhost:<port>."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def query(self):
        """Paramètres de la query string : {nom: première valeur} (valeurs vides conservées)."""
        return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query, keep_blank_values=True).items()}

    def start_stream(self, ctype="application/x-ndjson; charset=utf-8"):
        """Ouvre une réponse 200 en flux (sans Content-Length, connexion fermée à la fin)."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.streaming = True

    def stream_line(self, obj):
        """Écrit une ligne NDJSON et vide le tampon ; False (sans lever) si le client est parti."""
        line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.wfile.write(line)
            self.wfile.flush()
            return True
        except (OSError, ValueError):  # BrokenPipeError, ConnectionResetError, fichier fermé
            return False

    def delegate(self, fn, *args):
        """Appelle un module (stats, chat_store, claude_local) ; exception non gérée ou aucune réponse → 500 si possible."""
        try:
            fn(*args)
            if self.headers_sent:
                return
            message = "erreur interne : aucune réponse du module"
        except Exception as exc:  # noqa: BLE001 — un module défaillant ne doit pas tuer la requête
            message = f"erreur interne : {type(exc).__name__}: {exc}"
            if self.streaming:
                self.log_message("%s", message)
                self.stream_line({"type": "error", "code": "internal", "message": message})
                return
        self.log_message("%s", message)
        if self.headers_sent:
            return
        self._headers_buffer = []  # en-têtes partiels (send_response sans end_headers) : on repart de zéro
        try:
            self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message)
        except OSError:
            pass

    def read_json(self):
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self.error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type application/json requis")
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "corps trop volumineux")
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8") or "null")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.error(HTTPStatus.BAD_REQUEST, "JSON invalide")
            return None
        if not isinstance(data, dict):
            self.error(HTTPStatus.BAD_REQUEST, "objet JSON attendu")
            return None
        return data

    def path_parts(self):
        return [unquote(p) for p in urlsplit(self.path).path.split("/") if p]

    # -- routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host non autorisé")
        parts = self.path_parts()
        try:
            if is_shell(parts):
                return self.send(HTTPStatus.OK, (ASSETS / "app.html").read_bytes(), "text/html; charset=utf-8")
            location = dashboard_redirect(parts)
            if location:
                return self.send(HTTPStatus.FOUND, b"", "text/plain; charset=utf-8", {"Location": location})
            if parts[0] == "assets" and len(parts) == 2 and parts[1] in STATIC:
                if not (ASSETS / parts[1]).is_file():
                    return self.error(HTTPStatus.NOT_FOUND, "introuvable")
                return self.send(HTTPStatus.OK, (ASSETS / parts[1]).read_bytes(), STATIC[parts[1]])
            if parts[0] == "vendor" and len(parts) >= 3 and parts[1] == "katex":
                return self.katex("/".join(parts[2:]))
            if parts[0] == "api":
                return self.api_get(parts[1:])
        except OSError as exc:
            return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
        return self.error(HTTPStatus.NOT_FOUND, "introuvable")

    def katex(self, rel):
        if not re.fullmatch(r"[A-Za-z0-9_./-]+", rel) or ".." in rel.split("/"):
            return self.error(HTTPStatus.NOT_FOUND, "introuvable")
        base = katex_dir()
        if base is None:
            return self.send(HTTPStatus.FOUND, b"", "text/plain", {"Location": KATEX_CDN + rel})
        target = (base / rel).resolve()
        if not target.is_relative_to(base) or not target.is_file() or target.suffix not in MIME:
            return self.error(HTTPStatus.NOT_FOUND, "introuvable")
        return self.send(HTTPStatus.OK, target.read_bytes(), MIME[target.suffix])

    def api_get(self, parts):
        if parts == ["ping"]:
            return self.send(HTTPStatus.OK, {"app": APP, "schema": ql.SCHEMA_VERSION, "root": str(self.root),
                                             "api": API_VERSION, "features": FEATURES, "user": display_name()})
        if parts == ["prefs"]:
            return self.send(HTTPStatus.OK, prefs.load(self.root))
        if parts == ["index"]:
            return self.send(HTTPStatus.OK, ql.index(self.root))
        if parts == ["stats"]:
            return self.delegate(lambda: self.send(HTTPStatus.OK, stats.build(self.root)))
        if parts == ["claude", "status"]:
            return self.delegate(claude_local.handle, self, "GET", ["status"])
        if parts and parts[0] == "chats":
            return self.chats("GET", parts[1:])
        if len(parts) == 2 and parts[0] == "quizzes":
            entry = ql.find_quiz(self.root, parts[1])
            if not entry:
                return self.error(HTTPStatus.NOT_FOUND, "quiz introuvable")
            errors, _, _ = ql.validate(entry["quiz"], None, check_note=False)
            if errors:
                return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "quiz invalide : " + "; ".join(errors[:5]))
            return self.send(HTTPStatus.OK, ql.student_view(entry["quiz"]))
        if len(parts) == 2 and parts[0] == "attempts":
            found = ql.find_attempt(self.root, parts[1])
            if not found:
                return self.error(HTTPStatus.NOT_FOUND, "tentative introuvable")
            entry, path = found
            attempt = ql.load_json(path)
            quiz = entry["quiz"]
            try:
                computed = ql.compute(quiz, copy.deepcopy(attempt))  # recalcul à la volée, fichier inchangé
            except (KeyError, TypeError, ValueError, AttributeError):
                computed = attempt
            view = dict(quiz)
            view["estimated_minutes"] = ql.estimate_minutes(quiz)
            view["part_summary"] = ql.part_summary(quiz)
            return self.send(HTTPStatus.OK, {
                "attempt": computed, "quiz": view,
                "quiz_changed": ql.quiz_changed(entry, attempt),
                "note_status": ql.note_status(quiz),
                "autograde": autograde.GRADER.get(parts[1]),
            })
        return self.error(HTTPStatus.NOT_FOUND, "introuvable")

    def chats(self, method, rest):
        """/api/chats… : messages et stop → claude_local ; le reste → chat_store.

        Garanties avant délégation : Host/Origin vérifiés, segments sans caractère de contrôle (sinon 404),
        POST/PATCH en application/json (sinon 415, même pour /stop : envoyer {}).
        """
        if not all(s.isprintable() for s in rest):
            return self.error(HTTPStatus.NOT_FOUND, "introuvable")
        if method != "GET" and self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self.error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type application/json requis")
        if len(rest) == 2 and rest[1] in ("messages", "stop"):
            return self.delegate(claude_local.handle, self, method, rest)
        return self.delegate(chat_store.handle, self, method, rest)

    def do_POST(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host non autorisé")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin non autorisée")
        parts = self.path_parts()
        if len(parts) >= 2 and parts[0] == "api" and parts[1] == "chats":
            return self.chats("POST", parts[2:])
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "quizzes" and parts[3] == "attempts":
            data = self.read_json()
            if data is None:
                return
            try:
                keys = ql.parse_parts(data.get("parts", data.get("part")))
            except ValueError as exc:
                return self.error(HTTPStatus.BAD_REQUEST, str(exc))
            entry = ql.find_quiz(self.root, parts[2])
            if not entry:
                return self.error(HTTPStatus.NOT_FOUND, "quiz introuvable")
            quiz = entry["quiz"]
            errors, _, _ = ql.validate(quiz, None, check_note=False)
            if errors:
                return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "quiz invalide")
            started = data.get("started_at") if isinstance(data.get("started_at"), str) else None
            attempt = ql.new_attempt(quiz, entry["path"], data.get("answers"), started, parts=keys, hints=data.get("hints"))
            with WRITE_LOCK:
                path, attempt_id = ql.create_attempt_file(entry["dir"], quiz["id"], attempt)
            body = {"attempt_id": attempt_id, "status": attempt["status"], "totals": attempt["totals"],
                    "parts": attempt["parts"]}
            if autograde.enabled() and autograde.needs_grading(quiz, attempt):
                try:
                    body["autograde"] = autograde.GRADER.start(self.root, attempt_id, WRITE_LOCK)
                except Exception as exc:  # noqa: BLE001 — la tentative est enregistrée : la correction peut attendre
                    self.log_message("correction automatique non lancée : %s", exc)
            return self.send(HTTPStatus.CREATED, body)
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "attempts" and parts[3] == "review":
            return self.start_review(parts[2])
        return self.error(HTTPStatus.NOT_FOUND, "introuvable")

    def start_review(self, attempt_id):
        """POST /api/attempts/<id>/review {} : (re)lance la correction des réponses rédigées par Claude → 202."""
        if self.read_json() is None:
            return None
        found = ql.find_attempt(self.root, attempt_id)
        if not found:
            return self.error(HTTPStatus.NOT_FOUND, "tentative introuvable")
        entry, path = found
        try:
            attempt = ql.load_json(path)
        except (OSError, ValueError) as exc:
            return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"tentative illisible : {exc}")
        if autograde.GRADER.active(attempt_id):
            return self.error(HTTPStatus.CONFLICT, "une correction par Claude est déjà en cours pour cette tentative")
        if attempt.get("claude_review"):
            # apply_review remplacerait toute la couche claude (y compris les override_auto d'une correction manuelle)
            return self.error(HTTPStatus.CONFLICT, "tentative déjà corrigée par Claude ; pour une nouvelle correction, "
                                                   f"demande « corrige mon quiz {attempt_id} » dans Claude Code")
        if not autograde.needs_grading(entry["quiz"], attempt):
            return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "aucune réponse rédigée à corriger dans cette tentative")
        try:
            job = autograde.GRADER.start(self.root, attempt_id, WRITE_LOCK)
        except autograde.Busy as exc:
            return self.error(HTTPStatus.CONFLICT, str(exc))
        return self.send(HTTPStatus.ACCEPTED, {"autograde": job})

    def do_PATCH(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host non autorisé")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin non autorisée")
        parts = self.path_parts()
        if len(parts) >= 2 and parts[0] == "api" and parts[1] == "chats":
            return self.chats("PATCH", parts[2:])
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "attempts" and parts[3] == "points":
            data = self.read_json()
            if data is None:
                return
            found = ql.find_attempt(self.root, parts[2])
            if not found:
                return self.error(HTTPStatus.NOT_FOUND, "tentative introuvable")
            entry, path = found
            with WRITE_LOCK:
                attempt = ql.load_json(path)
                try:
                    ql.apply_manual(entry["quiz"], attempt, data.get("grades"))
                except ValueError as exc:
                    return self.error(HTTPStatus.BAD_REQUEST, str(exc))
                ql.write_json_atomic(path, attempt)
            return self.send(HTTPStatus.OK, {"attempt": attempt})
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "attempts" and parts[3] == "self":
            data = self.read_json()
            if data is None:
                return
            found = ql.find_attempt(self.root, parts[2])
            if not found:
                return self.error(HTTPStatus.NOT_FOUND, "tentative introuvable")
            entry, path = found
            with WRITE_LOCK:
                attempt = ql.load_json(path)
                try:
                    ql.apply_self(entry["quiz"], attempt, data.get("grades"))
                except ValueError as exc:
                    return self.error(HTTPStatus.BAD_REQUEST, str(exc))
                ql.write_json_atomic(path, attempt)
            return self.send(HTTPStatus.OK, {"attempt": attempt})
        return self.error(HTTPStatus.NOT_FOUND, "introuvable")

    def do_PUT(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host non autorisé")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin non autorisée")
        if self.path_parts() == ["api", "prefs"]:
            data = self.read_json()
            if data is None:
                return None
            try:
                archived = prefs.parse_archived(data.get("archived"))
            except ValueError as exc:
                return self.error(HTTPStatus.BAD_REQUEST, str(exc))
            try:
                with WRITE_LOCK:
                    archived = prefs.save_archived(self.root, archived)
            except OSError as exc:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"préférences non enregistrées : {exc}")
            return self.send(HTTPStatus.OK, {"archived": archived})
        return self.error(HTTPStatus.METHOD_NOT_ALLOWED, "méthode non supportée")

    def do_DELETE(self):
        self.error(HTTPStatus.METHOD_NOT_ALLOWED, "méthode non supportée")


def make_server(root, port):
    handler = type("BoundHandler", (Handler,), {"root": Path(root)})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def running_instance(port):
    """JSON du ping si une instance course-quiz répond sur ce port, sinon None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            data = json.load(r)
    except (OSError, ValueError, http.client.HTTPException):  # port tenu par un service non HTTP
        return None
    return data if isinstance(data, dict) and data.get("app") == APP else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(ql.EPFL_ROOT))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="ouvrir le navigateur")
    ap.add_argument("--path", default="/", help="page à ouvrir avec --open (ex. /q/ma1-corpstrat-w01)")
    args = ap.parse_args()

    for port in range(args.port, args.port + 10):
        ping = running_instance(port)
        if ping:
            url = f"http://127.0.0.1:{port}{args.path}"
            print(f"course-quiz tourne déjà : {url}")
            api = ping.get("api")
            if not (isinstance(api, int) and not isinstance(api, bool) and api >= API_VERSION):
                print("⚠ une ancienne version du serveur tourne (interface d'avant : sans page de cours, "
                      "thématiques ni archivage) : pkill -f course-quiz/scripts/serve.py puis relance")
            if args.open:
                webbrowser.open(url)
            return 0
        try:
            server = make_server(args.root, port)
            break
        except OSError:
            continue
    else:
        sys.exit("aucun port libre")
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"course-quiz : {url}  (racine {args.root}, KaTeX {katex_dir() or 'CDN'}) — Ctrl+C pour arrêter", flush=True)
    if args.open:
        webbrowser.open(url + args.path)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
