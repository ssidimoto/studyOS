"""Notes d'un cours : plusieurs notes Markdown à côté de la cheat sheet (stockage, révisions, ajout d'une puce, routes d'API).

Module d'API chargé à la demande par serve.py (protocole `matches(method, parts)` / `handle(h, method, parts)` ; `parts` =
segments APRÈS « api »). Python standard uniquement. Importe `quizlib`, jamais `serve` (serve.py tourne en `__main__` : une
seconde copie aurait ses propres verrous) ni `cheatsheet` en tête de fichier : un `cheatsheet.py` cassé ne doit pas empêcher
de lire et d'écrire les notes ordinaires (voir `cheat_module`). Les verrous de ce module sont les siens, par cours, jamais
tenus pendant un appel de Claude ni imbriqués avec ceux de la cheat sheet.

Stockage, dans <cours>/quizzes/notes/ (nom réservé : jamais un quiz, cf. quizlib.is_reserved_label) :
  index.json              {"version": 1, "pin_seq": n, "cheat": {"tags": [...]},
                           "notes": {"<id>": {title, tags, pinned, pin_at, created_at}}}  (écriture atomique, sous verrou)
  <id>.md                 le texte de la note : Markdown brut, sans en-tête YAML (lisible et éditable dans Obsidian)
  .trash/<id>-<ts>.md     notes supprimées (les 50 dernières), sans route de restauration
`id` = 10 caractères [a-z0-9] tirés par le serveur (jamais dérivés du titre) ; la cheat sheet a l'id fixe `cheat`. Un .md sans
entrée d'index est ignoré ; une entrée sans fichier est ignorée et disparaît à la prochaine écriture de l'index ; un index
illisible ou invalide vaut un index vide (jamais un 500) et est réécrit à la prochaine écriture.

La cheat sheet est présente dans toutes les listes (id `cheat`) : son texte, sa révision et son historique restent ceux de
cheatsheet.py (PUT l'y délègue : mêmes instantanés, même annulation) ; seuls ses tags vivent ici (index.json, clé `cheat`).

Routes (le cours vient du slug de l'URL, via quizlib.find_course : aucun chemin n'est construit depuis la requête) :
  GET    /api/courses/<slug>/notes                  → {notes: [Note…], count}  (cheat sheet d'abord, puis les épinglées par
                                                      pin_at décroissant, puis les autres par updated_at décroissant)
  POST   /api/courses/<slug>/notes                  {title?, markdown?, tags?} → 201 Note
  GET    /api/courses/<slug>/notes/<id>             → Note
  PUT    /api/courses/<slug>/notes/<id>             {markdown, revision} → Note ; 409 {error, …Note courante} si révision périmée
  PATCH  /api/courses/<slug>/notes/<id>             {title?, tags?, pinned?} → Note (métadonnées seulement : pas de révision)
  DELETE /api/courses/<slug>/notes/<id>             → {deleted, count} ; le fichier va dans .trash/
  POST   /api/courses/<slug>/notes/<id>/append      {text, label?} → {note, before: {markdown, revision}}
Note = {id, cheat, title, tags, pinned, pin_at, markdown, revision, created_at, updated_at} ; `revision` = 16 premiers hexa du
sha256 du texte UTF-8 (opaque pour le client ; une édition faite dans Obsidian la change d'elle-même) ; `updated_at` = date de
modification du fichier.
"""
import hashlib
import os
import re
import secrets
import sys
import threading
import unicodedata
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402

CHEAT_ID = "cheat"
CHEAT_TITLE = "Cheat sheet"
DEFAULT_TITLE = "Untitled note"
INDEX_VERSION = 1
TRASH_DIR = ".trash"
MAX_MARKDOWN_BYTES = 200_000     # taille du texte d'une note (UTF-8)
MAX_TITLE = 120
MAX_TAGS = 12                    # par note
MAX_TAG = 30                     # caractères d'un tag
MAX_NOTES = 500                  # notes ordinaires par cours (la cheat sheet n'en fait pas partie)
MAX_APPEND = 8000                # caractères de `text` pour /append
MAX_LABEL = 120
KEEP_TRASH = 50
TRASH_NAME = re.compile(r"^[a-z0-9]{10}-(\d{8}-\d{6})(?:-(\d+))?\.md$")
BULLET_LINE = re.compile(r"^\s*[-*+]\s")
NOTE_ID = ql.NOTE_ID


