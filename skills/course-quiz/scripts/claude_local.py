"""Exécution locale de Claude Code (CLI `claude`) pour le chat tuteur du skill course-quiz.

Python standard uniquement. Aucun shell : `claude` est lancé par Popen avec une liste d'arguments.

Contrat :
- Le chat tourne en **lecture seule** (`--tools=Read,Glob,Grep`), modèle DEFAULT_MODEL ($QUIZ_CHAT_MODEL,
  défaut "sonnet"), dans chat_store.chat_cwd(root) ; un seul tour actif par chat (RUNNER.busy),
  au plus MAX_PROCS tours simultanés.
- Routes servies par `handle` (serve.py a déjà vérifié Host, Origin, segments sans caractère de contrôle,
  et Content-Type application/json pour POST/PATCH, sinon 415) :
    POST /api/chats/<id>/messages {text, page?} → flux NDJSON (h.start_stream + h.stream_line)
    POST /api/chats/<id>/stop                   → {stopped: bool}
    GET  /api/claude/status                     → status()
- Événements NDJSON du flux de messages (un objet JSON par ligne) :
    {"type": "start", "chat_id", "session_id", "model"}
    {"type": "delta", "text"}
    {"type": "tool", "name", "detail"}
    {"type": "done", "text", "cost_usd", "duration_ms", "turns", "persisted"}
    {"type": "error", "code", "message"}   code ∈ stopped | claude_failed | timeout (internal vient de serve.py)

Périmètre de lecture (vérifié sur la vraie CLI, cf. SKILL.md) :
- pas de `--allowedTools` : avec `--permission-mode=dontAsk`, Claude ne lit que le cwd et les `--add-dir`,
  et refuse automatiquement ailleurs — une liste d'autorisations nue ouvrirait au contraire tout le disque ;
- `--strict-mcp-config` est obligatoire : sans lui l'enfant hérite des connecteurs MCP du compte
  (Gmail, Drive…), qui ne sont pas en lecture seule ;
- mode tuteur : `--add-dir` sur la racine EPFL et le vault ; mode indice : le vault seulement, plus des
  règles de refus sur la clé (quiz.json, correction.md, attempts/, chats.json). Seules les formes
  `Read(//<chemin absolu sans le premier />/**/x)` bloquent réellement, et un refus l'emporte sur une autorisation.
- Ids de chat : chat_store.CHAT_ID_RE (fullmatch). Import de chat_store par le module, attributs lus à l'appel
  (chat_store importe claude_local dans `_busy` : l'import circulaire ne doit jamais être résolu au chargement).
"""
import atexit
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402
import chat_store  # noqa: E402


def _num(name, default, cast=float):
    """Valeur numérique > 0 d'une variable d'environnement, sinon default."""
    try:
        value = cast(os.environ.get(name))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


DEFAULT_MODEL = os.environ.get("QUIZ_CHAT_MODEL", "sonnet")
TIMEOUT = _num("QUIZ_CHAT_TIMEOUT", 600.0)          # délai maximal d'un tour, en secondes
MAX_PROCS = _num("QUIZ_CHAT_MAX_PROCS", 2, int)     # tours simultanés, tous chats confondus
MAX_TURNS = _num("QUIZ_CHAT_MAX_TURNS", 12, int)    # --max-turns de la CLI
EFFORT = (os.environ.get("QUIZ_CHAT_EFFORT") or "").strip()
MAX_TEXT = chat_store.MAX_TEXT                      # même limite que prepare_turn (au-delà : 413, pas 400)
MAX_TITLE = 120
KILL_GRACE = 3.0                                    # SIGTERM → SIGKILL
WAIT_GRACE = 10.0                                   # attente de la fin du processus après la fin du flux
EXIT_GRACE = 0.5                                    # SIGTERM → SIGKILL à la sortie du serveur (atexit)
VERSION_TIMEOUT = 10.0
STDERR_LINES = 40
# Le détail d'un outil est rejoué à l'identique depuis le transcript par chat_store._tool_detail :
# mêmes clés et même troncature, sinon la ligne change entre le direct et le rechargement.
DETAIL_MAX = 300
TOOL_DETAIL_KEYS = chat_store.TOOL_DETAIL_KEYS
KEEP_CLAUDE_VARS = ("CLAUDE_CONFIG_DIR",)           # les autres CLAUDE* feraient croire à une session parente
DROP_VARS = ("CLAUDECODE", "AI_AGENT")
UNAVAILABLE = ("the \"claude\" CLI was not found on this machine "
               "(install Claude Code, or point $QUIZ_CLAUDE_BIN to the binary)")
