#!/usr/bin/env python3
"""Serveur local du skill course-quiz : passer les quiz, enregistrer les tentatives, suivre leur correction.

Usage: serve.py [--root ~/Documents/EPFL] [--port 8765] [--open]

Écoute uniquement sur 127.0.0.1. Si une instance tourne déjà sur le port, affiche son URL et quitte.

Les modules stats, chat_store et claude_local reçoivent le Handler et utilisent son API publique :
send, send_bytes, send_ranged, error, read_json, host_ok, origin_ok, path_parts, query, start_stream, stream_line, root.

Modules d'API (API_MODULES : slides, cheatsheet et notes) : un module `scripts/<nom>.py` est chargé à la demande, ignoré
s'il n'existe pas encore, et ajoute ses routes sans toucher à ce fichier. Protocole : `matches(method, parts) -> bool`
et `handle(h, method, parts) -> None`, où `parts` = segments du chemin APRÈS « api » (ex. ["quizzes", "<id>", "slides"]),
`h` = le Handler ; attribut facultatif `BODY_REQUIRED` (cf. Handler.body_problem). Les modules sont consultés avant les
routes intégrées, pour tout chemin /api/…, une fois Host et Origin (hors GET) vérifiés. Un module qui n'importe pas (erreur
de syntaxe, dépendance manquante) est mis de côté sans gêner le reste : les routes intégrées et l'autre module répondent
normalement, seules les routes que ce module déclare dans API_MODULE_ROUTES répondent 500, et /api/ping le signale
(« broken_modules »).

Correction automatique (autograde.py) : à la soumission, les réponses rédigées sont corrigées par la CLI claude
locale dans un thread, question par question, sous WRITE_LOCK au moment d'écrire (QUIZ_AUTOGRADE=0 pour la couper).

Préférences de l'interface (prefs.py) : GET / PUT /api/prefs, fichier <root>/.course-quiz/prefs.json.
"""
import argparse
import copy
import getpass
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import signal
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
ASSET_NAME = re.compile(r"[a-z0-9_-]+\.(?:js|css)")   # /assets/<nom> : liste blanche, jamais autre chose que .js / .css
KATEX_CANDIDATES = [os.environ.get("QUIZ_KATEX_DIR"), str(ASSETS / "vendor" / "katex"),
                    "/usr/share/code/resources/app/node_modules/katex/dist"]
KATEX_CDN = "https://cdn.jsdelivr.net/npm/katex@0.16.22/dist/"
MIME = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff2": "font/woff2",
        ".woff": "font/woff", ".ttf": "font/ttf"}
MAX_BODY = 1_000_000
WRITE_LOCK = threading.Lock()
API_VERSION = 4
FEATURES = ["parts", "themes", "stats", "chat", "autograde", "prefs", "slides", "cheatsheet", "trash", "notes"]
API_MODULES = ("slides", "cheatsheet", "notes")
# Routes revendiquées par chaque module (segments après « api », « * » = n'importe quel segment, préfixe seulement) :
# sert à répondre 500 sur ces routes quand le module est cassé (on ne peut pas lui demander matches()). À tenir à jour
# avec les routes du module ; un module sans entrée ici n'est signalé que dans /api/ping et le journal. Une valeur est soit
# UN motif (tuple de chaînes : ("courses", "*", "notes")), soit PLUSIEURS (tuple de tuples, ex. slides : les routes d'un quiz
# et celles d'un cours).
API_MODULE_ROUTES = {
    "slides": (("quizzes", "*", "slides"), ("courses", "*", "slides")),
    "cheatsheet": ("courses", "*", "cheatsheet"),
    "notes": ("courses", "*", "notes"),
}
API_MODULE_DIR = Path(__file__).resolve().parent
SEGMENT = re.compile(r"[A-Za-z0-9_.:-]{1,120}")
PART_WORDS = set(ql.PART_ALIASES) | ql.ALL_PART_WORDS