class Unsafe(Exception):
    """Un fichier des notes sort du dossier quizzes/ du cours (lien symbolique) : refusé (→ 500)."""


class BadRequest(Exception):
    """Requête refusée avec ce statut et ce message (anglais, court, minuscule)."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


# --------------------------------------------------------------------------- texte

BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")      # LRE RLE PDF LRO RLO · LRI RLI FSI PDI


def strip_unsafe(text) -> str:
    """`text` sans caractère de contrôle (sauf \\n et \\t), sans surrogate isolée (qui ne s'encode pas en UTF-8) et sans contrôle
    bidirectionnel explicite (U+202A–202E, U+2066–2069). Même règle que cheatsheet.strip_unsafe (recopiée : ce module ne doit pas
    dépendre de la cheat sheet ; tests/test_notes.py vérifie que les deux restent identiques)."""
    return "".join(c for c in str(text) if c in "\n\t" or (unicodedata.category(c) not in ("Cc", "Cs") and c not in BIDI_CONTROLS))


def clean_markdown(text) -> str:
    """Texte d'une note : fins de ligne \\n, caractères dangereux retirés (strip_unsafe). Rien d'autre n'est touché (espaces de fin
    de ligne compris : deux espaces sont un saut de ligne en Markdown, et annuler un ajout doit restituer la même révision)."""
    return strip_unsafe(str(text).replace("\r\n", "\n").replace("\r", "\n"))


def clean_title(raw) -> str:
    """Titre sur une seule ligne : contrôles retirés, blancs (retours à la ligne compris) ramenés à une espace, bords rognés."""
    return " ".join(strip_unsafe(raw).split())


def normalize_tag(raw) -> str:
    """Un tag, comme l'interface : bords rognés, `#` initiaux retirés, minuscules, blancs → `-`, tout sauf [a-z0-9-] retiré,
    `-` répétés réduits à un, `-` de bord retirés, 30 caractères au plus. Peut rendre une chaîne vide."""
    s = str(raw).strip().lstrip("#").lower()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^a-z0-9-]", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s[:MAX_TAG]


def normalize_tags(raw, strict=True) -> list:
    """Liste de tags normalisés, sans doublon (ordre gardé), vides retirés. `strict` (corps de requête) : ValueError si `raw` n'est
    pas une liste de chaînes ou si plus de MAX_TAGS tags restent ; sinon (index lu sur disque) : indulgent, tronqué à MAX_TAGS."""
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        if strict:
            raise ValueError("tags must be a list of strings")
        raw = [t for t in raw if isinstance(t, str)] if isinstance(raw, list) else []
    out = list(dict.fromkeys(t for t in (normalize_tag(t) for t in raw) if t))
    if len(out) > MAX_TAGS:
        if strict:
            raise ValueError(f"too many tags (max {MAX_TAGS})")
        out = out[:MAX_TAGS]
    return out


def revision_of(markdown) -> str:
    """Révision d'une note ordinaire : 16 premiers hexa du sha256 de son texte UTF-8."""
    return hashlib.sha256(str(markdown).encode("utf-8")).hexdigest()[:16]


def iso_from_ns(ns) -> str:
    """Date ISO locale avec décalage (comme cheatsheet._mtime_iso) d'un horodatage en nanosecondes."""
    return datetime.fromtimestamp(ns / 1e9).astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- stockage

_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def course_lock(course) -> threading.Lock:
    """Verrou de CE cours (lecture → comparaison → écriture de l'index et des notes). Propre à ce module, jamais tenu pendant
    un appel de Claude ni pendant un appel à cheatsheet.py (qui a le sien)."""
    key = str(course["dir"])
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def write_text_atomic(path, text):
    """Écrit `text` dans `path` par fichier temporaire + os.replace (le temporaire porte le pid et le thread)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _inside(course, path) -> Path:
    """`path` s'il reste dans le dossier quizzes/ du cours une fois les liens symboliques suivis, sinon Unsafe."""
    base = Path(course["quizzes_dir"]).resolve()
    try:
        real = Path(path).resolve()
    except (OSError, RuntimeError):
        raise Unsafe("note path can't be resolved") from None
    if not real.is_relative_to(base):
        raise Unsafe("note files must stay inside the course's quizzes folder")
    return Path(path)