BUSY_MSG = "a turn is already in progress in this conversation"
CAPACITY_MSG = "too many replies in progress: try again in a moment"
STOPPED_MSG = "reply stopped at your request"


class Busy(RuntimeError):
    """Un tour est déjà en cours pour ce chat (→ 409)."""


class Capacity(RuntimeError):
    """Trop de tours simultanés (→ 429)."""


# --------------------------------------------------------------------------- utilitaires

def _one_line(s, limit) -> str:
    """Texte sur une ligne (espaces compactés, sans caractère de contrôle), tronqué avec « … »."""
    s = re.sub(r"\s+", " ", str(s))
    s = "".join(c for c in s if c.isprintable()).strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _warn(msg):
    if not os.environ.get("QUIZ_QUIET"):
        sys.stderr.write(f"course-quiz chat : {msg}\n")


def _abs(path) -> str:
    """Chemin absolu résolu (sans jamais lever)."""
    try:
        return str(Path(path).expanduser().resolve())
    except (OSError, ValueError, RuntimeError):
        return str(path)


def _err(code, message) -> dict:
    return {"type": "error", "code": code, "message": message}


def _node_key(path):
    """Clé de tri d'un ~/.nvm/versions/node/v20.11.1/bin/claude : (20, 11, 1)."""
    name = Path(path).parent.parent.name.lstrip("v")
    return tuple(int(p) if p.isdigit() else 0 for p in name.split("."))


def _executable(path) -> bool:
    """Fichier (et pas dossier : un dossier aussi est « X_OK ») exécutable."""
    try:
        return os.access(path, os.X_OK) and Path(path).is_file()
    except (OSError, ValueError):
        return False


def find_claude() -> str | None:
    """Chemin de l'exécutable claude : $QUIZ_CLAUDE_BIN, PATH, nvm (le plus récent), ~/.local/bin, ~/.claude/local."""
    env = os.environ.get("QUIZ_CLAUDE_BIN")
    if env:
        return env if _executable(env) else None
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    try:
        nvm = sorted(home.glob(".nvm/versions/node/*/bin/claude"), key=_node_key, reverse=True)
    except (OSError, ValueError):
        nvm = []
    for cand in nvm + [home / ".local" / "bin" / "claude", home / ".claude" / "local" / "claude"]:
        if _executable(cand):
            return str(cand)
    return None


def clean_env(base=None) -> dict:
    """Environnement du sous-processus claude.

    Copie de base (os.environ par défaut) sans les variables qui le feraient se croire lancé depuis une
    autre session Claude Code (CLAUDECODE, AI_AGENT, tous les CLAUDE* sauf CLAUDE_CONFIG_DIR), et avec
    CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 (sinon Sonnet parle de sa « mémoire persistante » et le coût triple).
    """
    env = dict(os.environ if base is None else base)
    for key in list(env):
        if key in DROP_VARS or (key.startswith("CLAUDE") and key not in KEEP_CLAUDE_VARS):
            env.pop(key, None)
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    return env


def _env_for(bin_path) -> dict:
    """clean_env() avec le dossier du binaire en tête de PATH (le lanceur claude appelle node à côté)."""
    env = clean_env()
    folder = str(Path(bin_path).resolve().parent)
    env["PATH"] = folder + os.pathsep + env.get("PATH", "") if env.get("PATH") else folder
    return env