def is_shell(parts):
    """Chemins servis par la coquille SPA (app.html) ; la query string (?retake, ?from=…) est ignorée.
    /c/<slug>/themes et l'ancien /c/<slug>/thematiques sont tous deux servis, ainsi que /c/<slug>/cheatsheet
    (exactement trois segments)."""
    if not parts:
        return True
    if parts[0] in ("q", "a") and len(parts) == 2:
        return True
    if parts[0] == "q" and len(parts) == 3 and parts[2] in PART_WORDS:
        return True
    if parts[0] == "c" and 2 <= len(parts) <= 4 and all(SEGMENT.fullmatch(p) for p in parts[1:]):
        return len(parts) == 2 or parts[2] in ("themes", "thematiques") or (len(parts) == 3 and parts[2] == "cheatsheet")
    return False


# --------------------------------------------------------------------------- modules d'API

_MODULES = {}
_BROKEN = {}                                 # nom → (signature du fichier, message) : modules dont l'import a échoué
_MODULES_LOCK = threading.Lock()


class ApiModuleError(Exception):
    """Route revendiquée par un module d'API cassé (import raté, matches() défaillant) : réponse 500."""


def reset_api_modules():
    """Vide le cache des modules d'API (tests : API_MODULES / API_MODULE_DIR modifiés)."""
    _MODULES.clear()
    _BROKEN.clear()


def broken_modules():
    """{nom: message} des modules d'API dont le dernier import a échoué (vide si tout va bien)."""
    return {name: message for name, (_, message) in dict(_BROKEN).items()}


def _module_signature(name):
    """(mtime_ns, taille) de scripts/<name>.py : un module cassé n'est ré-importé que si son fichier a changé."""
    try:
        st = (API_MODULE_DIR / f"{name}.py").stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def load_api_module(name):
    """Module d'API <name> (scripts/<name>.py), importé à la demande ; None s'il n'existe pas encore.

    Seul « le fichier du module est absent » est toléré silencieusement. Une ImportError levée PAR le module
    (dépendance manquante, erreur de syntaxe…) ou un protocole non respecté remonte telle quelle la première fois et est
    rangée dans _BROKEN avec la signature du fichier ; ensuite ApiModuleError(message) est levée sans ré-importer tant
    que le fichier ne change pas (le corriger suffit, sans redémarrer ; pour une dépendance installée après coup,
    toucher le fichier). api_module_for() contient ces échecs. Un module déjà dans sys.modules (tests) est repris tel
    quel."""
    if name in _MODULES:
        return _MODULES[name]
    with _MODULES_LOCK:                      # deux premières requêtes simultanées : un seul import
        if name in _MODULES:
            return _MODULES[name]
        mod = sys.modules.get(name)
        ours = mod is None                   # importé ici (donc à retirer de sys.modules en cas d'échec)
        signature = None
        try:
            if ours:
                spec = importlib.machinery.PathFinder.find_spec(name, [str(API_MODULE_DIR)])
                if spec is None:
                    _BROKEN.pop(name, None)
                    return None              # pas encore écrit : pas de mise en cache non plus (il peut apparaître)
                signature = _module_signature(name)
                failed = _BROKEN.get(name)
                if failed and failed[0] == signature:
                    raise ApiModuleError(failed[1])
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
            for fn in ("matches", "handle"):
                if not callable(getattr(mod, fn, None)):
                    raise TypeError(f"le module d'API « {name} » doit définir {fn}()")
        except ApiModuleError:
            raise
        except BaseException as exc:
            if ours:
                sys.modules.pop(name, None)
            if isinstance(exc, Exception):
                _BROKEN[name] = (signature or _module_signature(name), f"{type(exc).__name__}: {exc}")
            raise
        _BROKEN.pop(name, None)
        _MODULES[name] = mod
        return mod


def route_patterns(name):
    """Motifs de routes que le module <name> déclare dans API_MODULE_ROUTES : liste de tuples (vide s'il n'en déclare aucun).
    La valeur est un motif (("courses", "*", "notes")) ou plusieurs ((("quizzes", "*", "slides"), ("courses", "*", "slides")))."""
    declared = API_MODULE_ROUTES.get(name)
    if not declared:
        return []
    return [tuple(declared)] if all(isinstance(p, str) for p in declared) else [tuple(p) for p in declared]