def notes_dir(course) -> Path:
    return _inside(course, Path(course["quizzes_dir"]) / ql.NOTES_DIR)


def index_path(course) -> Path:
    return _inside(course, notes_dir(course) / ql.NOTES_INDEX)


def note_path(course, note_id) -> Path:
    """Chemin de <id>.md ; `note_id` a déjà passé NOTE_ID (jamais du texte de la requête non validé)."""
    return _inside(course, notes_dir(course) / f"{note_id}.md")


def trash_dir(course) -> Path:
    return _inside(course, notes_dir(course) / TRASH_DIR)


def _entry_from(raw) -> dict:
    """Entrée d'index normalisée à partir d'une entrée lue sur disque (indulgent : un champ invalide prend sa valeur par défaut)."""
    title = clean_title(raw.get("title")) if isinstance(raw.get("title"), str) else ""
    pin_at = raw.get("pin_at")
    pinned = raw.get("pinned") is True
    if isinstance(pin_at, bool) or not isinstance(pin_at, int) or pin_at < 0:
        pin_at = 0
    created = strip_unsafe(raw["created_at"]).strip()[:64] if isinstance(raw.get("created_at"), str) else ""
    return {"title": title[:MAX_TITLE].strip() or DEFAULT_TITLE, "tags": normalize_tags(raw.get("tags"), strict=False),
            "pinned": pinned, "pin_at": pin_at if pinned else None, "created_at": created or None}


def load_index(course) -> dict:
    """Index normalisé {version, pin_seq, cheat: {tags}, notes: {id: entrée}} (À APPELER SOUS course_lock). Ne contient que les
    notes dont le fichier existe ; un index absent, illisible ou invalide donne un index vide. Unsafe si le dossier des notes
    sort de quizzes/."""
    index_path(course)                                  # Unsafe si notes/ ou index.json sort de quizzes/ (lien symbolique)
    raw = ql.read_notes_index(course["quizzes_dir"])
    on_disk = ql.note_ids_on_disk(course["quizzes_dir"])
    notes = {nid: _entry_from(entry) for nid, entry in ql.notes_entries(raw).items() if nid in on_disk}
    seq = raw.get("pin_seq")
    seq = seq if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0 else 0
    cheat = raw.get("cheat")
    return {"version": INDEX_VERSION, "pin_seq": max([seq] + [e["pin_at"] for e in notes.values() if e["pinned"]]),
            "cheat": {"tags": normalize_tags(cheat.get("tags"), strict=False) if isinstance(cheat, dict) else []},
            "notes": notes}


def save_index(course, index):
    """Écrit l'index (atomique). À appeler sous course_lock."""
    ql.write_json_atomic(index_path(course), {
        "version": INDEX_VERSION, "pin_seq": index["pin_seq"], "cheat": {"tags": list(index["cheat"]["tags"])},
        "notes": {nid: {"title": e["title"], "tags": list(e["tags"]), "pinned": e["pinned"], "pin_at": e["pin_at"],
                        "created_at": e["created_at"]} for nid, e in index["notes"].items()}})


def read_note(course, note_id):
    """(texte, mtime_ns) de <id>.md, ou None si le fichier n'existe pas (ou vient de disparaître). Unsafe si hors de quizzes/."""
    path = note_path(course, note_id)
    try:
        mtime = path.stat().st_mtime_ns
        return path.read_text(encoding="utf-8", errors="replace"), mtime
    except (FileNotFoundError, NotADirectoryError):
        return None


def note_view(note_id, entry, markdown, mtime_ns) -> dict:
    """La Note renvoyée par toutes les routes, pour une note ordinaire."""
    updated = iso_from_ns(mtime_ns)
    return {"id": note_id, "cheat": False, "title": entry["title"], "tags": list(entry["tags"]), "pinned": entry["pinned"],
            "pin_at": entry["pin_at"], "markdown": markdown, "revision": revision_of(markdown),
            "created_at": entry["created_at"] or updated, "updated_at": updated}


def new_id(course, index) -> str:
    """Un id libre : ni dans l'index ni sur le disque (un fichier orphelin ne doit pas être repris)."""
    for _ in range(50):
        nid = secrets.token_hex(5)
        if nid not in index["notes"] and not note_path(course, nid).exists():
            return nid
    raise OSError("no free note id")