def deny_rule(path, tail="") -> str:
    """Règle de refus Claude Code : seule la forme //<chemin absolu sans le premier /> bloque réellement."""
    return f"Read(//{_abs(path).lstrip('/')}{tail})"


def hint_deny_rules(root, cwd) -> list[str]:
    """Refus du mode indice : la clé des quiz, les corrections, les tentatives et l'index des chats."""
    return [deny_rule(root, "/**/quiz.json"), deny_rule(root, "/**/correction.md"),
            deny_rule(root, "/**/attempts/**"), deny_rule(cwd, "/chats.json")]


def scope_args(scope, hint, cwd) -> list[str]:
    """Chat lié à un cours : ses dossiers seulement. En mode indice, ni les quiz ni les tentatives : slides, notes et
    cheat sheet. Le dossier de travail (toujours lisible) garde des traces de tous les cours : refusées."""
    args, folders, files = [], [], list(scope["note_files"])
    if scope["dir"] is not None:
        if hint:
            quizzes = Path(scope["dir"]) / "quizzes"
            folders += [p for p in (quizzes / "slides", quizzes / "notes") if p.is_dir() and not p.is_symlink()]
            sheet = quizzes / "cheatsheet.md"
            if sheet.is_file() and not sheet.is_symlink():
                files.append(sheet)
        else:
            folders.append(scope["dir"])
    for folder in folders + list(scope["note_dirs"]):
        args.append(f"--add-dir={_abs(folder)}")
    args += [f"--allowedTools={deny_rule(f)}" for f in files]
    args += [f"--disallowedTools={deny_rule(cwd, tail)}" for tail in ("/chats.json", "/prefs.json", "/backups/**", "/slides-cache/**")]
    return args


def build_command(bin_path, turn: dict, model: str, root=None) -> list[str]:
    """Ligne de commande claude pour un tour préparé par chat_store.prepare_turn.

    Le prompt n'est JAMAIS un argument : il part sur stdin (cf. Runner.run). Premier message :
    --session-id / --name / --append-system-prompt ; messages suivants : --resume seul (la CLI conserve
    le titre et le prompt système de la session).
    """
    root_dir = Path(root) if root else ql.EPFL_ROOT
    hint = turn.get("mode") == "hint"
    cmd = [str(bin_path), "-p", "--output-format=stream-json", "--verbose", "--include-partial-messages",
           f"--model={model or DEFAULT_MODEL}", "--tools=Read,Glob,Grep", "--permission-mode=dontAsk",
           "--strict-mcp-config", "--disable-slash-commands", "--setting-sources=project", f"--max-turns={MAX_TURNS}"]
    if EFFORT:
        cmd.append(f"--effort={EFFORT}")
    scope = turn.get("scope")
    if scope is None:                                    # chat général (l'indice a toujours un périmètre)
        for folder in ([ql.VAULT] if hint else [root_dir, ql.VAULT]):
            cmd.append(f"--add-dir={_abs(folder)}")
    else:
        cmd += scope_args(scope, hint, turn.get("cwd") or ".")
    if hint:
        cmd += [f"--disallowedTools={rule}" for rule in hint_deny_rules(root_dir, turn.get("cwd") or ".")]
    if turn.get("first"):
        cmd.append(f"--session-id={turn['session_id']}")
        title = _one_line(turn.get("title") or "", MAX_TITLE)
        if title:
            cmd.append(f"--name={title}")
        if turn.get("system_prompt"):
            cmd.append(f"--append-system-prompt={turn['system_prompt']}")
    else:
        cmd.append(f"--resume={turn['session_id']}")
    return cmd


# --------------------------------------------------------------------------- lecture du flux stream-json

def _detail(inp) -> str:
    """Détail affichable d'un tool_use : chemin, motif, requête…"""
    if not isinstance(inp, dict):
        return ""
    for key in TOOL_DETAIL_KEYS:
        value = inp.get(key)
        if isinstance(value, str) and value.strip():
            return _one_line(value, DETAIL_MAX)
    return ""