def route_claimed(name, rest):
    """Le module <name> déclare-t-il la route `rest` (segments après « api ») dans API_MODULE_ROUTES ? Un seul motif suffit."""
    return any(pattern and len(rest) >= len(pattern) and all(p in ("*", r) for p, r in zip(pattern, rest))
               for pattern in route_patterns(name))


def api_module_for(method, rest, log=None):
    """Premier module d'API (dans l'ordre d'API_MODULES) dont matches(method, rest) est vrai, sinon None.

    Un module défaillant (import raté, protocole non respecté, matches() qui lève) est mis de côté : l'échec est noté
    (_BROKEN pour l'import, `log(message)` à la première fois) et les autres modules comme les routes intégrées
    continuent de répondre. Seule une route que ce module revendique (API_MODULE_ROUTES) lève ApiModuleError, soit un
    500 explicite."""
    for name in API_MODULES:
        problem = None
        try:
            mod = load_api_module(name)
            if mod is not None and mod.matches(method, rest):
                return mod
        except Exception as exc:  # noqa: BLE001 — un défaut du module reste contenu dans ce module
            problem = str(exc) if isinstance(exc, ApiModuleError) else f"{type(exc).__name__}: {exc}"
            if log and not isinstance(exc, ApiModuleError):      # ApiModuleError = échec déjà signalé, retenu en cache
                log(f"module d'API « {name} » défaillant ({problem}) : mis de côté")
        if problem and route_claimed(name, rest):
            raise ApiModuleError(f"module d'API « {name} » indisponible ({problem})")
    return None


RANGE_CAP = 10 ** 18          # au-delà, un nombre d'un en-tête Range vaut « plus que n'importe quel fichier »


def _range_number(digits):
    """Chiffres d'un en-tête Range → entier, borné à RANGE_CAP. Le texte n'est jamais converti en entier s'il est démesuré :
    int() refuse plus de 4300 chiffres (ValueError, donc un 500) alors qu'un en-tête fait jusqu'à 64 Ko. Les zéros de tête
    ne comptent pas : « 000…0003 » vaut 3."""
    digits = digits.lstrip("0")
    return int(digits) if 0 < len(digits) <= 18 else (RANGE_CAP if digits else 0)