# --------------------------------------------------------------------------- cheat sheet (à la demande)

_CHEAT_API = ("course_lock", "load", "commit", "Stale", "Unsafe", "clean_sheet", "sheet_path", "MAX_SHEET_BYTES")


def cheat_module():
    """Le module cheatsheet, importé à la demande (jamais en tête de fichier), ou None s'il n'est pas utilisable : import qui
    échoue (erreur de syntaxe, dépendance manquante…) ou interface incomplète. Les notes ordinaires n'en dépendent pas.
    Même objet que celui de serve.load_api_module (sys.modules) : mêmes verrous, mêmes instantanés."""
    try:
        import cheatsheet  # noqa: PLC0415 — volontairement local, voir la docstring du module
    except Exception:  # noqa: BLE001 — n'importe quel défaut du module reste contenu ici
        return None
    return cheatsheet if all(hasattr(cheatsheet, name) for name in _CHEAT_API) else None


def _cheat_base(index) -> dict:
    return {"id": CHEAT_ID, "cheat": True, "title": CHEAT_TITLE, "tags": list(index["cheat"]["tags"]), "pinned": True, "pin_at": 0}


def _mtime_iso_or_none(path):
    try:
        return iso_from_ns(Path(path).stat().st_mtime_ns)
    except OSError:
        return None


def cheat_note(cs, course, index, state) -> dict:
    """La Note de la cheat sheet pour un état {markdown, revision, updated_at} de cheatsheet.py ; `revision` = str(entier)."""
    return {**_cheat_base(index), "markdown": state["markdown"], "revision": str(state["revision"]),
            "created_at": _mtime_iso_or_none(cs.sheet_path(course)), "updated_at": state["updated_at"]}


def cheat_view(course, index, log=None) -> dict:
    """La Note de la cheat sheet, lue dans cheatsheet.py (jamais sous le verrou de ce module). Si cheatsheet.py est cassé ou
    illisible, l'entrée reste dans la liste, vide, avec un champ `error` en plus : elle ne se confond pas avec une feuille vide."""
    cs = cheat_module()
    problem = "the cheat sheet is unavailable" if cs is None else None
    if cs is not None:
        try:
            with cs.course_lock(course):
                state = cs.load(course)
            return cheat_note(cs, course, index, state)
        except Exception as exc:  # noqa: BLE001 — Unsafe, OSError ou défaut du module : ne gêne pas les notes ordinaires
            problem = "the cheat sheet can't be read"
            if log:
                log("notes: cheat sheet unavailable (%s: %s)", type(exc).__name__, exc)
    return {**_cheat_base(index), "markdown": "", "revision": "0", "created_at": None, "updated_at": None, "error": problem}


# --------------------------------------------------------------------------- opérations

def validate_title(raw) -> str:
    if not isinstance(raw, str):
        raise BadRequest(400, "title must be a string")
    title = clean_title(raw)
    if not 1 <= len(title) <= MAX_TITLE:
        raise BadRequest(400, f"title must be 1 to {MAX_TITLE} characters")
    return title


def validate_tags(raw) -> list:
    try:
        return normalize_tags(raw)
    except ValueError as exc:
        raise BadRequest(400, str(exc)) from None


def validate_markdown(raw) -> str:
    """Texte nettoyé d'une note, ≤ MAX_MARKDOWN_BYTES (413 sinon)."""
    if not isinstance(raw, str):
        raise BadRequest(400, "markdown (string) is required")
    text = clean_markdown(raw)
    if len(text.encode("utf-8")) > MAX_MARKDOWN_BYTES:
        raise BadRequest(413, f"the note is too large (max {MAX_MARKDOWN_BYTES // 1000} kB)")
    return text


def sort_notes(items) -> list:
    """items = [(Note, mtime_ns)] → épinglées par pin_at décroissant, puis les autres par date de modification décroissante
    (en nanosecondes : l'ISO à la seconde ex æquo bien des notes), l'id départageant."""
    pinned = sorted((i for i in items if i[0]["pinned"]), key=lambda i: (-i[0]["pin_at"], i[0]["id"]))
    others = sorted((i for i in items if not i[0]["pinned"]), key=lambda i: (-i[1], i[0]["id"]))
    return [view for view, _ in pinned + others]