def parse_event(obj, seen) -> list[dict]:
    """Événements du contrat portés par un objet du flux stream-json (hors `result`).

    - delta : uniquement content_block_delta/text_delta (thinking_delta, signature_delta,
      input_json_delta sont ignorés) ;
    - tool : blocs tool_use des événements `assistant`, dédupliqués par id de bloc.
    Le texte des événements `assistant` n'est jamais additionné : il a déjà été reçu en deltas.
    """
    out = []
    if not isinstance(obj, dict):
        return out
    kind = obj.get("type")
    if kind == "stream_event":
        event = obj.get("event") or {}
        if isinstance(event, dict) and event.get("type") == "content_block_delta":
            delta = event.get("delta") or {}
            text = delta.get("text") if isinstance(delta, dict) and delta.get("type") == "text_delta" else None
            if isinstance(text, str) and text:
                out.append({"type": "delta", "text": text})
    elif kind == "assistant":
        message = obj.get("message") or {}
        for block in (message.get("content") or []) if isinstance(message, dict) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            bid = block.get("id")
            if isinstance(bid, str):
                if bid in seen:
                    continue
                seen.add(bid)
            out.append({"type": "tool", "name": _one_line(block.get("name") or "tool", 60) or "tool",
                        "detail": _detail(block.get("input"))})
    return out


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _fail_message(result, rc, stderr_text) -> str:
    """Message lisible (en anglais, comme l'interface) pour l'erreur claude_failed."""
    if isinstance(result, dict):
        subtype = result.get("subtype")
        if subtype == "error_max_turns":
            return f"Claude stopped after too many steps (limit of {MAX_TURNS} turns)"
        detail = result.get("result") or result.get("error")
        errors = result.get("errors")
        if not detail and isinstance(errors, list) and errors:
            detail = errors[0]
        if not detail and isinstance(errors, str):
            detail = errors
        if detail:
            return _one_line(detail, 300)
        return f"Claude reported an error ({_one_line(subtype or 'unknown', 60)})"
    tail = _one_line(stderr_text, 300)
    if rc:
        return f"the claude CLI exited (code {rc})" + (f": {tail}" if tail else "")
    return "unreadable reply from claude (no result)" + (f": {tail}" if tail else "")


# --------------------------------------------------------------------------- processus

def _kill(proc, grace=None):
    """SIGTERM sur le groupe du processus, puis SIGKILL s'il est encore là après KILL_GRACE."""
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (OSError, ValueError):
        return
    timer = threading.Timer(KILL_GRACE if grace is None else grace, _hard_kill, args=(proc,))
    timer.daemon = True
    timer.start()


def _hard_kill(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, ValueError):
        pass


def _wait(proc, timeout):
    """Code de sortie du processus, ou None s'il est toujours là après `timeout` (sans jamais lever)."""
    if proc is None:
        return 0
    try:
        return proc.wait(timeout=timeout)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None


def _feed(proc, prompt):
    """Écrit le prompt sur stdin puis ferme (dans un thread : un gros prompt dépasse le tampon du tube)."""
    try:
        proc.stdin.write(prompt)
        proc.stdin.flush()
    except (OSError, ValueError):  # processus déjà mort
        pass
    finally:
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass


def _drain(stream, out):
    """Vide stderr dans une liste bornée (dans un thread : sinon un stderr bavard remplit le tube et bloque claude)."""
    try:
        for line in stream:
            if len(out) < STDERR_LINES:
                out.append(line)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