def parse_range(header, size):
    """En-tête Range (une seule plage « bytes=a-b », « bytes=a- » ou « bytes=-n ») → (début, fin incluse),
    None si absent ou ignoré (syntaxe invalide, plusieurs plages : on sert alors tout le fichier), ou "unsatisfiable".
    Un nombre de plus de 18 chiffres est borné (début → 416, fin ou longueur → tout le fichier), jamais une erreur."""
    m = re.fullmatch(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*", header or "")
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if not m.group(1):                                   # derniers n octets
        n = _range_number(m.group(2))
        if n == 0 or size == 0:
            return "unsatisfiable"
        return max(0, size - n), size - 1
    start = _range_number(m.group(1))
    end = _range_number(m.group(2)) if m.group(2) else size - 1
    if start >= size:
        return "unsatisfiable"
    if m.group(2) and end < start:
        return None                                      # plage invalide : ignorée (RFC 9110)
    return start, min(end, size - 1)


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
        out = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        for k, v in (headers or {}).items():          # un en-tête passé en paramètre remplace celui par défaut
            for known in [d for d in out if d.lower() == k.lower()]:
                del out[known]
            out[k] = v
        for k, v in out.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_bytes(self, status, body, ctype, headers=None):
        """Réponse binaire (PNG, PDF…) : comme send, avec Accept-Ranges ; Cache-Control: no-store sauf si `headers`
        en donne un (ex. {"Cache-Control": "private, max-age=3600"}). Statuts attendus : 200, 206 ou 416 (voir
        send_ranged, qui lit l'en-tête Range et choisit le statut)."""
        return self.send(status, bytes(body), ctype, {"Accept-Ranges": "bytes", **(headers or {})})

    def send_ranged(self, body, ctype, headers=None):
        """Sert `body` en tenant compte de l'en-tête Range de la requête : 200 (sans Range ou Range ignoré),
        206 + Content-Range (une plage), 416 + « Content-Range: bytes */<taille> » (plage hors du fichier)."""
        size = len(body)
        wanted = parse_range(self.headers.get("Range"), size)
        if wanted is None:
            return self.send_bytes(HTTPStatus.OK, body, ctype, headers)
        if wanted == "unsatisfiable":
            return self.send_bytes(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, b"", ctype,
                                   {**(headers or {}), "Content-Range": f"bytes */{size}"})
        start, end = wanted
        return self.send_bytes(HTTPStatus.PARTIAL_CONTENT, body[start:end + 1], ctype,
                               {**(headers or {}), "Content-Range": f"bytes {start}-{end}/{size}"})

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
            message = "internal error: the module sent no response"
        except Exception as exc:  # noqa: BLE001 — un module défaillant ne doit pas tuer la requête
            message = f"internal error: {type(exc).__name__}: {exc}"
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
            self.error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type application/json required")
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large")
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8") or "null")
        except (ValueError, RecursionError):
            # ValueError couvre JSONDecodeError, UnicodeDecodeError et l'entier de plus de 4300 chiffres ; RecursionError,
            # une imbrication de dizaines de milliers de niveaux (le corps reste sous MAX_BODY) : 400 et non connexion coupée
            self.error(HTTPStatus.BAD_REQUEST, "invalid JSON")
            return None
        if not isinstance(data, dict):
            self.error(HTTPStatus.BAD_REQUEST, "JSON object expected")
            return None
        return data

    def path_parts(self):
        return [unquote(p) for p in urlsplit(self.path).path.split("/") if p]

    # -- modules d'API
    def body_problem(self, mod, method):
        """(statut, message) si la requête ne peut pas être confiée au module, sinon None. Le corps n'est PAS lu ici.

        Corps ≤ MAX_BODY (413). Content-Type application/json (415) quand le module exige un corps, ou dès qu'un
        corps est annoncé (Content-Length > 0). Attribut facultatif du module BODY_REQUIRED : un booléen, ou une
        fonction (method, parts) -> bool pour décider route par route (ex. POST …/undo sans corps, POST …/add avec) ;
        défaut : vrai pour POST/PUT/PATCH, faux pour DELETE. Sans BODY_REQUIRED, une action sans corps doit
        envoyer {} (comme /api/chats/<id>/stop)."""
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large"
        required = getattr(mod, "BODY_REQUIRED", method != "DELETE")
        if callable(required):
            required = required(method, self.path_parts()[1:])
        required = bool(required)
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if (required or length > 0) and ctype != "application/json":
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type application/json required"
        return None

    def module_request(self, method):
        """Confie la requête à un module d'API si l'un d'eux la revendique ; True si une réponse a été donnée.

        Appelé après Host (et Origin hors GET). Segments suspects (caractère de contrôle, « / » ou « \\ » issus d'un
        %2F, « . » ou « .. ») → 404 sans consulter les modules. Un module qui n'importe pas ou dont matches() plante
        est mis de côté (api_module_for) : 500 seulement sur les routes qu'il revendique (API_MODULE_ROUTES), signalé
        dans le journal et dans /api/ping (« broken_modules »)."""
        parts = self.path_parts()
        if not parts or parts[0] != "api":
            return False
        rest = parts[1:]
        if any(not p.isprintable() or "/" in p or "\\" in p or p in (".", "..") for p in rest):
            self.error(HTTPStatus.NOT_FOUND, "not found")
            return True
        try:
            mod = api_module_for(method, rest, lambda message: self.log_message("%s", message))
        except ApiModuleError as exc:       # route d'un module cassé : les autres modules et routes ne sont pas touchés
            message = f"internal error: {exc}"
            self.log_message("%s", message)
            self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message)
            return True
        if mod is None:
            return False
        if method != "GET":
            problem = self.body_problem(mod, method)
            if problem:
                self.error(*problem)
                return True
        self.delegate(mod.handle, self, method, rest)
        return True

    # -- routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host not allowed")
        parts = self.path_parts()
        try:
            if is_shell(parts):
                return self.send(HTTPStatus.OK, (ASSETS / "app.html").read_bytes(), "text/html; charset=utf-8")
            location = dashboard_redirect(parts)
            if location:
                return self.send(HTTPStatus.FOUND, b"", "text/plain; charset=utf-8", {"Location": location})
            if (parts[0] == "assets" and len(parts) == 2 and ASSET_NAME.fullmatch(parts[1])
                    and unquote(urlsplit(self.path).path) == f"/assets/{parts[1]}"):   # ni « / » final ni « // »
                return self.asset(parts[1])
            if parts[0] == "vendor" and len(parts) >= 3 and parts[1] == "katex":
                return self.katex("/".join(parts[2:]))
            if parts[0] == "api":
                if self.module_request("GET"):
                    return None
                return self.api_get(parts[1:])
        except OSError as exc:
            return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
        return self.error(HTTPStatus.NOT_FOUND, "not found")

    def asset(self, name):
        """/assets/<nom>.js|css : tout fichier existant de assets/ dont le nom passe ASSET_NAME (liste blanche)."""
        target = ASSETS / name
        if not target.is_file() or not target.resolve().is_relative_to(ASSETS.resolve()):
            return self.error(HTTPStatus.NOT_FOUND, "not found")
        return self.send(HTTPStatus.OK, target.read_bytes(), MIME[target.suffix])

    def katex(self, rel):
        if not re.fullmatch(r"[A-Za-z0-9_./-]+", rel) or ".." in rel.split("/"):
            return self.error(HTTPStatus.NOT_FOUND, "not found")
        base = katex_dir()
        if base is None:
            return self.send(HTTPStatus.FOUND, b"", "text/plain", {"Location": KATEX_CDN + rel})
        target = (base / rel).resolve()
        if not target.is_relative_to(base) or not target.is_file() or target.suffix not in MIME:
            return self.error(HTTPStatus.NOT_FOUND, "not found")
        return self.send(HTTPStatus.OK, target.read_bytes(), MIME[target.suffix])

    def api_get(self, parts):
        if parts == ["ping"]:
            info = {"app": APP, "schema": ql.SCHEMA_VERSION, "root": str(self.root), "api": API_VERSION,
                    "features": FEATURES, "chat_caps": ["scope", "edit"], "user": display_name()}
            broken = broken_modules()
            if broken:                                   # module d'API qui n'importe pas : {nom: message}
                info["broken_modules"] = broken
            return self.send(HTTPStatus.OK, info)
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
                return self.error(HTTPStatus.NOT_FOUND, "quiz not found")
            errors, _, _ = ql.validate(entry["quiz"], None, check_note=False)
            if errors:
                return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid quiz: " + "; ".join(errors[:5]))
            return self.send(HTTPStatus.OK, ql.student_view(entry["quiz"]))
        if len(parts) == 2 and parts[0] == "attempts":
            found = ql.find_attempt(self.root, parts[1])
            if not found:
                return self.error(HTTPStatus.NOT_FOUND, "attempt not found")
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
        return self.error(HTTPStatus.NOT_FOUND, "not found")

    def chats(self, method, rest):
        """/api/chats… : messages et stop → claude_local ; le reste → chat_store.

        Garanties avant délégation : Host/Origin vérifiés, segments sans caractère de contrôle (sinon 404),
        POST/PATCH en application/json (sinon 415, même pour /stop : envoyer {}).
        """
        if not all(s.isprintable() for s in rest):
            return self.error(HTTPStatus.NOT_FOUND, "not found")
        if method != "GET" and self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self.error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type application/json required")
        if len(rest) == 2 and rest[1] in ("messages", "stop"):
            return self.delegate(claude_local.handle, self, method, rest)
        return self.delegate(chat_store.handle, self, method, rest)

    def do_POST(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host not allowed")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin not allowed")
        if self.module_request("POST"):
            return None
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
                return self.error(HTTPStatus.NOT_FOUND, "quiz not found")
            quiz = entry["quiz"]
            errors, _, _ = ql.validate(quiz, None, check_note=False)
            if errors:
                return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid quiz")
            started = data.get("started_at") if isinstance(data.get("started_at"), str) else None
            with WRITE_LOCK:
                # Le quiz a été retrouvé hors verrou : un DELETE (corbeille) a pu déplacer son dossier entre-temps. Sans ce
                # contrôle, la tentative recréait quizzes/<label>/attempts/ sans quiz.json (orpheline, invisible) en répondant 201.
                # new_attempt relit quiz.json (empreinte) : il est dans le verrou, lui aussi.
                if not Path(entry["path"]).is_file():
                    return self.error(HTTPStatus.NOT_FOUND, "quiz not found")
                try:
                    attempt = ql.new_attempt(quiz, entry["path"], data.get("answers"), started, parts=keys, hints=data.get("hints"),
                                             active_s=data.get("active_s"))     # temps actif (s) mesuré par la page ; invalide → ignoré
                    path, attempt_id = ql.create_attempt_file(entry["dir"], quiz["id"], attempt)
                except FileNotFoundError:
                    return self.error(HTTPStatus.NOT_FOUND, "quiz not found")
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
        return self.error(HTTPStatus.NOT_FOUND, "not found")

    def start_review(self, attempt_id):
        """POST /api/attempts/<id>/review {} : (re)lance la correction des réponses rédigées par Claude → 202."""
        if self.read_json() is None:
            return None
        found = ql.find_attempt(self.root, attempt_id)
        if not found:
            return self.error(HTTPStatus.NOT_FOUND, "attempt not found")
        entry, path = found
        try:
            attempt = ql.load_json(path)
        except FileNotFoundError:                    # quiz déplacé à la corbeille depuis find_attempt
            return self.error(HTTPStatus.NOT_FOUND, "attempt not found")
        except (OSError, ValueError) as exc:
            return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"unreadable attempt: {exc}")
        if autograde.GRADER.active(attempt_id):
            return self.error(HTTPStatus.CONFLICT, "Claude is already grading this attempt")
        if attempt.get("claude_review"):
            # apply_review remplacerait toute la couche claude (y compris les override_auto d'une correction manuelle)
            return self.error(HTTPStatus.CONFLICT, "Claude has already reviewed this attempt; for a new review, "
                                                   f"ask Claude Code: \"grade my quiz {attempt_id}\"")
        if not autograde.needs_grading(entry["quiz"], attempt):
            return self.error(HTTPStatus.UNPROCESSABLE_ENTITY, "no written answer left to grade in this attempt")
        try:
            job = autograde.GRADER.start(self.root, attempt_id, WRITE_LOCK)
        except autograde.Busy as exc:
            return self.error(HTTPStatus.CONFLICT, str(exc))
        return self.send(HTTPStatus.ACCEPTED, {"autograde": job})

    def do_PATCH(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host not allowed")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin not allowed")
        if self.module_request("PATCH"):
            return None
        parts = self.path_parts()
        if len(parts) >= 2 and parts[0] == "api" and parts[1] == "chats":
            return self.chats("PATCH", parts[2:])
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "attempts" and parts[3] == "self":
            data = self.read_json()
            if data is None:
                return
            found = ql.find_attempt(self.root, parts[2])
            if not found:
                return self.error(HTTPStatus.NOT_FOUND, "attempt not found")
            entry, path = found
            with WRITE_LOCK:
                try:
                    attempt = ql.load_json(path)
                except FileNotFoundError:            # quiz déplacé à la corbeille depuis find_attempt (hors verrou)
                    return self.error(HTTPStatus.NOT_FOUND, "attempt not found")
                try:
                    ql.apply_self(entry["quiz"], attempt, data.get("grades"))
                except ValueError as exc:
                    return self.error(HTTPStatus.BAD_REQUEST, str(exc))
                ql.write_json_atomic(path, attempt)
            return self.send(HTTPStatus.OK, {"attempt": attempt})
        return self.error(HTTPStatus.NOT_FOUND, "not found")

    def do_PUT(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host not allowed")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin not allowed")
        if self.module_request("PUT"):
            return None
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
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"preferences not saved: {exc}")
            return self.send(HTTPStatus.OK, {"archived": archived})
        return self.error(HTTPStatus.METHOD_NOT_ALLOWED, "method not supported")

    def do_DELETE(self):
        if not self.host_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Host not allowed")
        if not self.origin_ok():
            return self.error(HTTPStatus.FORBIDDEN, "Origin not allowed")
        if self.module_request("DELETE"):
            return None
        parts = self.path_parts()
        if parts and parts[0] == "api":
            return self.api_delete(parts[1:])
        return self.error(HTTPStatus.METHOD_NOT_ALLOWED, "method not supported")

    def api_delete(self, parts):
        """DELETE /api/… intégré (Host et Origin déjà vérifiés ; `parts` après « api »).

        DELETE /api/quizzes/<id> : déplace le dossier du quiz dans <cours>/quizzes/.trash/ (jamais supprimé, voir
        ql.trash_quiz) → 200 {quiz_id, trashed_to, attempts} ; 404 quiz inconnu ; 409 correction automatique en cours
        sur une de ses tentatives ; 409 aussi si le dossier du quiz est un lien symbolique ou sort de la racine, ou si
        plusieurs dossiers portent le même id (rien n'est créé ni déplacé) ; 500 si le déplacement échoue (message sans
        errno ni chemin, le détail va au journal). Corps ignoré. 405 sur les ressources fixes qui existent en lecture ou en écriture
        (prefs, ping, index, stats), 404 ailleurs."""
        if len(parts) == 2 and parts[0] == "quizzes":
            try:
                with WRITE_LOCK:
                    res = ql.trash_quiz(self.root, parts[1], busy=autograde.GRADER.active)
            except ql.QuizNotFound:
                return self.error(HTTPStatus.NOT_FOUND, "quiz not found")
            except ql.QuizBusy:
                return self.error(HTTPStatus.CONFLICT, "Claude is still grading an attempt of this quiz: try again when it is done")
            except ql.QuizAmbiguous:
                # Messages d'interface en anglais, sans chemin absolu (le détail français reste dans la bibliothèque) ; l'interface
                # y ajoute déjà « Couldn't move the quiz to the trash: » : le message ne répète pas ce début.
                return self.error(HTTPStatus.CONFLICT, "two folders declare the same quiz id, so it is not clear which one to move: "
                                  "rename or remove one by hand")
            except ql.QuizRefused:
                return self.error(HTTPStatus.CONFLICT, "its folder is a symbolic link or lies outside the data root, "
                                  "or its trash folder is unusable: it is left untouched (move or remove it by hand)")
            except (OSError, ValueError) as exc:
                # errno et chemins restent dans le journal du serveur, pas dans la réponse
                self.log_message("quiz %s not moved to trash: %s", parts[1], exc)
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, "the folder could not be moved (disk, permissions or a file in use): "
                                  "nothing was changed")
            return self.send(HTTPStatus.OK, res)
        if parts and parts[0] in ("prefs", "ping", "index", "stats"):
            return self.error(HTTPStatus.METHOD_NOT_ALLOWED, "method not supported")
        return self.error(HTTPStatus.NOT_FOUND, "not found")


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