def read_views(course, index) -> list:
    """[(Note, mtime_ns)] des notes ordinaires de l'index (une note dont le fichier vient de disparaître est sautée)."""
    items = []
    for nid, entry in index["notes"].items():
        got = read_note(course, nid)
        if got is not None:
            items.append((note_view(nid, entry, got[0], got[1]), got[1]))
    return items


def list_notes(h, course):
    with course_lock(course):
        index = load_index(course)
        items = read_views(course, index)
    cheat = cheat_view(course, index, h.log_message)
    notes = [cheat] + sort_notes(items)
    return h.send(200, {"notes": notes, "count": len(notes)})


def create_note(h, course):
    data = h.read_json()
    if data is None:
        return None
    title = DEFAULT_TITLE if data.get("title") is None else validate_title(data["title"])
    markdown = "" if data.get("markdown") is None else validate_markdown(data["markdown"])
    tags = [] if data.get("tags") is None else validate_tags(data["tags"])
    with course_lock(course):
        index = load_index(course)
        if len(index["notes"]) >= MAX_NOTES:
            raise BadRequest(409, f"too many notes (max {MAX_NOTES} per course)")
        nid = new_id(course, index)
        write_text_atomic(note_path(course, nid), markdown)               # d'abord le fichier : sans entrée, il est ignoré
        entry = {"title": title, "tags": tags, "pinned": False, "pin_at": None, "created_at": ql.now_iso()}
        index["notes"][nid] = entry
        save_index(course, index)
        got = read_note(course, nid)
    return h.send(201, note_view(nid, entry, got[0], got[1]))


def get_note(h, course, note_id):
    if note_id == CHEAT_ID:
        with course_lock(course):
            index = load_index(course)
        view = cheat_view(course, index, h.log_message)
        return h.send(200, view) if "error" not in view else h.error(500, "cheat sheet unavailable")
    with course_lock(course):
        index = load_index(course)
        got = read_note(course, note_id) if note_id in index["notes"] else None
        if got is None:
            raise BadRequest(404, "note not found")
        view = note_view(note_id, index["notes"][note_id], got[0], got[1])
    return h.send(200, view)


def cheat_revision(raw) -> int:
    """Révision de la cheat sheet envoyée par le client : un entier, ou sa forme texte (c'est une chaîne dans la Note)."""
    if isinstance(raw, bool):
        raise BadRequest(400, "revision must be an integer for the cheat sheet")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{1,18}", raw):
        return int(raw)
    raise BadRequest(400, "revision must be an integer for the cheat sheet")


def put_note(h, course, note_id):
    data = h.read_json()
    if data is None:
        return None
    raw_markdown, revision = data.get("markdown"), data.get("revision")
    if not isinstance(raw_markdown, str):
        raise BadRequest(400, "markdown (string) is required")
    if note_id == CHEAT_ID:
        return put_cheat(h, course, raw_markdown, cheat_revision(revision))
    if not isinstance(revision, str) or not revision:
        raise BadRequest(400, "revision (string) is required: the one you loaded")
    text = validate_markdown(raw_markdown)
    with course_lock(course):
        index = load_index(course)
        got = read_note(course, note_id) if note_id in index["notes"] else None
        if got is None:
            raise BadRequest(404, "note not found")
        entry = index["notes"][note_id]
        if revision_of(got[0]) != revision:
            return h.send(409, {"error": "the note changed elsewhere since you loaded it",
                                **note_view(note_id, entry, got[0], got[1])})
        if text != got[0]:
            write_text_atomic(note_path(course, note_id), text)
            got = read_note(course, note_id) or (text, got[1])
        view = note_view(note_id, entry, got[0], got[1])
    return h.send(200, view)


def put_cheat(h, course, raw_markdown, revision):
    """PUT sur la cheat sheet : cheatsheet.commit (instantané, révision, annulation inchangés), jamais sous le verrou des notes."""
    cs = cheat_module()
    if cs is None:
        return h.error(500, "cheat sheet unavailable")
    text = cs.clean_sheet(raw_markdown)
    if len(text.encode("utf-8")) > cs.MAX_SHEET_BYTES:
        raise BadRequest(413, f"the cheat sheet is too large (max {cs.MAX_SHEET_BYTES // 1000} kB)")
    with course_lock(course):
        index = load_index(course)
    try:
        state = cs.commit(course, text, expected_revision=revision)
    except cs.Stale as stale:
        return h.send(409, {"error": "the cheat sheet changed elsewhere since you loaded it",
                            **cheat_note(cs, course, index, stale.state)})
    except cs.Unsafe as exc:
        return h.error(500, str(exc))
    return h.send(200, cheat_note(cs, course, index, state))