class Runner:
    """Lance les tours de chat et suit les processus actifs par chat_id.

    Un « créneau » (slot) par tour : posé par `acquire` (409/429 avant même de préparer le tour),
    adopté par `run`, toujours libéré par le `finally` de `run` (y compris sur GeneratorExit).
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._slots = {}

    # -- créneaux
    @staticmethod
    def _slot():
        # cost_usd : coût du `result`, y compris en échec (l'événement error ne peut pas le porter,
        # ses champs sont figés par schema.md) — lu par _stream pour record_turn.
        return {"proc": None, "stop": False, "timeout": False, "started": False, "cost_usd": None}

    def acquire(self, chat_id) -> dict:
        """Réserve le créneau du chat. Busy si un tour y tourne déjà, Capacity si MAX_PROCS est atteint."""
        with self._lock:
            if chat_id in self._slots:
                raise Busy(BUSY_MSG)
            if len(self._slots) >= MAX_PROCS:
                raise Capacity(CAPACITY_MSG)
            slot = self._slot()
            self._slots[chat_id] = slot
            return slot

    def release(self, chat_id, slot=None):
        """Libère le créneau (sans effet s'il a déjà été repris par un autre tour)."""
        with self._lock:
            current = self._slots.get(chat_id)
            if current is not None and (slot is None or current is slot):
                del self._slots[chat_id]

    def _claim(self, chat_id) -> dict:
        """Créneau de `run` : adopte celui d'`acquire`, sinon en pose un (Busy / Capacity)."""
        with self._lock:
            slot = self._slots.get(chat_id)
            if slot is None:
                if len(self._slots) >= MAX_PROCS:
                    raise Capacity(CAPACITY_MSG)
                slot = self._slot()
                self._slots[chat_id] = slot
            elif slot["started"]:
                raise Busy(BUSY_MSG)
            slot["started"] = True
            return slot

    def busy(self, chat_id) -> bool:
        """Un tour est-il en cours pour ce chat ?"""
        with self._lock:
            return chat_id in self._slots

    def active(self) -> int:
        """Nombre de tours en cours, tous chats confondus."""
        with self._lock:
            return len(self._slots)

    def stop(self, chat_id) -> bool:
        """Interrompt le tour en cours du chat ; True si un tour était en cours."""
        with self._lock:
            slot = self._slots.get(chat_id)
            if slot is None:
                return False
            slot["stop"] = True
            proc = slot["proc"]
        _kill(proc)
        return True

    def shutdown(self):
        """Tue tous les processus restants (atexit).

        Nettoyage synchrone : pendant l'exécution des fonctions atexit, les threads daemon ne tournent
        plus, donc le SIGKILL de secours ne peut pas être confié à un threading.Timer.
        """
        with self._lock:
            procs = [slot["proc"] for slot in self._slots.values()]
        procs = [p for p in procs if p is not None and p.poll() is None]
        for proc in procs:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ValueError):
                pass
        for proc in procs:
            if _wait(proc, EXIT_GRACE) is None:
                _hard_kill(proc)
                _wait(proc, EXIT_GRACE)

    def _timed_out(self, slot, proc):
        with self._lock:
            slot["timeout"] = True
        _kill(proc)

    # -- exécution
    def run(self, turn, *, bin_path=None, model=None, root=None):
        """Exécute un tour et produit les événements du contrat : start, puis delta/tool, puis done ou error."""
        chat_id = turn["chat_id"]
        model = model or DEFAULT_MODEL
        slot = self._claim(chat_id)
        proc, timer, parts, seen, result, errs = None, None, [], set(), None, []
        drained = False  # le thread _drain a la charge de proc.stderr dès qu'il est lancé
        try:
            yield {"type": "start", "chat_id": chat_id, "session_id": turn["session_id"], "model": model}
            bin_path = bin_path or find_claude()
            if not bin_path:
                yield _err("claude_failed", UNAVAILABLE)
                return
            try:
                proc = subprocess.Popen(
                    build_command(bin_path, turn, model, root=root), cwd=turn["cwd"], env=_env_for(bin_path),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    start_new_session=True, text=True, encoding="utf-8", errors="replace", bufsize=1)
            except OSError as exc:
                yield _err("claude_failed", f"could not start claude: {exc}")
                return
            with self._lock:
                slot["proc"] = proc
                stop_asked = slot["stop"]
            if stop_asked:  # arrêt demandé entre acquire et Popen
                _kill(proc)
            threading.Thread(target=_feed, args=(proc, turn["prompt"]), daemon=True).start()
            threading.Thread(target=_drain, args=(proc.stderr, errs), daemon=True).start()
            drained = True
            timer = threading.Timer(TIMEOUT, self._timed_out, args=(slot, proc))
            timer.daemon = True
            timer.start()

            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue  # ligne de bruit : l'absence de `result` fera foi à la fin
                if isinstance(obj, dict) and obj.get("type") == "result":
                    result = obj
                    slot["cost_usd"] = _number(obj.get("total_cost_usd"))  # facturé même si le tour échoue
                    continue
                for event in parse_event(obj, seen):
                    if event["type"] == "delta":
                        parts.append(event["text"])
                    yield event

            rc = self._reap(proc)
            with self._lock:
                stopped, timed_out = slot["stop"], slot["timeout"]
            persisted = _persisted(turn)
            success = isinstance(result, dict) and result.get("subtype") == "success" and not result.get("is_error")
            if timed_out:
                yield _err("timeout", f"Claude did not reply within {int(TIMEOUT)} s")
            elif stopped:
                yield _err("stopped", STOPPED_MSG)
            elif success:
                text = result.get("result")
                yield {"type": "done", "text": text if isinstance(text, str) else "".join(parts),
                       "cost_usd": _number(result.get("total_cost_usd")), "duration_ms": _number(result.get("duration_ms")),
                       "turns": _number(result.get("num_turns")), "persisted": persisted}
            else:
                yield _err("claude_failed", _fail_message(result, rc, "".join(errs)))
        finally:
            if timer is not None:
                timer.cancel()
            _kill(proc, grace=0.5)   # abandon du générateur (client parti) : le processus ne survit pas au tour
            if proc is not None and proc.poll() is None:
                _wait(proc, KILL_GRACE)  # créneau libéré = session vraiment rendue (--resume suivant)
            _close(proc, stderr=not drained)
            self.release(chat_id, slot)

    @staticmethod
    def _reap(proc):
        """Code de sortie après la fin du flux ; le processus est tué s'il s'attarde."""
        rc = _wait(proc, WAIT_GRACE)
        if rc is None:
            _hard_kill(proc)
            rc = _wait(proc, WAIT_GRACE)
        return rc