def exit_on_signals():
    """SIGTERM (bin/stop-quizz) et SIGHUP (terminal fermé) arrêtent le serveur comme Ctrl+C : en levant SystemExit dans le thread
    principal, pour que les hooks atexit s'exécutent. Python meurt sans eux sur un signal non géré, et les `claude` lancés par la
    cheat sheet, la correction automatique et le chat (start_new_session=True : Ctrl+C ne les atteint pas) restaient alors, orphelins,
    sans délai d'expiration. Un SIGHUP laissé ignoré par `nohup` le reste (le serveur lancé pour survivre au terminal survit).
    Sans effet hors du thread principal (signal.signal y est impossible : tests qui appellent main())."""
    if threading.current_thread() is not threading.main_thread():
        return

    def stop(signum, frame):
        for name in ("SIGTERM", "SIGHUP"):                  # un second signal ne doit pas interrompre le nettoyage en cours
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
        raise SystemExit(0)

    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)                   # pas de SIGHUP sous Windows
        if sig is not None and not (name == "SIGHUP" and signal.getsignal(sig) == signal.SIG_IGN):
            signal.signal(sig, stop)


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
                print("⚠ une ancienne version du serveur tourne (interface d'avant : sans page de cours, thématiques, "
                      "archivage, cheat sheet, slides ni corbeille) : pkill -f course-quiz/scripts/serve.py puis relance")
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
    exit_on_signals()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