def patch_note(h, course, note_id):
    data = h.read_json()
    if data is None:
        return None
    if not any(k in data for k in ("title", "tags", "pinned")):
        raise BadRequest(400, "nothing to change: send title, tags or pinned")
    cheat = note_id == CHEAT_ID
    if cheat and ("title" in data or data.get("pinned", True) is not True):
        raise BadRequest(400, "the cheat sheet cannot be renamed or unpinned")
    changes = {}                                              # tout est validé avant de toucher à quoi que ce soit
    if "title" in data:
        changes["title"] = validate_title(data["title"])
    if "tags" in data:
        changes["tags"] = validate_tags(data["tags"])
    if "pinned" in data:
        if not isinstance(data["pinned"], bool):
            raise BadRequest(400, "pinned must be true or false")
        changes["pinned"] = data["pinned"]
    with course_lock(course):
        index = load_index(course)
        if cheat:
            if "tags" in changes and changes["tags"] != index["cheat"]["tags"]:
                index["cheat"]["tags"] = changes["tags"]
                save_index(course, index)
        else:
            got = read_note(course, note_id) if note_id in index["notes"] else None
            if got is None:
                raise BadRequest(404, "note not found")
            entry = index["notes"][note_id]
            if "title" in changes:
                entry["title"] = changes["title"]
            if "tags" in changes:
                entry["tags"] = changes["tags"]
            if "pinned" in changes:
                if changes["pinned"]:
                    index["pin_seq"] += 1
                    entry["pinned"], entry["pin_at"] = True, index["pin_seq"]
                else:
                    entry["pinned"], entry["pin_at"] = False, None
            save_index(course, index)
            return h.send(200, note_view(note_id, entry, got[0], got[1]))
    return h.send(200, cheat_view(course, index, h.log_message))


def prune_trash(course):
    """Garde les KEEP_TRASH notes supprimées les plus récentes (ordre : horodatage du nom, puis suffixe de collision : le nom
    seul ordonnerait par id, et la date de modification est celle de la dernière édition, pas de la suppression)."""
    folder = trash_dir(course)
    found = []
    try:
        for p in folder.iterdir():
            m = TRASH_NAME.match(p.name)
            if m and p.is_file():
                found.append(((m.group(1), int(m.group(2) or 1), p.name), p))
    except FileNotFoundError:
        return
    found.sort(key=lambda item: item[0])
    for _, old in found[:-KEEP_TRASH]:
        try:
            old.unlink()
        except OSError:
            pass


def delete_note(h, course, note_id):
    if note_id == CHEAT_ID:
        raise BadRequest(400, "the cheat sheet cannot be deleted")
    with course_lock(course):
        index = load_index(course)
        if note_id not in index["notes"]:
            raise BadRequest(404, "note not found")
        src = note_path(course, note_id)
        folder = trash_dir(course)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dst, n = folder / f"{note_id}-{stamp}.md", 1
        while dst.exists():                                    # même seconde, même id : impossible en pratique, jamais d'écrasement
            n += 1
            dst = folder / f"{note_id}-{stamp}-{n}.md"
        try:
            os.replace(src, dst)                               # d'abord le fichier : une entrée sans fichier est ignorée
        except FileNotFoundError:
            raise BadRequest(404, "note not found") from None
        del index["notes"][note_id]
        save_index(course, index)
        prune_trash(course)
        count = 1 + len(index["notes"])
    return h.send(200, {"deleted": note_id, "count": count})