def _close(proc, stderr=True):
    """Ferme les tubes du processus.

    stderr=False quand le thread _drain en a la charge : fermer un BufferedReader qu'un autre thread est
    en train de lire bloque, et devient un abandon fatal de l'interpréteur pendant sa finalisation ;
    _drain le referme lui-même dans son propre `finally`.
    """
    if proc is None:
        return
    for stream in (proc.stdout, proc.stdin, proc.stderr if stderr else None):
        try:
            if stream is not None and not stream.closed:
                stream.close()
        except (OSError, ValueError):
            pass


def _persisted(turn) -> bool:
    """Le transcript de la session existe-t-il sur disque ?"""
    try:
        return chat_store.transcript_path(turn["session_id"], turn["cwd"]) is not None
    except Exception as exc:  # noqa: BLE001 — l'état du transcript ne doit jamais casser un tour
        _warn(f"transcript illisible : {exc}")
        return False


RUNNER = Runner()
atexit.register(RUNNER.shutdown)


# --------------------------------------------------------------------------- statut

def _version(bin_path):
    """Premier mot de `claude --version` (« 2.1.270 (Claude Code) » → « 2.1.270 »), ou None.

    Même environnement que Runner.run (_env_for) : un `claude` qui n'est qu'un lanceur appelant un voisin
    par le PATH échouerait sinon, et le chat serait annoncé indisponible alors qu'il fonctionne.
    """
    try:
        done = subprocess.run([str(bin_path), "--version"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=VERSION_TIMEOUT, env=_env_for(bin_path),
                              stdin=subprocess.DEVNULL)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    words = (done.stdout or "").strip().split()
    return words[0] if words else None


def status() -> dict:
    """{"available", "bin", "version", "model", "max_procs"}."""
    bin_path = find_claude()
    version = _version(bin_path) if bin_path else None
    return {"available": bool(bin_path and version), "bin": bin_path, "version": version,
            "model": DEFAULT_MODEL, "max_procs": MAX_PROCS}


# --------------------------------------------------------------------------- HTTP

def _record(root, turn, reply_text, cost, code):
    """Journalise le tour dans chat_store (jamais bloquant : un échec d'écriture ne casse pas la réponse)."""
    try:
        chat_store.record_turn(root, turn["chat_id"], user_text=turn.get("prompt", ""), reply_text=reply_text,
                               persisted=_persisted(turn), cost_usd=cost, error=code)
    except Exception as exc:  # noqa: BLE001 — l'index n'est qu'un cache
        _warn(f"métadonnées non mises à jour : {exc}")


def _stream(h, turn, bin_path, slot):
    """Ouvre le flux NDJSON et le pousse jusqu'au bout (même si le client est parti : le tour va à son terme).

    Le créneau posé par `_messages` est rendu ici quoi qu'il arrive : `h.start_stream()` peut lever
    (en-têtes écrits sur une socket que le client a déjà coupée), et un générateur jamais démarré
    n'exécute ni son corps ni son `finally`, même sur `close()` — le `finally` de `Runner.run`
    ne libérerait alors jamais le créneau et le chat resterait « busy » à vie.
    """
    parts, reply, cost, code, alive = [], None, None, None, True
    gen = RUNNER.run(turn, bin_path=bin_path, root=h.root)
    try:
        h.start_stream()
        for event in gen:
            kind = event.get("type")
            if kind == "delta":
                parts.append(event.get("text") or "")
            elif kind == "done":
                text = event.get("text")
                if isinstance(text, str) and text.strip():
                    reply = text
                cost = event.get("cost_usd")
            elif kind == "error":
                code = event.get("code")
            if alive:
                alive = h.stream_line(event)
    except BaseException:
        code = code or "internal"
        raise
    finally:
        gen.close()
        RUNNER.release(turn["chat_id"], slot)        # sans effet si `run` l'a déjà rendu (créneau identifié)
        if cost is None:
            cost = slot.get("cost_usd")             # tour échoué : la CLI a quand même facturé
        _record(h.root, turn, reply if reply is not None else "".join(parts), cost, code)


def _messages(h, chat_id):
    """POST /api/chats/<id>/messages : contrôles, réservation du créneau, puis flux."""
    data = h.read_json()
    if data is None:
        return None
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        return h.error(400, "empty message")
    if len(text) > MAX_TEXT:
        return h.error(413, f"message too long (at most {MAX_TEXT} characters)")
    bin_path = find_claude()
    if not bin_path:
        return h.error(503, UNAVAILABLE)
    try:
        slot = RUNNER.acquire(chat_id)
    except Busy as exc:
        return h.error(409, str(exc))
    except Capacity as exc:
        return h.error(429, str(exc))
    try:
        turn = chat_store.prepare_turn(h.root, chat_id, text, data.get("page"))
    except chat_store.NotFound as exc:
        RUNNER.release(chat_id, slot)
        return h.error(404, str(exc))
    except chat_store.Invalid as exc:
        RUNNER.release(chat_id, slot)
        return h.error(400, str(exc))
    except BaseException:
        RUNNER.release(chat_id, slot)
        raise
    return _stream(h, turn, bin_path, slot)


def handle(h, method, rest) -> None:
    """Routes messages / stop / status. h = Handler de serve.py ; rest = ["<id>", "messages"|"stop"] ou ["status"]."""
    if rest == ["status"]:
        if method != "GET":
            return h.error(405, "method not allowed")
        return h.send(200, status())
    if len(rest) != 2 or not isinstance(rest[0], str) or not chat_store.CHAT_ID_RE.fullmatch(rest[0]):
        return h.error(404, "chat not found")
    chat_id, action = rest
    if action not in ("messages", "stop"):
        return h.error(404, "not found")
    if method != "POST":
        return h.error(405, "method not allowed")
    if action == "stop":
        if h.read_json() is None:
            return None
        return h.send(200, {"stopped": RUNNER.stop(chat_id)})
    return _messages(h, chat_id)