def append_bullet(existing, text, label=None) -> str:
    """`existing` suivi d'une puce `- <1re ligne de text>` ; les lignes suivantes sont décalées de 2 espaces (une ligne vide
    reste vide) ; `label` (s'il y en a un) termine la DERNIÈRE ligne en ` *(<label>)*`. Pas de ligne vide entre deux puces (elles
    forment une seule liste) : la dernière suite de lignes non vides du texte existant contient-elle une puce (ce qui couvre
    la suite décalée d'une puce multiligne) ? alors la nouvelle puce suit directement, sinon une ligne vide est ajoutée d'abord.
    Texte existant vide : la puce seule. Le résultat se termine par un `\\n`."""
    lines = [l.rstrip() for l in text.split("\n")]
    if label:
        lines[-1] += f" *({label})*"
    item = [f"- {lines[0]}"] + [("  " + l) if l else "" for l in lines[1:]]
    body = existing.split("\n")
    while body and not body[-1].strip():
        body.pop()
    if not body:
        return "\n".join(item) + "\n"
    block = []
    for line in reversed(body):
        if not line.strip():
            break
        block.append(line)
    in_list = any(BULLET_LINE.match(l) for l in block)
    return "\n".join(body + ([] if in_list else [""]) + item) + "\n"


def append_note(h, course, note_id):
    data = h.read_json()
    if data is None:
        return None
    if note_id == CHEAT_ID:
        raise BadRequest(400, "use /cheatsheet/add for the cheat sheet")
    raw = data.get("text")
    if not isinstance(raw, str):
        raise BadRequest(400, "text (string) is required")
    text = clean_markdown(raw).strip()
    if not text:
        raise BadRequest(400, "text is empty")
    if len(text) > MAX_APPEND:
        raise BadRequest(400, f"text is too long ({len(text)} characters, max {MAX_APPEND})")
    label = data.get("label")
    if label is not None:
        if not isinstance(label, str):
            raise BadRequest(400, "label must be a string")
        label = clean_title(label)
        if len(label) > MAX_LABEL:
            raise BadRequest(400, f"label is too long (max {MAX_LABEL} characters)")
    with course_lock(course):
        index = load_index(course)
        got = read_note(course, note_id) if note_id in index["notes"] else None
        if got is None:
            raise BadRequest(404, "note not found")
        before = got[0]
        new = append_bullet(before, text, label or None)
        if len(new.encode("utf-8")) > MAX_MARKDOWN_BYTES:
            raise BadRequest(413, f"the note would exceed {MAX_MARKDOWN_BYTES // 1000} kB: nothing was added")
        write_text_atomic(note_path(course, note_id), new)
        after = read_note(course, note_id) or (new, got[1])
        view = note_view(note_id, index["notes"][note_id], after[0], after[1])
    return h.send(200, {"note": view, "before": {"markdown": before, "revision": revision_of(before)}})


# --------------------------------------------------------------------------- API

def matches(method, parts):
    return len(parts) >= 3 and parts[0] == "courses" and parts[2] == "notes"


def BODY_REQUIRED(method, parts):
    """POST (création, append), PUT et PATCH portent un corps JSON ; DELETE n'en a pas."""
    return method in ("POST", "PUT", "PATCH")


ROUTES = {          # forme de la fin de l'URL → méthodes admises
    "collection": ("GET", "POST"),
    "note": ("GET", "PUT", "PATCH", "DELETE"),
    "append": ("POST",),
}


def handle(h, method, parts):
    slug, rest = parts[1], parts[3:]
    try:
        if not rest:
            kind = "collection"
        elif len(rest) == 1:
            kind = "note"
        elif len(rest) == 2 and rest[1] == "append":
            kind = "append"
        else:
            return h.error(404, "not found")
        if method not in ROUTES[kind]:
            return h.error(405, "method not supported")
        course = ql.find_course(h.root, slug)
        if course is None:
            return h.error(404, "course not found")
        if kind == "collection":
            return list_notes(h, course) if method == "GET" else create_note(h, course)
        note_id = rest[0]
        if note_id != CHEAT_ID and not NOTE_ID.fullmatch(note_id):
            return h.error(404, "note not found")
        if kind == "append":
            return append_note(h, course, note_id)
        action = {"GET": get_note, "PUT": put_note, "PATCH": patch_note, "DELETE": delete_note}[method]
        return action(h, course, note_id)
    except BadRequest as exc:
        return h.error(exc.status, exc.message)
    except Unsafe as exc:
        return h.error(500, str(exc))
    except OSError as exc:
        # str(OSError) contient le chemin absolu de la racine des données : il reste au journal, la réponse est fixe
        h.log_message("notes %s /%s : %s", method, "/".join(parts[1:]), exc)
        return h.error(500, "notes unavailable: disk error")
