"""Bibliothèque du skill course-quiz : notes, localisation, validation, notation, stockage.

Toute la logique métier vit ici (le CLI `quiz.py` et le serveur `serve.py` ne font qu'appeler).
Python standard uniquement.
"""
import copy
import difflib
import hashlib
import json
import math
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_DIR = Path(__file__).resolve().parent.parent
EPFL_ROOT = Path(os.environ.get("QUIZ_ROOT", Path.home() / "Documents" / "EPFL"))
VAULT = Path(os.environ.get("QUIZ_VAULT", Path.home() / "Documents" / "obsidian-repo"))
MOC_DIR = "Index & MOCs"

TYPES = {"single", "multi", "tf", "numeric", "open"}
SKILLS = {"define", "recognize", "distinguish", "apply", "mechanism", "transfer",
          "counterfactual", "spot-flaw", "boundary", "predict", "synthesize"}
PARTS = ("core", "deep")
PART_PREFIX = {"core": "A", "deep": "B"}
PART_ALIASES = {"core": "core", "concept": "core", "deep": "deep", "deep-dive": "deep", "approfondir": "deep"}
PART_LABELS = {"core": "Concept", "deep": "Approfondir"}
PART_SLUGS = {"core": "concept", "deep": "deep"}
ALL_PART_WORDS = {"complet", "tout", "all"}
MAX_KEYWORD = 60
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
QID = re.compile(r"^[AB]\d{1,3}$")
OPTION_ID = re.compile(r"^[a-h]$")
RUBRIC_ID = re.compile(r"^r\d{1,2}$")
ATTEMPT_ID = re.compile(r"^[a-z0-9-]+@\d{8}-\d{6}(?:-\d+)?$")
MAX_TEXT = 10_000
SKIP_DIRS = {".obsidian", ".git", ".trash", "node_modules", ".claude"}
# Noms de dossier de <cours>/quizzes/ qui ne sont PAS des quiz : slides (PDF copiés), corbeille, cheat sheet et son
# historique. Jamais un label de quiz ; tout nom qui commence par « . » ou « cheatsheet » l'est aussi.
RESERVED_LABELS = {"slides", ".trash", "cheatsheet", ".cheatsheet-history"}


def is_reserved_label(label):
    """Vrai si `label` ne peut pas nommer un quiz : nom réservé (RESERVED_LABELS, sans tenir compte de la casse),
    ou commençant par « . » ou « cheatsheet »."""
    if not isinstance(label, str):
        return False
    name = label.casefold()
    return name in RESERVED_LABELS or name.startswith(".") or name.startswith("cheatsheet")


def check_label(label):
    """Refuse (ValueError en français) un label de quiz réservé ; renvoie le label sinon."""
    if is_reserved_label(label):
        raise ValueError(f"label « {label} » réservé : un quiz ne peut s'appeler ni slides, ni cheatsheet…, ni commencer par "
                         "« . » (ces dossiers de quizzes/ contiennent les slides, la cheat sheet et la corbeille) — "
                         "choisir un autre --label")
    return label


def course_slug(course):
    """Slug d'URL d'un cours : "<semester>-<course.id>" en minuscules, ex. "ma1-corpstrat" (sans semestre : "<course.id>").
    Règle de schema.md ; stats.py l'utilise pour le champ `slug` des cours (/c/<slug>)."""
    course = course if isinstance(course, dict) else {}
    return "-".join(str(p) for p in (course.get("semester"), course.get("id")) if p).lower()

PART_DEFAULTS = {
    "en": {
        "core": ("Part 1 — Concept: definitions & notions",
                 "Checks that you know and correctly understand the notions, definitions, frameworks and key results of the course."),
        "deep": ("Part 2 — Approfondir: intuition & mastery",
                 "Harder questions: apply, transfer and reason beyond the definitions. Justify your answers."),
    },
    "fr": {
        "core": ("Partie 1 — Concept : définitions & notions",
                 "Vérifie que tu connais et comprends correctement les notions, les définitions, les cadres et les résultats clés du cours."),
        "deep": ("Partie 2 — Approfondir : intuition & maîtrise",
                 "Questions plus difficiles : appliquer, transférer, raisonner au-delà des définitions. Justifie tes réponses."),
    },
}


# --------------------------------------------------------------------------- utilitaires

def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def norm_key(s):
    """Clé de comparaison souple : sans accents, casse, ponctuation."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", s.casefold())


def slugify(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s.casefold()).strip("-")


def parse_parts(value):
    """Périmètre de parties → liste canonique ordonnée (["core"], ["deep"] ou ["core", "deep"]).

    None → les deux ; str : alias (concept/core, approfondir/deep) ou complet/tout/all ;
    liste/tuple d'alias. Lève ValueError sinon.
    """
    if value is None:
        return list(PARTS)
    if isinstance(value, str):
        v = value.strip().casefold()
        if v in ALL_PART_WORDS:
            return list(PARTS)
        if v in PART_ALIASES:
            return [PART_ALIASES[v]]
        raise ValueError(f"partie inconnue {value!r} (concept, approfondir ou complet)")
    if isinstance(value, (list, tuple)):
        if not value:
            raise ValueError("liste de parties vide")
        keys = set()
        for v in value:
            k = PART_ALIASES.get(v.strip().casefold()) if isinstance(v, str) else None
            if not k:
                raise ValueError(f"partie inconnue {v!r} (concept ou approfondir)")
            keys.add(k)
        return [p for p in PARTS if p in keys]
    raise ValueError(f"parties : chaîne ou liste attendue, reçu {type(value).__name__}")


def attempt_parts(attempt):
    """Parties couvertes par une tentative ; tentative ancienne (sans parts valide) → les deux."""
    try:
        return parse_parts(attempt.get("parts") if isinstance(attempt, dict) else None)
    except ValueError:
        return list(PARTS)


def load_json(path):
    """Charge un JSON en donnant un indice utile si un backslash LaTeX n'a pas été doublé."""
    raw = Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        hint = ""
        if "escape" in exc.msg.lower():
            hint = " — backslash LaTeX non doublé ? Dans le JSON, écrire \\\\frac, \\\\alpha…"
        raise ValueError(f"{path}: JSON invalide l.{exc.lineno} col.{exc.colno}: {exc.msg}{hint}") from None


def write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def create_attempt_file(quiz_dir, quiz_id, data):
    """Crée attempts/<ts>.json sans jamais écraser (O_EXCL, suffixe -2, -3…). Renvoie (path, attempt_id)."""
    attempts = Path(quiz_dir) / "attempts"
    attempts.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    for n in range(1, 1000):
        stem = ts if n == 1 else f"{ts}-{n}"
        path = attempts / f"{stem}.json"
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue
        data["attempt_id"] = f"{quiz_id}@{stem}"
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        return path, data["attempt_id"]
    raise RuntimeError("impossible de créer le fichier de tentative")


# --------------------------------------------------------------------------- notes

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
WEEK_H1 = re.compile(r"^#\s+(?:Week|Semaine|Séance|Lecture|Cours)\s+(\d+)\b", re.IGNORECASE)
ANCHOR_SUB = re.compile(r"\s*<sub>(.*?)</sub>\s*$")
ANCHOR_P = re.compile(r"\s*\*\((p\.?\s*[^)]*)\)\*\s*$")
WORD = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+")
HIGHLIGHT = re.compile(r"==[^=\n]+==")
TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}")
NOT_EXAM = re.compile(r"not exam material|hors (?:programme|examen)|pas à l'examen|non examiné", re.IGNORECASE)


def split_anchor(title):
    for rx in (ANCHOR_SUB, ANCHOR_P):
        m = rx.search(title)
        if m:
            return title[:m.start()].strip(), m.group(1).strip()
    return title.strip(), ""


def clean_heading(title):
    title, _ = split_anchor(title)
    return re.sub(r"[*_=`]", "", title).strip()


def iter_note_lines(lines, ranges):
    """(numéro 1-indexé, texte, dans_un_bloc_de_code) pour les plages demandées."""
    for a, b in ranges:
        fence = False
        for i in range(a, b + 1):
            line = lines[i - 1]
            if line.lstrip().startswith("```"):
                fence = not fence
                yield i, line, True
                continue
            yield i, line, fence


def week_ranges(lines):
    """{N: (début, fin)} pour chaque titre `# Week N`, fin = ligne avant le `# ` suivant."""
    h1 = []
    fence = False
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and line.startswith("# "):
            h1.append(i)
    weeks = {}
    for idx, start in enumerate(h1):
        m = WEEK_H1.match(lines[start - 1])
        if not m:
            continue
        end = (h1[idx + 1] - 1) if idx + 1 < len(h1) else len(lines)
        while end > start and not lines[end - 1].strip():
            end -= 1
        weeks.setdefault(int(m.group(1)), (start, end))
    return weeks


def list_headings(lines, max_level=2):
    out, fence = [], False
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        m = HEADING.match(line)
        if m and not fence and len(m.group(1)) <= max_level:
            out.append((i, line))
    return out


def body_stats(body_lines):
    text = "\n".join(body_lines)
    stripped = re.sub(r"!\[\[[^\]]*\]\]|<sub>.*?</sub>", " ", text)
    stripped = "\n".join(l for l in stripped.splitlines() if not TABLE_SEP.match(l.strip()))
    math_lines = sum(1 for l in body_lines if l.strip() == "$$")
    math_inline_blocks = sum(1 for l in body_lines if l.strip().startswith("$$") and l.strip().endswith("$$") and len(l.strip()) > 4)
    return {
        "words": len(WORD.findall(stripped)),
        "highlights": len(HIGHLIGHT.findall(text)),
        "math": math_lines // 2 + math_inline_blocks,
        "tables": sum(1 for l in body_lines if TABLE_SEP.match(l.strip())),
        "figures": text.count("![["),
        "not_exam": bool(NOT_EXAM.search(text)),
    }


def outline(lines, ranges):
    """Sections de la plage : niveau, titre, pages, chemin, stats propres + agrégées, feuilles."""
    sections, stack, current = [], [], None
    preamble = []
    for i, line, fence in iter_note_lines(lines, ranges):
        m = None if fence else HEADING.match(line)
        if m:
            level = len(m.group(1))
            title, pages = split_anchor(m.group(2))
            while stack and stack[-1]["level"] >= level:
                stack.pop()
            sec = {"level": level, "title": clean_heading(m.group(2)), "raw": line, "pages": pages,
                   "line": i, "end": i, "path": [s["title"] for s in stack] + [clean_heading(m.group(2))],
                   "_body": [], "children": 0}
            if stack:
                stack[-1]["children"] += 1
            for s in stack:
                s.setdefault("_desc", []).append(sec)
            stack.append(sec)
            sections.append(sec)
            current = sec
        else:
            (current["_body"] if current else preamble).append(line)
            if current:
                current["end"] = i
    for sec in sections:
        sec["own"] = body_stats(sec["_body"])
        total = dict(sec["own"])
        for d in sec.get("_desc", []):
            for k in ("words", "highlights", "math", "tables", "figures"):
                total[k] += body_stats(d["_body"])[k]
        sec["total"] = total
        sec["not_exam"] = sec["own"]["not_exam"] or bool(NOT_EXAM.search(sec["title"]))
    # « hors examen » hérité par les descendants
    for sec in sections:
        for d in sec.get("_desc", []):
            if sec["not_exam"]:
                d["not_exam"] = True
    for sec in sections:
        own = sec["own"]
        thin = own["words"] < 12 and not (own["highlights"] or own["math"] or own["tables"] or own["figures"])
        if sec["level"] == 1:
            is_leaf = sec["children"] == 0 and not thin
        else:
            is_leaf = sec["children"] == 0 or own["words"] >= 60
        sec["thin"] = thin
        sec["leaf"] = is_leaf
        sec["must_cover"] = is_leaf and not thin and not sec["not_exam"]
        if sec["must_cover"]:
            sec["suggest_core"] = min(3, 1 + own["words"] // 300 + own["highlights"] // 2 + own["math"] // 2)
        else:
            sec["suggest_core"] = 0
        sec.pop("_desc", None)
        sec["body"] = sec.pop("_body")
    return sections, preamble


def suggest_counts(sections):
    core = sum(s["suggest_core"] for s in sections)
    h2 = [s for s in sections if s["level"] == 2 and s["total"]["words"] >= 80 and not s["not_exam"]]
    leaves = sum(1 for s in sections if s["must_cover"])
    if not leaves:
        return {"core": 0, "deep": 0, "substantive_h2": len(h2), "leaves": 0}
    deep = max(4, math.ceil(leaves / 2.5), math.ceil(0.8 * len(h2)) + 1)
    return {"core": core, "deep": deep, "substantive_h2": len(h2), "leaves": leaves}


def resolve_ranges(lines, weeks=None, line_ranges=None):
    """Plages (début, fin) à partir de semaines et/ou de plages explicites. Lève ValueError si semaine absente."""
    ranges = []
    if weeks:
        wr = week_ranges(lines)
        missing = [w for w in weeks if w not in wr]
        if missing:
            raise ValueError(f"semaine(s) introuvable(s) : {', '.join(map(str, missing))}")
        ranges += [wr[w] for w in weeks]
    for a, b in line_ranges or []:
        if not (1 <= a <= b <= len(lines)):
            raise ValueError(f"plage de lignes invalide : {a}-{b} (la note fait {len(lines)} lignes)")
        ranges.append((a, b))
    if not ranges:
        raise ValueError("indiquer au moins une semaine (--week) ou une plage (--lines)")
    ranges.sort()
    for (a1, b1), (a2, _) in zip(ranges, ranges[1:]):
        if a2 <= b1:
            raise ValueError("plages qui se chevauchent")
    return ranges


def section_text(lines, ranges):
    return "\n".join("\n".join(lines[a - 1:b]) for a, b in ranges)


def extract(note_path, weeks=None, line_ranges=None):
    note_path = Path(note_path)
    lines = note_path.read_text(encoding="utf-8").splitlines()
    ranges = resolve_ranges(lines, weeks, line_ranges)
    sections, _ = outline(lines, ranges)
    text = section_text(lines, ranges)
    return {
        "note": str(note_path),
        "ranges": [list(r) for r in ranges],
        "sha256": sha256_text(text),
        "words": len(WORD.findall(text)),
        "sections": sections,
        "suggest": suggest_counts(sections),
    }


def match_heading(sections, ref):
    """Sections dont le chemin se termine par la référence `A › B` (comparaison souple)."""
    parts = [norm_key(p) for p in re.split(r"\s*(?:›|>|/)\s*", ref) if p.strip()]
    if not parts:
        return []
    hits = []
    for sec in sections:
        path = [norm_key(clean_heading(p)) for p in sec["path"]]
        if len(parts) <= len(path) and path[-len(parts):] == parts:
            hits.append(sec)
    return hits


def ref_headings(source_ref):
    if not isinstance(source_ref, dict):
        return []
    h = source_ref.get("heading")
    if isinstance(h, str):
        return [h]
    if isinstance(h, list):
        return [x for x in h if isinstance(x, str)]
    return []


# --------------------------------------------------------------------------- localisation

def _course_dirs(root):
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith(".") or d.name in SKIP_DIRS:
            continue
        if re.match(r"^(Ba|Ma|BA|MA)\d", d.name):
            for c in sorted(d.iterdir()):
                if c.is_dir() and not c.name.startswith("."):
                    out.append((d.name, c))
        else:
            out.append((None, d))
    return out


def _mocs(vault):
    out = []
    moc_dir = vault / MOC_DIR
    if not moc_dir.is_dir():
        return out
    for f in sorted(moc_dir.glob("02*.md")):
        m = re.match(r"^(\d{4}) (.+?)(?: MOC)?$", f.stem)
        if m and m.group(1) != "0200":
            out.append({"stem": f.stem, "name": m.group(2), "path": f})
    return out


def _notes_for_moc(vault, moc):
    """Notes qui déclarent `links [[<moc>]]` dans leur en-tête, ou que la MOC référence."""
    found = {}
    link_rx = re.compile(r"\[\[" + re.escape(moc["stem"]) + r"(?:\|[^\]]*)?\]\]")
    targets = re.findall(r"\[\[([^\]|#]+)", moc["path"].read_text(encoding="utf-8"))
    for f in vault.rglob("*.md"):
        rel = f.relative_to(vault)
        if SKIP_DIRS & set(rel.parts) or rel.parts[0] == MOC_DIR:
            continue
        try:
            head = "\n".join(f.read_text(encoding="utf-8").splitlines()[:6])
        except (UnicodeDecodeError, OSError):
            continue
        if link_rx.search(head):
            found[str(rel)] = f
            continue
        rel_noext = str(rel.with_suffix(""))
        if any(t.strip() in (rel_noext, f.stem) for t in targets):
            found[str(rel)] = f
    return [found[k] for k in sorted(found)]


def locate(query, root=EPFL_ROOT, vault=VAULT):
    q = norm_key(query)
    mocs = _mocs(vault)

    def score(name):
        k = norm_key(name)
        if not k or not q:
            return 0.0
        if k == q:
            return 1.0
        if q in k or k in q:
            return 0.85
        return difflib.SequenceMatcher(None, q, k).ratio()

    results = []
    for semester, d in _course_dirs(root):
        best_moc, moc_score = None, 0.0
        for moc in mocs:
            s = difflib.SequenceMatcher(None, norm_key(moc["name"]), norm_key(d.name)).ratio()
            if norm_key(moc["name"]) == norm_key(d.name):
                s = 1.0
            if s > moc_score:
                best_moc, moc_score = moc, s
        if moc_score < 0.6:
            best_moc = None
        s = max(score(d.name), score(best_moc["name"]) if best_moc else 0.0)
        if s < 0.6:
            continue
        rel = d.relative_to(root)
        prefix = "-".join(slugify(p) for p in ([semester] if semester else []) + [d.name])
        notes = []
        if best_moc:
            for nf in _notes_for_moc(vault, best_moc):
                lines = nf.read_text(encoding="utf-8").splitlines()
                notes.append({"path": str(nf), "weeks": sorted(week_ranges(lines)), "lines": len(lines)})
        results.append({
            "score": round(s, 2),
            "course_dir": str(d),
            "course_rel": str(rel),
            "semester": semester,
            "course_id": slugify(d.name),
            "quiz_id_prefix": prefix,
            "moc": best_moc["stem"] if best_moc else None,
            "vault_name": best_moc["name"] if best_moc else None,
            "notes": notes,
        })
    results.sort(key=lambda r: -r["score"])
    return results


def slot(course_dir, weeks=None, label=None, root=EPFL_ROOT):
    """Dossier et id du prochain quiz pour ces semaines. v2, v3… si le dossier existe avec des tentatives."""
    course_dir = Path(course_dir)
    if not label:
        if not weeks:
            raise ValueError("donner --week ou --label")
        ws = sorted(weeks)
        label = f"W{ws[0]:02d}" if len(ws) == 1 else f"W{ws[0]:02d}-W{ws[-1]:02d}" if ws == list(range(ws[0], ws[-1] + 1)) else "-".join(f"W{w:02d}" for w in ws)
    check_label(label)
    try:
        rel = course_dir.resolve().relative_to(Path(root).resolve())
        prefix = "-".join(slugify(p) for p in rel.parts)
    except ValueError:
        prefix = slugify(course_dir.name)
    base = course_dir / "quizzes"
    for v in range(1, 100):
        name = label if v == 1 else f"{label}-v{v}"
        d = base / name
        attempts = sorted((d / "attempts").glob("*.json")) if d.is_dir() else []
        if d.exists() and attempts:
            continue
        return {"dir": str(d), "label": name, "id": f"{prefix}-{slugify(name)}",
                "exists": d.exists(), "has_quiz": (d / "quiz.json").exists(), "attempts": 0}
    raise RuntimeError("trop de versions")


def skeleton(course_dir, note, weeks=None, line_ranges=None, language="en", course_name=None,
             title=None, label=None, scope_weeks=None, root=EPFL_ROOT, vault=VAULT):
    info = extract(note, weeks, line_ranges)
    scope_weeks = sorted(scope_weeks or weeks or [])
    if not scope_weeks and not label:
        raise ValueError("avec --lines seul, préciser --as-week N ou --label")
    s = slot(course_dir, scope_weeks, label, root)
    course_dir = Path(course_dir)
    try:
        rel = course_dir.resolve().relative_to(Path(root).resolve())
    except ValueError:
        rel = Path(course_dir.name)
    semester = rel.parts[0] if len(rel.parts) > 1 else None
    note = Path(note).resolve()
    try:
        note_rel = str(note.relative_to(Path(vault).resolve()))
        vault_str = str(Path(vault).resolve())
    except ValueError:
        note_rel, vault_str = str(note), None
    moc = None
    head = "\n".join(note.read_text(encoding="utf-8").splitlines()[:6])
    m = re.search(r"\[\[(\d{4} [^\]|]+)", head)
    if m:
        moc = m.group(1)
    lang = language if language in PART_DEFAULTS else "en"
    return {
        "schema_version": SCHEMA_VERSION,
        "id": s["id"],
        "revision": 1,
        "errata": [],
        "title": title or "",
        "language": language,
        "created_at": now_iso(),
        "course": {"id": slugify(course_dir.name), "name": course_name or course_dir.name,
                   "semester": semester, "dir": str(rel), "moc": moc},
        "scope": {"label": s["label"], "weeks": scope_weeks},
        "source": {"vault": vault_str, "note": note_rel,
                   "selector": {"weeks": sorted(weeks or []), "lines": [list(r) for r in (line_ranges or [])]},
                   "ranges": info["ranges"], "sha256": info["sha256"]},
        "coverage": {"skipped": []},
        "keywords": [],
        "themes": [],
        "concepts": [],
        "parts": [{"key": k, "title": PART_DEFAULTS[lang][k][0], "instructions": PART_DEFAULTS[lang][k][1]} for k in PARTS],
        "questions": [],
    }, s


# --------------------------------------------------------------------------- scan

def quiz_json_paths(course_dir):
    """quiz.json des quiz d'un cours (<cours>/quizzes/<label>/quiz.json), triés ; les dossiers réservés
    (slides, .trash, cheatsheet…, cf. is_reserved_label) ne sont jamais des quiz, même s'ils contiennent un quiz.json."""
    return [p for p in sorted(Path(course_dir).glob("quizzes/*/quiz.json")) if not is_reserved_label(p.parent.name)]


def scan(root=EPFL_ROOT):
    """Tous les quiz sous root (profondeur fixe) : [{path, dir, quiz|None, error|None}].
    Les dossiers réservés de quizzes/ (slides, .trash, cheatsheet…) sont ignorés."""
    root = Path(root)
    paths = sorted(p for p in set(root.glob("*/quizzes/*/quiz.json")) | set(root.glob("*/*/quizzes/*/quiz.json"))
                   if not is_reserved_label(p.parent.name))
    out = []
    for p in paths:
        try:
            out.append({"path": p, "dir": p.parent, "quiz": load_json(p), "error": None})
        except (ValueError, OSError) as exc:
            out.append({"path": p, "dir": p.parent, "quiz": None, "error": str(exc)})
    return out


ATTEMPT_STEM = re.compile(r"^(\d{8}-\d{6})(?:-(\d+))?$")


def attempt_order(path):
    """Ordre chronologique d'un fichier de tentative : horodatage, puis suffixe de collision (<ts> < <ts>-2 < <ts>-10)."""
    m = ATTEMPT_STEM.match(Path(path).stem)
    return (0, m.group(1), int(m.group(2) or 1)) if m else (1, Path(path).name, 0)


def attempt_paths(quiz_dir):
    return sorted((Path(quiz_dir) / "attempts").glob("*.json"), key=attempt_order)


def note_path_of(quiz):
    src = quiz.get("source") or {}
    note = src.get("note")
    if not note:
        return None
    p = Path(note)
    if not p.is_absolute():
        p = Path(src.get("vault") or VAULT) / p
    return p


def note_status(quiz):
    """'ok' | 'changed' | 'missing'."""
    p = note_path_of(quiz)
    src = quiz.get("source") or {}
    if not p or not p.is_file():
        return "missing"
    lines = p.read_text(encoding="utf-8").splitlines()
    try:
        ranges = [tuple(r) for r in src.get("ranges", [])]
        if not ranges or any(b > len(lines) for _, b in ranges):
            return "changed"
        return "ok" if sha256_text(section_text(lines, ranges)) == src.get("sha256") else "changed"
    except (TypeError, ValueError):
        return "changed"


# --------------------------------------------------------------------------- validation

FORBIDDEN_MD = [
    (re.compile(r"!\[\["), "embed Obsidian ![[…]] (les images ne sont pas supportées)"),
    (re.compile(r"(?<!!)\[\["), "lien Obsidian [[…]]"),
    (re.compile(r"^\s*>\s*\[!", re.MULTILINE), "callout Obsidian > [!…]"),
    (re.compile(r"<\/?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?\/?>"), "balise HTML"),
    (re.compile(r"\\\(|\\\)"), r"délimiteur \( \) (utiliser $…$)"),
    (re.compile(r"(?<!\\)\\\[|(?<!\\)\\\]"), r"délimiteur \[ \] (utiliser $$…$$)"),
    (re.compile(r"!\[[^\]]*\]\("), "image Markdown"),
]
SUSPECT_NL = re.compile(r"\n(?:abla|eq\b|e\b|u\b|i\b|ot\b|eg\b|ewline|ormalsize|umber|ewcommand|atural)")


def _text_fields(q):
    yield "prompt", q.get("prompt")
    yield "context", q.get("context")
    yield "explanation", q.get("explanation")
    for o in q.get("options") or []:
        if isinstance(o, dict):
            yield f"option {o.get('id')}", o.get("text")
    for k, v in (q.get("option_feedback") or {}).items():
        yield f"option_feedback {k}", v
    ans = q.get("answer") or {}
    rubric_holder = ans.get("justify") if q.get("type") == "tf" else ans
    if isinstance(rubric_holder, dict):
        yield "model_answer", rubric_holder.get("model_answer")
        for r in rubric_holder.get("rubric") or []:
            if isinstance(r, dict):
                yield f"rubric {r.get('id')}", r.get("criterion")


def check_text(s, where, errors, warnings):
    if s is None:
        return
    if not isinstance(s, str):
        errors.append(f"{where}: doit être une chaîne")
        return
    bad = sorted({c for c in s if ord(c) < 32 and c != "\n"})
    if bad:
        names = ", ".join({"\t": "\\t", "\b": "\\b", "\f": "\\f", "\r": "\\r"}.get(c, repr(c)) for c in bad)
        errors.append(f"{where}: caractère de contrôle ({names}) — backslash LaTeX non doublé (\\theta, \\beta, \\frac, \\rho) ?")
    for rx, label in FORBIDDEN_MD:
        if rx.search(s):
            errors.append(f"{where}: Markdown non supporté : {label}")
    no_disp = re.sub(r"\$\$.*?\$\$", "", s.replace("\\$", ""), flags=re.DOTALL)
    if no_disp.count("$$"):
        errors.append(f"{where}: bloc $$ non fermé")
    elif no_disp.count("$") % 2:
        errors.append(f"{where}: nombre impair de $ (math inline non fermé, ou montant à écrire \\\\$)")
    else:
        for span in re.findall(r"\$([^$]*)\$", no_disp):
            if "\n" in span:
                errors.append(f"{where}: retour à la ligne dans une formule inline — \\n au lieu de \\\\n (\\nabla, \\neq) ?")
                break
    if SUSPECT_NL.search(s):
        warnings.append(f"{where}: retour à la ligne suivi de « {SUSPECT_NL.search(s).group(0)[1:]} » — \\nabla / \\neq / \\nu mal échappé ?")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def auto_max(q):
    t = q.get("type")
    if t in ("single", "multi", "numeric"):
        return float(q.get("points", 0))
    if t == "tf":
        return float((q.get("answer") or {}).get("verdict_points", q.get("points", 0)))
    return 0.0


def rubric_of(q):
    ans = q.get("answer") or {}
    if q.get("type") == "open":
        return ans.get("rubric") or []
    if q.get("type") == "tf":
        return (ans.get("justify") or {}).get("rubric") or []
    return []


def rubric_max(q):
    return float(q.get("points", 0)) - auto_max(q) if q.get("type") in ("open", "tf") else 0.0


def validate_question(q, concept_ids, errors, warnings):
    qid = q.get("id") if isinstance(q, dict) else None
    where = f"question {qid or '?'}"
    if not isinstance(q, dict):
        errors.append(f"{where}: doit être un objet")
        return
    if not isinstance(qid, str) or not QID.match(qid):
        errors.append(f"{where}: id invalide (attendu A1…, B1…)")
    part = q.get("part")
    if part not in PARTS:
        errors.append(f"{where}: part doit être core ou deep")
    elif isinstance(qid, str) and qid[:1] != PART_PREFIX[part]:
        errors.append(f"{where}: les questions {part} ont un id qui commence par {PART_PREFIX[part]}")
    t = q.get("type")
    if t not in TYPES:
        errors.append(f"{where}: type inconnu {t!r} ({', '.join(sorted(TYPES))})")
        return
    pts = q.get("points")
    if not _num(pts) or pts <= 0:
        errors.append(f"{where}: points doit être un nombre > 0")
        return
    cs = q.get("concepts")
    if not isinstance(cs, list) or not cs:
        errors.append(f"{where}: concepts doit être une liste non vide")
    else:
        for c in cs:
            if not isinstance(c, str) or c not in concept_ids:
                errors.append(f"{where}: concept {c!r} non déclaré dans concepts[]")
    if q.get("skill") not in SKILLS:
        errors.append(f"{where}: skill {q.get('skill')!r} hors liste ({', '.join(sorted(SKILLS))})")
    if not ref_headings(q.get("source_ref")):
        errors.append(f"{where}: source_ref.heading manquant")
    for field in ("prompt", "explanation"):
        if not isinstance(q.get(field), str) or not q.get(field).strip():
            errors.append(f"{where}: {field} manquant")
    if "max_words" in q and not (isinstance(q["max_words"], int) and q["max_words"] > 0):
        errors.append(f"{where}: max_words doit être un entier > 0")
    for name, text in _text_fields(q):
        check_text(text, f"{where} › {name}", errors, warnings)

    ans = q.get("answer")
    if not isinstance(ans, dict):
        errors.append(f"{where}: answer manquant")
        return
    opts = q.get("options")
    if t in ("single", "multi"):
        lo, hi = (3, 5) if t == "single" else (3, 6)
        if not isinstance(opts, list) or not (lo <= len(opts) <= hi):
            errors.append(f"{where}: {t} demande {lo} à {hi} options")
            return
        ids = [o.get("id") if isinstance(o, dict) else None for o in opts]
        if any(not isinstance(i, str) or not OPTION_ID.match(i) for i in ids) or len(set(ids)) != len(ids):
            errors.append(f"{where}: ids d'options invalides ou dupliqués (a, b, c…)")
        if any(not isinstance(o.get("text"), str) or not o.get("text").strip() for o in opts if isinstance(o, dict)):
            errors.append(f"{where}: option sans texte")
        texts = [" ".join(str(o.get("text", "")).casefold().split()) for o in opts if isinstance(o, dict)]
        if len(set(texts)) != len(texts):
            errors.append(f"{where}: options identiques")
        if t == "single":
            if ans.get("correct") not in ids:
                errors.append(f"{where}: answer.correct doit être l'id d'une option")
            correct = {ans.get("correct")}
        else:
            corr = ans.get("correct")
            if not isinstance(corr, list) or not corr or any(c not in ids for c in corr) or len(set(corr)) != len(corr):
                errors.append(f"{where}: answer.correct doit être une liste non vide d'ids d'options")
                return
            if len(corr) == len(ids):
                errors.append(f"{where}: multi où toutes les options sont justes (au moins une doit être fausse)")
            correct = set(corr)
        for k in (q.get("option_feedback") or {}):
            if k not in ids:
                errors.append(f"{where}: option_feedback pour une option inexistante {k!r}")
            elif k in correct:
                warnings.append(f"{where}: option_feedback sur une bonne réponse {k!r} (réservé aux distracteurs)")
        missing_fb = [i for i in ids if i not in correct and i not in (q.get("option_feedback") or {})]
        if missing_fb:
            warnings.append(f"{where}: pas d'option_feedback pour {', '.join(missing_fb)}")
    elif t == "tf":
        if not isinstance(ans.get("value"), bool):
            errors.append(f"{where}: answer.value doit être true ou false")
        vp = ans.get("verdict_points")
        if not _num(vp) or not (0 < vp <= pts):
            errors.append(f"{where}: answer.verdict_points doit être dans ]0, points]")
            return
        rest = pts - vp
        j = ans.get("justify")
        if rest > 1e-9:
            if not isinstance(j, dict):
                errors.append(f"{where}: points > verdict_points → answer.justify {{model_answer, rubric}} requis")
            else:
                _check_rubric(j, rest, where, errors)
                if "max_words" in j and not (isinstance(j["max_words"], int) and j["max_words"] > 0):
                    errors.append(f"{where}: justify.max_words doit être un entier > 0")
        elif j:
            errors.append(f"{where}: justify présent mais aucun point à lui attribuer (points = verdict_points)")
    elif t == "numeric":
        if not _num(ans.get("value")):
            errors.append(f"{where}: answer.value doit être un nombre")
        tol = ans.get("tolerance", 0)
        if not _num(tol) or tol < 0:
            errors.append(f"{where}: answer.tolerance doit être ≥ 0")
        if "relative" in ans and not isinstance(ans["relative"], bool):
            errors.append(f"{where}: answer.relative doit être un booléen")
    elif t == "open":
        _check_rubric(ans, pts, where, errors)


def _check_rubric(holder, expected, where, errors):
    if not isinstance(holder.get("model_answer"), str) or not holder["model_answer"].strip():
        errors.append(f"{where}: model_answer manquant")
    rub = holder.get("rubric")
    if not isinstance(rub, list) or not rub:
        errors.append(f"{where}: rubric doit être une liste non vide")
        return
    ids, total = [], 0.0
    for r in rub:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not RUBRIC_ID.match(r["id"]):
            errors.append(f"{where}: critère de barème sans id valide (r1, r2…)")
            continue
        if not _num(r.get("points")) or r["points"] <= 0:
            errors.append(f"{where}: critère {r['id']} : points > 0 requis")
            continue
        if not isinstance(r.get("criterion"), str) or not r["criterion"].strip():
            errors.append(f"{where}: critère {r['id']} sans libellé")
        ids.append(r["id"])
        total += r["points"]
    if len(set(ids)) != len(ids):
        errors.append(f"{where}: ids de critères dupliqués")
    if abs(total - expected) > 1e-6:
        errors.append(f"{where}: le barème totalise {total:g} pt au lieu de {expected:g}")


def _check_keywords(kws, where, errors):
    """Liste de mots-clés : chaînes non vides, ≤ 60 caractères, uniques sans tenir compte de la casse."""
    if not isinstance(kws, list):
        errors.append(f"{where} doit être une liste de chaînes")
        return
    seen = set()
    for k in kws:
        if not isinstance(k, str) or not k.strip():
            errors.append(f"{where} : mot-clé vide ou non textuel {k!r}")
            continue
        if len(k.strip()) > MAX_KEYWORD:
            errors.append(f"{where} : mot-clé trop long (> {MAX_KEYWORD} caractères) « {k[:30]}… »")
        key = k.strip().casefold()
        if key in seen:
            errors.append(f"{where} : mot-clé en double « {k.strip()} »")
        seen.add(key)


def _check_themes(quiz, concept_ids, errors, warnings):
    """Valide quiz.themes ; renvoie {theme_id: set(concepts)} des thèmes valides."""
    themes = quiz.get("themes")
    out = {}
    if themes is None or themes == []:
        warnings.append("pas de thématiques (themes)")
        return out
    if not isinstance(themes, list):
        errors.append("themes doit être une liste")
        return out
    owner = {}
    for t in themes:
        if not isinstance(t, dict) or not isinstance(t.get("id"), str) or not SLUG.match(t["id"]):
            errors.append(f"thème invalide {t.get('id') if isinstance(t, dict) else t!r} (id en kebab-case requis)")
            continue
        tid = t["id"]
        if tid in out:
            errors.append(f"thème dupliqué {tid}")
            continue
        if not isinstance(t.get("label"), str) or not t["label"].strip():
            errors.append(f"thème {tid} sans label")
        cs = t.get("concepts")
        out[tid] = set()
        if not isinstance(cs, list):
            errors.append(f"thème {tid} : concepts doit être une liste d'ids de concepts")
        else:
            if not cs:
                warnings.append(f"thème {tid} sans concepts")
            for c in cs:
                if not isinstance(c, str) or c not in concept_ids:
                    errors.append(f"thème {tid} : concept {c!r} non déclaré dans concepts[]")
                elif c in owner and owner[c] != tid:
                    errors.append(f"concept {c} dans deux thèmes ({owner[c]}, {tid})")
                else:
                    owner[c] = tid
                    out[tid].add(c)
        if "keywords" in t:
            _check_keywords(t["keywords"], f"thème {tid} › keywords", errors)
    for c in sorted(concept_ids - set(owner)):
        warnings.append(f"concept {c} déclaré dans aucun thème")
    return out


def validate(quiz, quiz_path=None, check_note=True):
    """(erreurs, avertissements, infos)."""
    errors, warnings, info = [], [], {}
    if not isinstance(quiz, dict):
        return ["le fichier doit contenir un objet JSON"], [], info
    if quiz.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version doit valoir {SCHEMA_VERSION}")
    if not isinstance(quiz.get("id"), str) or not SLUG.match(quiz["id"]):
        errors.append("id invalide (slug : ma1-corpstrat-w01)")
    if not isinstance(quiz.get("revision"), int) or quiz["revision"] < 1:
        errors.append("revision doit être un entier ≥ 1")
    for f in ("title", "language", "created_at"):
        if not isinstance(quiz.get(f), str) or not quiz[f].strip():
            errors.append(f"{f} manquant")
    course = quiz.get("course")
    if not isinstance(course, dict) or not all(isinstance(course.get(k), str) and course[k] for k in ("id", "name", "dir")):
        errors.append("course {id, name, dir} incomplet")
    scope = quiz.get("scope")
    if not isinstance(scope, dict) or not isinstance(scope.get("label"), str) or not isinstance(scope.get("weeks"), list):
        errors.append("scope {label, weeks} incomplet")
    src = quiz.get("source")
    if not isinstance(src, dict) or not src.get("note") or not isinstance(src.get("ranges"), list) or not src.get("sha256"):
        errors.append("source {note, ranges, sha256} incomplet")
    if not isinstance(quiz.get("errata", []), list):
        errors.append("errata doit être une liste")

    concepts = quiz.get("concepts")
    concept_ids = set()
    if not isinstance(concepts, list) or not concepts:
        errors.append("concepts doit être une liste non vide")
    else:
        for c in concepts:
            if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not SLUG.match(c["id"]):
                errors.append(f"concept invalide {c!r} (id en kebab-case requis)")
                continue
            if c["id"] in concept_ids:
                errors.append(f"concept dupliqué {c['id']}")
            if not isinstance(c.get("label"), str) or not c["label"].strip():
                errors.append(f"concept {c['id']} sans label")
            concept_ids.add(c["id"])

    kws = quiz.get("keywords")
    if kws is None or kws == []:
        warnings.append("pas de mots-clés (keywords)")
    else:
        n_err = len(errors)
        _check_keywords(kws, "keywords", errors)
        if len(errors) == n_err and not (5 <= len(kws) <= 20):
            warnings.append(f"keywords : {len(kws)} mot(s)-clé(s) (viser 5 à 20)")
    theme_map = _check_themes(quiz, concept_ids, errors, warnings)
    has_themes = isinstance(quiz.get("themes"), list) and bool(quiz["themes"])

    parts = quiz.get("parts")
    if not isinstance(parts, list) or [p.get("key") for p in parts if isinstance(p, dict)] != list(PARTS):
        errors.append("parts doit contenir exactement [core, deep] dans cet ordre")
    else:
        for p in parts:
            if not isinstance(p.get("title"), str) or not p["title"].strip():
                errors.append(f"part {p.get('key')} sans titre")

    questions = quiz.get("questions")
    if not isinstance(questions, list) or not questions:
        errors.append("questions doit être une liste non vide")
        return errors, warnings, info
    seen = set()
    for q in questions:
        validate_question(q, concept_ids, errors, warnings)
        if isinstance(q, dict) and isinstance(q.get("id"), str):
            if q["id"] in seen:
                errors.append(f"id de question dupliqué {q['id']}")
            seen.add(q["id"])
    qs = [q for q in questions if isinstance(q, dict) and q.get("type") in TYPES and _num(q.get("points"))]

    # thématiques des questions
    for q in questions:
        if not isinstance(q, dict):
            continue
        where, th = f"question {q.get('id') or '?'}", q.get("theme")
        if th is None:
            if has_themes:
                errors.append(f"{where}: theme manquant (id d'un thème de themes[])")
            continue
        if not isinstance(th, str) or th not in theme_map:
            errors.append(f"{where}: thème inconnu {th!r} (non déclaré dans themes[])")
            continue
        cs = q.get("concepts") if isinstance(q.get("concepts"), list) else []
        outside = [c for c in cs if isinstance(c, str) and c not in theme_map[th]]
        if outside and q.get("skill") != "synthesize":
            warnings.append(f"{where}: concept(s) {', '.join(outside)} hors du thème {th} (réservé aux questions synthesize)")

    # ordre et répartition
    for part in PARTS:
        pq = [q for q in qs if q.get("part") == part]
        if not pq:
            errors.append(f"aucune question dans la partie {part}")
    order = [q.get("part") for q in qs]
    if order != sorted(order, key=PARTS.index):
        errors.append("les questions core doivent précéder les questions deep")
    total = sum(q["points"] for q in qs) or 1
    deep_pts = sum(q["points"] for q in qs if q.get("part") == "deep")
    reasoning_pts = sum(rubric_max(q) + (auto_max(q) if q.get("type") == "tf" and rubric_max(q) > 0 else 0)
                        for q in qs if q.get("part") == "deep")
    if deep_pts / total < 0.45:
        warnings.append(f"la partie deep ne pèse que {100 * deep_pts / total:.0f} % des points (viser 55–60 %)")
    if deep_pts and reasoning_pts / deep_pts < 0.5:
        warnings.append(f"partie deep : seulement {100 * reasoning_pts / deep_pts:.0f} % des points en questions ouvertes ou justifiées (viser ≥ 50 %)")
    for q in qs:
        if q.get("part") == "deep" and q.get("skill") in ("define", "recognize"):
            warnings.append(f"question {q.get('id')}: skill {q.get('skill')} en partie deep — question de restitution ?")

    # biais de la clé
    singles = [q for q in qs if q.get("type") == "single" and isinstance(q.get("options"), list)]
    if len(singles) >= 5:
        pos = {}
        longest = 0
        for q in singles:
            ids = [o.get("id") for o in q["options"]]
            corr = (q.get("answer") or {}).get("correct")
            if corr in ids:
                pos[ids.index(corr)] = pos.get(ids.index(corr), 0) + 1
                lens = [len(o.get("text", "")) for o in q["options"]]
                c_len = lens[ids.index(corr)]
                if all(c_len > l for i, l in enumerate(lens) if i != ids.index(corr)):
                    longest += 1
        if pos and max(pos.values()) / len(singles) > 0.4:
            p = max(pos, key=pos.get)
            warnings.append(f"biais de position : la bonne réponse est l'option n°{p + 1} dans {pos[p]}/{len(singles)} QCM")
        if longest / len(singles) > 0.5:
            warnings.append(f"biais de longueur : la bonne réponse est strictement la plus longue dans {longest}/{len(singles)} QCM")
    tfs = [q for q in qs if q.get("type") == "tf" and isinstance((q.get("answer") or {}).get("value"), bool)]
    if len(tfs) >= 4:
        n_true = sum(1 for q in tfs if q["answer"]["value"])
        share = max(n_true, len(tfs) - n_true) / len(tfs)
        if share > 0.7:
            warnings.append(f"biais vrai/faux : {max(n_true, len(tfs) - n_true)}/{len(tfs)} verdicts identiques")
    used = {c for q in qs if isinstance(q.get("concepts"), list) for c in q["concepts"] if isinstance(c, str)}
    for c in sorted(concept_ids - used):
        warnings.append(f"concept {c} déclaré mais utilisé par aucune question")
    used_themes = {q.get("theme") for q in questions if isinstance(q, dict) and isinstance(q.get("theme"), str)}
    for tid in theme_map:
        if tid not in used_themes:
            warnings.append(f"thème {tid} utilisé par aucune question")

    info["counts"] = {p: sum(1 for q in qs if q.get("part") == p) for p in PARTS}
    info["points"] = {p: sum(q["points"] for q in qs if q.get("part") == p) for p in PARTS}
    info["minutes"] = estimate_minutes(quiz)
    info["themes"] = len(theme_map)
    info["keywords"] = len(kws) if isinstance(kws, list) else 0

    # note source : titres, couverture, hash
    if check_note and isinstance(src, dict) and isinstance(src.get("ranges"), list):
        note = note_path_of(quiz)
        if not note or not note.is_file():
            warnings.append(f"note source introuvable ({note}) : titres et couverture non vérifiés")
        else:
            lines = note.read_text(encoding="utf-8").splitlines()
            try:
                ranges = [tuple(r) for r in src["ranges"]]
                resolve_ranges(lines, None, ranges)
            except (ValueError, TypeError) as exc:
                errors.append(f"source.ranges : {exc}")
                ranges = None
            if ranges:
                if sha256_text(section_text(lines, ranges)) != src.get("sha256"):
                    warnings.append("la section de la note a changé depuis la génération du quiz (sha256 différent)")
                sections, _ = outline(lines, ranges)
                covered = set()
                for q in qs:
                    for h in ref_headings(q.get("source_ref")):
                        hits = match_heading(sections, h)
                        if not hits:
                            errors.append(f"question {q.get('id')}: source_ref « {h} » ne correspond à aucun titre de la section")
                        elif len(hits) > 1:
                            errors.append(f"question {q.get('id')}: source_ref « {h} » est ambigu ({len(hits)} titres) — préciser le chemin « Parent › Titre »")
                        else:
                            covered.add(hits[0]["line"])
                skipped = set()
                for s in (quiz.get("coverage") or {}).get("skipped", []):
                    h = s.get("heading") if isinstance(s, dict) else None
                    hits = match_heading(sections, h) if isinstance(h, str) else []
                    if len(hits) != 1:
                        warnings.append(f"coverage.skipped : « {h} » ne correspond pas à un titre unique")
                    elif not (isinstance(s.get("reason"), str) and s["reason"].strip()):
                        warnings.append(f"coverage.skipped : « {h} » sans motif")
                    else:
                        skipped.add(hits[0]["line"])
                must = [s for s in sections if s["must_cover"]]
                uncovered = [s for s in must if s["line"] not in covered and s["line"] not in skipped]
                for s in uncovered:
                    warnings.append(f"section non couverte : « {' › '.join(s['path'])} » (l.{s['line']}) — ajouter une question ou la déclarer dans coverage.skipped")
                info["coverage"] = {"leaves": len(must), "covered": len([s for s in must if s["line"] in covered]),
                                    "skipped": len([s for s in must if s["line"] in skipped and s["line"] not in covered])}

    # compatibilité avec les tentatives existantes
    if quiz_path:
        by_id = {q.get("id"): q for q in qs}
        for ap in attempt_paths(Path(quiz_path).parent):
            try:
                att = load_json(ap)
            except ValueError as exc:
                warnings.append(str(exc))
                continue
            for qid, a in (att.get("answers") or {}).items():
                q = by_id.get(qid)
                if not q:
                    errors.append(f"tentative {ap.name} : la question {qid} a disparu du quiz")
                    continue
                opt_ids = {o.get("id") for o in q.get("options") or []}
                chosen = ([a.get("choice")] if a.get("choice") else []) + list(a.get("choices") or [])
                for c in chosen:
                    if c not in opt_ids:
                        errors.append(f"tentative {ap.name} : option {qid}/{c} a disparu du quiz")
    return errors, warnings, info


def estimate_minutes(quiz, parts=None):
    keys = parse_parts(parts)
    m = 0.0
    for q in quiz.get("questions") or []:
        if not isinstance(q, dict) or q.get("part") not in keys:
            continue
        t, deep = q.get("type"), q.get("part") == "deep"
        if t == "single":
            m += 1.5 if deep else 1
        elif t == "multi":
            m += 2.5 if deep else 1.5
        elif t == "tf":
            m += 3 if rubric_max(q) > 0 else 1
        elif t == "numeric":
            m += 4 if deep else 3
        elif t == "open":
            m += 7 if deep else 3
    return int(5 * math.ceil(m / 5)) if m else 0


def part_summary(quiz):
    """{core: {questions, points, minutes}, deep: {…}} (points arrondis à 0,01)."""
    out = {}
    for p in PARTS:
        qs = [q for q in quiz.get("questions") or [] if isinstance(q, dict) and q.get("part") == p]
        out[p] = {"questions": len(qs), "points": round(sum(float(q["points"]) for q in qs if _num(q.get("points"))), 2),
                  "minutes": estimate_minutes(quiz, [p])}
    return out


# --------------------------------------------------------------------------- notation

def is_answered(q, a):
    """Miroir de isAnswered (app.js) : la question a-t-elle une réponse exploitable ?"""
    if not isinstance(a, dict):
        return False
    t = q.get("type")
    if t == "single":
        return bool(a.get("choice"))
    if t == "multi":
        return isinstance(a.get("choices"), list) and len(a["choices"]) > 0
    if t == "tf":
        return isinstance(a.get("value"), bool)
    if t == "numeric":
        return bool(str(a.get("raw") or "").strip())
    if t == "open":
        return bool(str(a.get("text") or "").strip())
    return False


def scope_questions(quiz, parts):
    keys = parse_parts(parts)
    return [q for q in quiz.get("questions") or [] if isinstance(q, dict) and q.get("part") in keys]


def answered_count(quiz, attempt):
    """Nombre de questions du périmètre de la tentative qui ont une réponse."""
    answers = attempt.get("answers") or {}
    if not isinstance(answers, dict):
        return 0
    return sum(1 for q in scope_questions(quiz, attempt_parts(attempt)) if is_answered(q, answers.get(q.get("id"))))


def answered_by_part(quiz, attempt):
    """{partie: nombre de questions répondues} pour chaque partie du périmètre de la tentative."""
    answers = attempt.get("answers") or {}
    if not isinstance(answers, dict):
        answers = {}
    return {k: sum(1 for q in scope_questions(quiz, [k]) if is_answered(q, answers.get(q.get("id"))))
            for k in attempt_parts(attempt)}


def parse_number(raw):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw) if math.isfinite(raw) else None
    if not isinstance(raw, str):
        return None
    s = raw.strip().replace("−", "-").replace(" ", "").replace(" ", "").replace(" ", "")
    s = s.rstrip("%").strip()
    if "," in s and "." in s:
        s = s.replace(",", "")
    elif s.count(",") == 1:
        s = s.replace(",", ".")
    m = re.fullmatch(r"([-+]?\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)", s)
    try:
        if m:
            den = float(m.group(2))
            return float(m.group(1)) / den if den else None
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def sanitize_answers(quiz, raw, parts=None):
    """Garde uniquement des réponses bien formées pour des questions existantes du périmètre."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for q in scope_questions(quiz, parts):
        a = raw.get(q.get("id"))
        if not isinstance(a, dict):
            continue
        t = q.get("type")
        opt_ids = [o.get("id") for o in q.get("options") or []]
        clean = {}
        if t == "single" and a.get("choice") in opt_ids:
            clean["choice"] = a["choice"]
        elif t == "multi" and isinstance(a.get("choices"), list):
            ch = [c for c in opt_ids if c in a["choices"]]
            if ch:
                clean["choices"] = ch
        elif t == "tf":
            if isinstance(a.get("value"), bool):
                clean["value"] = a["value"]
            if isinstance(a.get("text"), str) and a["text"].strip():
                clean["text"] = a["text"][:MAX_TEXT]
        elif t == "numeric" and isinstance(a.get("raw"), (str, int, float)) and str(a["raw"]).strip():
            clean["raw"] = str(a["raw"])[:100]
            clean["value"] = parse_number(clean["raw"])
        elif t == "open" and isinstance(a.get("text"), str) and a["text"].strip():
            clean["text"] = a["text"][:MAX_TEXT]
        if clean:
            out[q["id"]] = clean
    return out


def sanitize_hints(quiz, raw, parts=None):
    """{qid: nombre d'indices} : qid du périmètre, entiers 1..99 (booléens refusés) ; le reste est ignoré."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for q in scope_questions(quiz, parts):
        n = raw.get(q.get("id"))
        if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 99:
            out[q["id"]] = n
    return out


def auto_grade(q, a):
    """Portion automatique : {'score', 'correct'} ou None si la question n'a pas de portion auto."""
    t = q.get("type")
    ans = q.get("answer") or {}
    a = a or {}
    pts = float(q.get("points", 0))
    if t == "single":
        ok = a.get("choice") == ans.get("correct")
        return {"score": pts if ok else 0.0, "correct": ok}
    if t == "multi":
        opt_ids = [o.get("id") for o in q.get("options") or []]
        c = set(ans.get("correct") or [])
        w = set(opt_ids) - c
        chosen = set(a.get("choices") or [])
        tp, fp = len(chosen & c), len(chosen & w)
        frac = max(0.0, tp / len(c) - (fp / len(w) if w else 0.0)) if c else 0.0
        return {"score": round(pts * frac, 2), "correct": chosen == c}
    if t == "numeric":
        v = a.get("value")
        if v is None and "raw" in a:
            v = parse_number(a["raw"])
        target, tol = float(ans.get("value", 0)), float(ans.get("tolerance", 0))
        if ans.get("relative"):
            tol = tol * abs(target)
        ok = v is not None and abs(v - target) <= tol + 1e-12
        return {"score": pts if ok else 0.0, "correct": ok}
    if t == "tf":
        vp = float(ans.get("verdict_points", pts))
        ok = isinstance(a.get("value"), bool) and a.get("value") == ans.get("value")
        return {"score": vp if ok else 0.0, "correct": ok}
    return None


def partial_credits(q, criteria, partial, strict=True, qid=None):
    """Crédits partiels d'une question : {id: crédit} dans l'ordre du barème, crédit dans ]0,1[.

    `partial` est la table `claude.partial` / `review.questions.<qid>.partial` ({id du barème: crédit}) ; `criteria`
    liste les critères pleinement remplis. strict=True (écriture : `apply_*`, `rubric_score`) : ValueError si ce n'est
    pas un objet, si un id n'est pas au barème, si un crédit n'est pas un nombre de ]0,1[ ou si un id figure aussi
    dans `criteria`. strict=False (lecture d'une tentative déjà sur le disque : `compute`, stats) : les entrées
    invalides sont ignorées, `criteria` l'emporte sur `partial`, jamais d'exception."""
    if partial is None:
        return {}
    where = qid or q.get("id") or "?"
    if not isinstance(partial, dict):
        if strict:
            raise ValueError(f"{where}: partial doit être un objet {{critère: crédit}}")
        return {}
    valid = [r["id"] for r in rubric_of(q)]
    full = set(criteria) if isinstance(criteria, list) else set()
    out = {}
    for rid, credit in partial.items():
        problem = None
        if rid not in valid:
            problem = f"critère {rid!r} inconnu dans partial (valides : {sorted(valid)})"
        elif not (_num(credit) and 0 < credit < 1):
            problem = f"crédit partiel invalide {credit!r} pour {rid} (un nombre strictement entre 0 et 1)"
        elif rid in full:
            problem = f"{rid} est à la fois dans criteria et dans partial"
        if problem:
            if strict:
                raise ValueError(f"{where}: {problem}")
            continue
        out[rid] = float(credit)
    return {rid: out[rid] for rid in valid if rid in out}


def rubric_score(q, criteria, partial=None):
    """Points du barème : Σ points × crédit (1 pour `criteria`, le crédit pour `partial`), arrondi à 0,01.

    Sans `partial`, strictement le calcul d'avant (ids inconnus de `criteria` ignorés). Avec `partial` :
    ValueError s'il est invalide (voir `partial_credits`)."""
    pts = {r["id"]: float(r["points"]) for r in rubric_of(q)}
    total = sum(pts[c] for c in set(criteria or []) if c in pts)
    if partial:
        total += sum(pts[rid] * credit for rid, credit in partial_credits(q, criteria, partial).items())
    return round(total, 2)


def layer_score(q, layer):
    """Points du barème d'une couche (`claude` ou `self`) lue sur le disque : jamais d'exception, un `partial`
    illisible est ignoré (une tentative éditée à la main ne doit pas faire tomber `compute`, l'index ni les stats)."""
    criteria = layer.get("criteria")
    return rubric_score(q, criteria, partial_credits(q, criteria, layer.get("partial"), strict=False))


def rubric_credits(q, layer):
    """{id du barème: crédit} d'une couche : 1 (critère plein), crédit partiel (0,5…) ou 0, pour chaque critère."""
    criteria = layer.get("criteria") if isinstance(layer.get("criteria"), list) else []
    partial = partial_credits(q, criteria, layer.get("partial"), strict=False)
    return {r["id"]: (1 if r["id"] in criteria else partial.get(r["id"], 0)) for r in rubric_of(q)}


def question_result(q, answer, layers):
    """Score effectif d'une question à partir des couches auto / self / claude.

    Priorité pour la portion barème : claude (critères pleins + crédits partiels `partial`) > self (critères
    binaires, anciennes tentatives). Pour une question à barème, `rubric_credit` donne {critère: 1 | crédit | 0}
    (tout à 0 si plafonnée ou vide), ou None tant que la portion est en attente."""
    layers = layers or {}
    claude, self_ = layers.get("claude") or {}, layers.get("self") or {}
    amax, rmax = auto_max(q), rubric_max(q)
    res = {"max": amax + rmax, "auto_max": amax, "rubric_max": rmax, "pending": 0.0, "rubric_by": None}
    auto_score = 0.0
    if amax > 0:
        auto = auto_grade(q, answer)
        auto_score = auto["score"]
        res["correct"] = auto["correct"]
        ov = claude.get("override_auto")
        if isinstance(ov, dict) and _num(ov.get("score")):
            auto_score = max(0.0, min(amax, float(ov["score"])))
            res["auto_overridden"] = True
    res["auto_score"] = auto_score
    rub = None
    if rmax > 0:
        text = (answer or {}).get("text", "")
        credit = {r["id"]: 0 for r in rubric_of(q)}
        if q.get("type") == "tf" and auto_score <= 0:
            rub, res["rubric_by"] = 0.0, "cap"
        elif isinstance(claude.get("criteria"), list):
            rub, res["rubric_by"] = layer_score(q, claude), "claude"
            credit = rubric_credits(q, claude)
        elif isinstance(self_.get("criteria"), list):
            rub, res["rubric_by"] = rubric_score(q, self_["criteria"]), "self"   # la couche self reste binaire
            credit = rubric_credits(q, {"criteria": self_["criteria"]})
        elif not (isinstance(text, str) and text.strip()):
            rub, res["rubric_by"] = 0.0, "empty"
        else:
            res["pending"] = rmax
            credit = None
        res["rubric_credit"] = credit
    res["rubric_score"] = rub
    res["score"] = round(auto_score + (rub or 0.0), 2)
    return res


def compute(quiz, attempt):
    """Recalcule les couches auto, les totaux et le statut (en place), sur le périmètre parts. Renvoie attempt."""
    answers = attempt.get("answers") or {}
    grading = attempt.setdefault("grading", {})
    keys = attempt_parts(attempt)
    scope = scope_questions(quiz, keys)
    totals = {"score": 0.0, "max": 0.0, "pending_points": 0.0,
              "by_part": {p: {"score": 0.0, "max": 0.0, "pending": 0.0} for p in keys},
              "by_theme": {}, "by_concept": {}, "calibration": {"questions": 0, "self": 0.0, "claude": 0.0, "max": 0.0}}
    all_rubric_graded = True
    has_claude = False
    for q in scope:
        qid = q["id"]
        layers = grading.setdefault(qid, {})
        a = answers.get(qid)
        auto = auto_grade(q, a)
        if auto is not None:
            layers["auto"] = auto
        else:
            layers.pop("auto", None)
        r = question_result(q, a, layers)
        layers["result"] = {k: r[k] for k in ("score", "max", "pending", "rubric_by", "rubric_credit") if k in r}
        totals["score"] += r["score"]
        totals["max"] += r["max"]
        totals["pending_points"] += r["pending"]
        bp = totals["by_part"][q["part"]]
        bp["score"] += r["score"]
        bp["max"] += r["max"]
        bp["pending"] += r["pending"]
        th = q["theme"] if isinstance(q.get("theme"), str) and q["theme"] else "_autres"
        buckets = [totals["by_theme"].setdefault(th, {"score": 0.0, "max": 0.0, "pending": 0.0})]
        buckets += [totals["by_concept"].setdefault(c, {"score": 0.0, "max": 0.0, "pending": 0.0}) for c in q.get("concepts") or []]
        for bucket in buckets:
            bucket["score"] += r["score"]
            bucket["max"] += r["max"]
            bucket["pending"] += r["pending"]
        if r["pending"] > 0:
            all_rubric_graded = False
        if "claude" in layers:
            has_claude = True
        if isinstance((layers.get("self") or {}).get("criteria"), list) and isinstance((layers.get("claude") or {}).get("criteria"), list):
            cal = totals["calibration"]
            cal["questions"] += 1
            cal["self"] += rubric_score(q, layers["self"]["criteria"])
            cal["claude"] += layer_score(q, layers["claude"])
            cal["max"] += r["rubric_max"]
    qids = {q["id"] for q in scope}
    for qid in list(grading):
        if qid not in qids:
            grading.pop(qid)
    order = [t.get("id") for t in quiz.get("themes") or [] if isinstance(t, dict)]
    totals["by_theme"] = dict(sorted(totals["by_theme"].items(),
                                     key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order)))

    def rnd(d):
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 2)
            elif isinstance(v, dict):
                rnd(v)
    rnd(totals)
    totals["percent"] = round(100 * totals["score"] / totals["max"], 1) if totals["max"] else 0.0
    for bp in totals["by_part"].values():
        bp["percent"] = round(100 * bp["score"] / bp["max"], 1) if bp["max"] else 0.0
    attempt["totals"] = totals
    if has_claude or attempt.get("claude_review"):
        attempt["status"] = "reviewed"
    elif all_rubric_graded:
        attempt["status"] = "self_graded"
    else:
        attempt["status"] = "submitted"
    return attempt


ACTIVE_MAX_S = 86_400        # un jour : plafond d'un temps actif accepté (active_s) ou lu (attempt_time)
LEGACY_MAX_S = 10_800        # 3 h : au-delà, une durée mur-à-mur d'ancienne tentative n'est pas un temps de travail


def sanitize_active_s(value):
    """Temps actif envoyé par la page (secondes) : entier ≥ 0, plafonné à ACTIVE_MAX_S ; None si absent ou invalide
    (booléen, chaîne, flottant, négatif : on retombe alors sur la durée mur-à-mur)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return min(value, ACTIVE_MAX_S)


def new_attempt(quiz, quiz_path, raw_answers, started_at=None, submitted_at=None, parts=None, hints=None, active_s=None):
    """Nouvelle tentative. `active_s` (temps passé page ouverte, mesuré par le navigateur) valide → duration_s = active_s
    et duration_kind = "active" ; sinon (ancien client) duration_s = submitted_at − started_at, sans duration_kind."""
    parts = parse_parts(parts)
    answers = sanitize_answers(quiz, raw_answers, parts)
    submitted = submitted_at or now_iso()
    duration = None
    try:
        if started_at:
            duration = max(0, int((datetime.fromisoformat(submitted) - datetime.fromisoformat(started_at)).total_seconds()))
    except (TypeError, ValueError):
        started_at = None
    active = sanitize_active_s(active_s)
    if active is not None:
        duration = active
    attempt = {
        "schema_version": SCHEMA_VERSION,
        "attempt_id": None,
        "quiz_id": quiz["id"],
        "quiz_revision": quiz.get("revision", 1),
        "quiz_sha256": sha256_file(quiz_path),
        "started_at": started_at if isinstance(started_at, str) else None,
        "submitted_at": submitted,
        "duration_s": duration,
        **({"duration_kind": "active"} if active is not None else {}),
        "parts": parts,
        "hints": sanitize_hints(quiz, hints, parts),
        "status": "submitted",
        "answers": answers,
        "grading": {},
        "totals": {},
        "claude_review": None,
    }
    return compute(quiz, attempt)


def apply_self(quiz, attempt, grades):
    """grades = {qid: {'criteria': [...] | None}} ; ne touche que la couche self."""
    by_id = {q["id"]: q for q in quiz.get("questions") or []}
    keys = attempt_parts(attempt)
    if not isinstance(grades, dict):
        raise ValueError("grades doit être un objet")
    for qid, g in grades.items():
        q = by_id.get(qid)
        if q and q.get("part") not in keys:
            raise ValueError(f"{qid}: question hors du périmètre de la tentative ({', '.join(PART_LABELS[k] for k in keys)})")
        if not q or rubric_max(q) <= 0:
            raise ValueError(f"{qid}: pas de barème pour cette question")
        layers = attempt.setdefault("grading", {}).setdefault(qid, {})
        crit = g.get("criteria") if isinstance(g, dict) else None
        if crit is None:
            layers.pop("self", None)
            continue
        valid = {r["id"] for r in rubric_of(q)}
        if not isinstance(crit, list) or any(c not in valid for c in crit):
            raise ValueError(f"{qid}: critères invalides")
        crit = [r["id"] for r in rubric_of(q) if r["id"] in crit]
        layers["self"] = {"criteria": crit, "score": rubric_score(q, crit), "at": now_iso()}
    return compute(quiz, attempt)


def _rubric_question(quiz, attempt, qid):
    """Question à barème du périmètre de la tentative (ValueError sinon)."""
    q = next((x for x in quiz.get("questions") or [] if x.get("id") == qid), None)
    keys = attempt_parts(attempt)
    if q and q.get("part") not in keys:
        raise ValueError(f"{qid}: question hors du périmètre de la tentative ({', '.join(PART_LABELS[k] for k in keys)})")
    if not q or rubric_max(q) <= 0:
        raise ValueError(f"{qid}: pas de barème pour cette question")
    return q


def apply_claude_question(quiz, attempt, qid, criteria, feedback, partial=None):
    """Note d'UNE question par Claude (correction automatique progressive) : couche claude de qid seulement,
    sans claude_review. Remplace une couche claude existante de cette question.

    `criteria` = critères pleinement remplis ; `partial` = {critère: crédit dans ]0,1[} pour les critères remplis à
    moitié (jamais un id déjà dans `criteria`). Le score vaut Σ points × crédit. `partial` n'est écrit que s'il est
    non vide : sans lui, la couche garde exactement l'ancienne forme."""
    q = _rubric_question(quiz, attempt, qid)
    valid = {r["id"] for r in rubric_of(q)}
    if not isinstance(criteria, list) or any(c not in valid for c in criteria):
        raise ValueError(f"{qid}: critères invalides {criteria!r} (valides : {sorted(valid)})")
    if not isinstance(feedback, str) or not feedback.strip():
        raise ValueError(f"{qid}: feedback vide")
    crit = [r["id"] for r in rubric_of(q) if r["id"] in criteria]
    part = partial_credits(q, crit, partial, qid=qid)
    layer = {"criteria": crit}
    if part:
        layer["partial"] = part
    layer.update(score=rubric_score(q, crit, part), feedback=feedback.strip(), at=now_iso())
    attempt.setdefault("grading", {}).setdefault(qid, {})["claude"] = layer
    return compute(quiz, attempt)


def apply_review(quiz, attempt, review):
    """Remplace intégralement la couche claude et claude_review (idempotent)."""
    errors = []
    if review.get("attempt_id") and review["attempt_id"] != attempt.get("attempt_id"):
        errors.append(f"review.attempt_id {review['attempt_id']} ≠ {attempt.get('attempt_id')}")
    by_id = {q["id"]: q for q in quiz.get("questions") or []}
    keys = attempt_parts(attempt)
    concept_ids = {c["id"] for c in quiz.get("concepts") or []}
    qrev = review.get("questions") or {}
    if not isinstance(qrev, dict):
        errors.append("review.questions doit être un objet {qid: {...}}")
        qrev = {}
    new_layers = {}
    for qid, r in qrev.items():
        q = by_id.get(qid)
        if not q:
            errors.append(f"{qid}: question inconnue")
            continue
        if q.get("part") not in keys:
            errors.append(f"{qid}: question hors du périmètre de la tentative ({', '.join(PART_LABELS[k] for k in keys)})")
            continue
        if not isinstance(r, dict):
            errors.append(f"{qid}: doit être un objet")
            continue
        layer = {"at": now_iso()}
        if "criteria" in r:
            valid = {x["id"] for x in rubric_of(q)}
            if rubric_max(q) <= 0:
                errors.append(f"{qid}: criteria sur une question sans barème")
            elif not isinstance(r["criteria"], list) or any(c not in valid for c in r["criteria"]):
                errors.append(f"{qid}: critères invalides {r['criteria']!r} (valides : {sorted(valid)})")
            else:
                layer["criteria"] = [x["id"] for x in rubric_of(q) if x["id"] in r["criteria"]]
                layer["score"] = rubric_score(q, layer["criteria"])
        if r.get("partial") is not None and r["partial"] != {}:
            if rubric_max(q) <= 0:
                errors.append(f"{qid}: partial sur une question sans barème")
            elif "criteria" not in r:
                errors.append(f"{qid}: partial sans criteria (donner aussi criteria, éventuellement vide)")
            elif isinstance(layer.get("criteria"), list):
                try:
                    part = partial_credits(q, layer["criteria"], r["partial"], qid=qid)
                    layer["partial"] = part
                    layer["score"] = rubric_score(q, layer["criteria"], part)
                    if layer["score"] > rubric_max(q) + 1e-9:
                        raise ValueError(f"{qid}: le barème dépasse {rubric_max(q):g} pt")
                except ValueError as exc:
                    layer.pop("partial", None)
                    errors.append(str(exc))
        if "override_auto" in r:
            ov = r["override_auto"]
            if auto_max(q) <= 0 or not isinstance(ov, dict) or not _num(ov.get("score")) \
                    or not (0 <= ov["score"] <= auto_max(q)) or not str(ov.get("reason", "")).strip():
                errors.append(f"{qid}: override_auto {{score ∈ [0, {auto_max(q):g}], reason}} invalide")
            else:
                layer["override_auto"] = {"score": float(ov["score"]), "reason": ov["reason"]}
        if "feedback" in r:
            if not isinstance(r["feedback"], str):
                errors.append(f"{qid}: feedback doit être une chaîne")
            else:
                layer["feedback"] = r["feedback"]
        new_layers[qid] = layer
    answers = attempt.get("answers") or {}
    for q in scope_questions(quiz, keys):
        a = answers.get(q["id"]) or {}
        if rubric_max(q) <= 0 or not str(a.get("text", "")).strip():
            continue
        capped = q.get("type") == "tf" and not (auto_grade(q, a) or {}).get("correct") \
            and "override_auto" not in (qrev.get(q["id"]) or {})
        if not capped and not isinstance((qrev.get(q["id"]) or {}).get("criteria"), list):
            errors.append(f"{q['id']}: question à barème répondue — la review doit donner criteria (liste, éventuellement vide)")
    for w in review.get("weak_concepts") or []:
        if not isinstance(w, dict) or w.get("concept") not in concept_ids:
            errors.append(f"weak_concepts : concept inconnu {w.get('concept') if isinstance(w, dict) else w!r}")
    if not isinstance(review.get("summary"), str) or not review["summary"].strip():
        errors.append("summary manquant")
    if errors:
        raise ValueError("\n".join(errors))
    for layers in attempt.setdefault("grading", {}).values():
        layers.pop("claude", None)
    for qid, layer in new_layers.items():
        attempt["grading"].setdefault(qid, {})["claude"] = layer
    attempt["claude_review"] = {
        "at": now_iso(),
        "quiz_revision": quiz.get("revision", 1),
        "summary": review["summary"],
        "strengths": review.get("strengths") or [],
        "weak_concepts": review.get("weak_concepts") or [],
        "next_steps": review.get("next_steps") or [],
    }
    return compute(quiz, attempt)


# --------------------------------------------------------------------------- vues

def student_view(quiz):
    """Quiz sans clé, explications, barèmes ni renvois à la note."""
    v = copy.deepcopy(quiz)
    for k in ("coverage", "errata"):
        v.pop(k, None)
    for q in v.get("questions") or []:
        ans = q.pop("answer", {}) or {}
        for k in ("explanation", "option_feedback", "source_ref", "concepts", "skill", "theme"):
            q.pop(k, None)
        if q.get("type") == "tf":
            j = ans.get("justify") or {}
            q["justify"] = rubric_max({**q, "answer": ans}) > 0
            if j.get("max_words"):
                q["max_words"] = j["max_words"]
        if q.get("type") == "numeric" and ans.get("unit"):
            q["unit"] = ans["unit"]
    v["themes"] = theme_labels(quiz)
    v["keywords"] = keywords_of(quiz)
    v["estimated_minutes"] = estimate_minutes(quiz)
    v["max_points"] = sum(q.get("points", 0) for q in quiz.get("questions") or [])
    v["part_summary"] = part_summary(quiz)
    return v


def theme_labels(quiz):
    themes = quiz.get("themes")
    return [{"id": t.get("id"), "label": t.get("label")} for t in themes if isinstance(t, dict)] if isinstance(themes, list) else []


def keywords_of(quiz):
    kws = quiz.get("keywords")
    return [k for k in kws if isinstance(k, str)] if isinstance(kws, list) else []


def hints_total(attempt):
    h = attempt.get("hints")
    return sum(n for n in h.values() if isinstance(n, int) and not isinstance(n, bool)) if isinstance(h, dict) else 0


def attempt_time(att):
    """Temps passé sur une tentative, en secondes entières, ou None si inconnu ou peu fiable.

    `duration_kind == "active"` : temps actif mesuré par la page (borné à ACTIVE_MAX_S). Tentative ancienne (sans
    duration_kind) : durée mur-à-mur submitted_at − started_at, qui compte aussi les jours où l'onglet est resté
    ouvert ; retenue seulement si elle ne dépasse pas LEGACY_MAX_S (3 h), sinon None. Les totaux (index, stats) et
    la page de résultats passent par cette fonction, jamais par duration_s brut."""
    if not isinstance(att, dict):
        return None
    d = att.get("duration_s")
    if isinstance(d, bool) or not isinstance(d, (int, float)) or not math.isfinite(d) or d < 0:
        return None
    d = int(round(d))
    if att.get("duration_kind") == "active":
        return min(d, ACTIVE_MAX_S)
    return d if d <= LEGACY_MAX_S else None


def quiz_changed(entry, attempt):
    """Le quiz a-t-il changé depuis la tentative (ni son sha256 d'origine, ni celui du dernier regrade) ?"""
    sha = sha256_file(entry["path"])
    return sha not in (attempt.get("quiz_sha256"), (attempt.get("regraded") or {}).get("quiz_sha256"))


def index(root=EPFL_ROOT):
    """Résumé JSON cours → quiz → tentatives (alimente l'index et la barre latérale de l'interface)."""
    courses = {}
    for entry in scan(root):
        quiz, qdir = entry["quiz"], entry["dir"]
        rel = str(qdir.relative_to(root))
        if quiz is None:
            key = str(qdir.parent.parent.relative_to(root))
            courses.setdefault(key, {"key": key, "name": key, "semester": None, "quizzes": []})["quizzes"].append(
                {"id": None, "dir": rel, "error": entry["error"], "attempts": []})
            continue
        course = quiz.get("course") or {}
        key = course.get("dir") or str(qdir.parent.parent.relative_to(root))
        c = courses.setdefault(key, {"key": key, "id": course.get("id"), "name": course.get("name") or key,
                                     "semester": course.get("semester"), "quizzes": []})
        attempts, time_total = [], 0
        for ap in attempt_paths(qdir):
            try:
                att = load_json(ap)
            except ValueError as exc:
                attempts.append({"file": ap.name, "error": str(exc)})
                continue
            t = att.get("totals") or {}
            time_s = attempt_time(att)
            time_total += time_s or 0
            attempts.append({
                "attempt_id": att.get("attempt_id"), "submitted_at": att.get("submitted_at"),
                "duration_s": att.get("duration_s"), "time_s": time_s, "status": att.get("status"),
                "score": t.get("score"), "max": t.get("max"), "percent": t.get("percent"),
                "pending_points": t.get("pending_points"),
                "by_part": t.get("by_part"), "quiz_revision": att.get("quiz_revision"),
                "parts": attempt_parts(att), "answered": answered_count(quiz, att),
                "answered_by_part": answered_by_part(quiz, att), "hints": hints_total(att),
            })
        try:
            errors, _, _ = validate(quiz, None, check_note=False)
        except (TypeError, AttributeError, KeyError, ValueError) as exc:  # quiz.json malformé : ne pas tuer l'index
            errors = [f"quiz illisible ({type(exc).__name__}: {exc}) — lancer quiz.py validate"]
        c["quizzes"].append({
            "id": quiz.get("id"), "dir": rel, "title": quiz.get("title"), "language": quiz.get("language"),
            "scope": quiz.get("scope"), "created_at": quiz.get("created_at"), "revision": quiz.get("revision"),
            "questions": len(quiz.get("questions") or []),
            "max_points": sum(q.get("points", 0) for q in quiz.get("questions") or [] if isinstance(q, dict)),
            "minutes": estimate_minutes(quiz), "note_status": note_status(quiz),
            "concepts": quiz.get("concepts") or [], "themes": theme_labels(quiz), "keywords": keywords_of(quiz),
            "part_summary": part_summary(quiz), "error": "; ".join(errors[:3]) if errors else None,
            "time_s": time_total, "attempts": attempts,
        })
    out = sorted(courses.values(), key=lambda c: (c.get("semester") or "~", c["name"]))
    for c in out:
        c["quizzes"].sort(key=lambda q: q.get("dir") or "")
    return {"schema_version": SCHEMA_VERSION, "root": str(root), "generated_at": now_iso(), "courses": out}


def find_quiz(root, quiz_id):
    for entry in scan(root):
        if entry["quiz"] and entry["quiz"].get("id") == quiz_id:
            return entry
    return None


def find_attempt(root, attempt_id):
    if not isinstance(attempt_id, str) or not ATTEMPT_ID.match(attempt_id):
        return None
    quiz_id, stem = attempt_id.split("@", 1)
    entry = find_quiz(root, quiz_id)
    if not entry:
        return None
    path = entry["dir"] / "attempts" / f"{stem}.json"
    return (entry, path) if path.is_file() else None


# --------------------------------------------------------------------------- cours (slug → dossier)

def _clean(x):
    """Texte non vide sans espaces autour, sinon None."""
    return x.strip() if isinstance(x, str) and x.strip() else None


def _under(path, root_real):
    """`path` résolu (liens symboliques suivis) s'il est sous `root_real` (déjà résolu), sinon None."""
    try:
        real = Path(path).resolve()
    except (OSError, RuntimeError):
        return None
    return real if real.is_relative_to(root_real) else None


def course_dir_of(root, entry_or_quiz):
    """Dossier du cours (celui qui contient `quizzes/`) d'une entrée de scan() ou d'un quiz (dict avec `id`) ;
    chemin absolu résolu, validé SOUS root, ou None (quiz inconnu, dossier hors de root)."""
    root_real = Path(root).resolve()
    if isinstance(entry_or_quiz, dict) and "dir" in entry_or_quiz and "path" in entry_or_quiz:
        entry = entry_or_quiz
    elif isinstance(entry_or_quiz, dict) and isinstance(entry_or_quiz.get("id"), str):
        entry = find_quiz(root, entry_or_quiz["id"])
    else:
        entry = None
    if not entry:
        return None
    quiz_dir = Path(entry["dir"])
    return _under(quiz_dir.parent.parent, root_real) if _under(quiz_dir.parent, root_real) else None


def find_course(root, slug):
    """Cours d'URL /c/<slug> : {key, id, name, semester, dir, quizzes_dir} ou None.

    Le slug est celui de stats.py (`course_slug`, champ `slug` de /api/stats) ; les cours sont regroupés comme stats.py
    (`course.dir` du quiz, sinon dossier du cours). `dir` (dossier du cours) et `quizzes_dir` sont déduits du CHEMIN
    scanné, jamais du texte de la requête, résolus et vérifiés sous root (un lien symbolique qui sort de root → ignoré)."""
    if not isinstance(slug, str) or not slug:
        return None
    root = Path(root)
    root_real = root.resolve()
    groups = {}
    for entry in scan(root):
        quiz = entry["quiz"]
        if not isinstance(quiz, dict):
            continue
        meta = quiz.get("course") if isinstance(quiz.get("course"), dict) else {}
        key = _clean(meta.get("dir")) or str(entry["dir"].parent.parent.relative_to(root))
        groups.setdefault(key, []).append((entry, meta))
    for key, members in groups.items():
        # plus récent d'abord, comme stats.py : le premier champ non vide gagne
        members.sort(key=lambda m: (str(m[0]["quiz"].get("created_at") or ""), str(m[0]["dir"])), reverse=True)

        def values(field):
            return list(dict.fromkeys(v for v in (_clean(m.get(field)) for _, m in members) if v))

        ids = values("id") or [slugify(key.rsplit("/", 1)[-1]) or key]
        semesters = values("semester") or [key.split("/")[0] if "/" in key else None]
        match = next(((sem, cid) for sem in semesters for cid in ids
                      if course_slug({"semester": sem, "id": cid}) == slug), None)
        if match is None:
            continue
        quizzes_dir = _under(members[-1][0]["dir"].parent, root_real)          # le plus ancien : ordre stable
        course_dir = _under(members[-1][0]["dir"].parent.parent, root_real)
        if quizzes_dir is None or course_dir is None:
            continue
        name = (values("name") or [key])[0]
        return {"key": key, "id": match[1], "name": name, "semester": match[0], "dir": course_dir,
                "quizzes_dir": quizzes_dir}
    return None


# --------------------------------------------------------------------------- corbeille

TRASH_DIR = ".trash"
TRASH_STAMP = re.compile(r"-(\d{8})-(\d{6})(?:-\d+)?$")      # suffixe « -<YYYYmmdd>-<HHMMSS>[-n] » d'un dossier de la corbeille


class QuizNotFound(LookupError):
    """Aucun quiz (ou aucun dossier de la corbeille) de ce nom."""


class QuizBusy(RuntimeError):
    """Une correction automatique est en cours sur une tentative du quiz : la déplacer ferait écrire dans le vide."""


def trash_quiz(root, quiz_id, busy=None, stamp=None):
    """Déplace le dossier d'un quiz vers `<quizzes du cours>/.trash/<dossier>-<YYYYmmdd-HHMMSS>/` ; renvoie
    {quiz_id, trashed_to (chemin relatif à root), attempts (nombre de tentatives emportées)}.

    Rien n'est supprimé (jamais de rmtree) : tentatives, quiz.json et rendus partent tels quels, la restauration est un
    simple déplacement en sens inverse (trash_restore, ou à la main). Le quiz est retrouvé par scan() : aucun chemin
    n'est construit à partir de `quiz_id`. `busy(attempt_id)` → vrai si une correction automatique tourne sur cette
    tentative : QuizBusy (le serveur répond 409). QuizNotFound si l'id est inconnu. À appeler sous le verrou d'écriture
    du serveur (WRITE_LOCK). Collision de nom (même seconde) : suffixe -2, -3…"""
    entry = find_quiz(root, quiz_id) if isinstance(quiz_id, str) and quiz_id else None
    if entry is None:
        raise QuizNotFound(quiz_id)
    root_real = Path(root).resolve()
    quiz_dir = Path(entry["dir"])
    quizzes_dir = quiz_dir.parent
    if _under(quiz_dir, root_real) is None or _under(quizzes_dir, root_real) is None:
        raise ValueError("dossier du quiz hors de la racine")
    paths = attempt_paths(quiz_dir)
    if busy is not None and any(busy(f"{quiz_id}@{ap.stem}") for ap in paths):
        raise QuizBusy(f"correction automatique en cours sur une tentative de {quiz_id}")
    trash = quizzes_dir / TRASH_DIR
    if trash.is_symlink() or (trash.exists() and not trash.is_dir()):
        raise ValueError(f"{TRASH_DIR} n'est pas un dossier")
    trash.mkdir(exist_ok=True)
    if _under(trash, root_real) is None:
        raise ValueError(f"{TRASH_DIR} hors de la racine")
    base = f"{quiz_dir.name}-{stamp or datetime.now().strftime('%Y%m%d-%H%M%S')}"
    for n in range(1, 1000):
        dest = trash / (base if n == 1 else f"{base}-{n}")
        try:
            dest.mkdir()                       # réserve le nom (échoue s'il existe) ; os.replace le remplace, vide
        except FileExistsError:
            continue
        break
    else:
        raise OSError(f"aucun nom libre dans {trash}")
    try:
        os.replace(quiz_dir, dest)
    except OSError:
        try:
            dest.rmdir()
        except OSError:
            pass
        raise
    return {"quiz_id": quiz_id, "trashed_to": os.path.relpath(dest, root), "attempts": len(paths)}


def trash_label(name):
    """Dossier d'origine d'un élément de la corbeille : son nom sans le suffixe d'horodatage."""
    return TRASH_STAMP.sub("", name) or name


def trash_ls(root):
    """Quiz de la corbeille de tous les cours : [{name, label, dir, quiz_id, title, attempts, trashed_at}], triés par
    cours puis nom. `dir` = dossier de l'élément ; `trashed_at` = « YYYY-MM-DD HH:MM:SS » lu dans le nom, ou None."""
    root = Path(root)
    found = set(root.glob(f"*/quizzes/{TRASH_DIR}/*")) | set(root.glob(f"*/*/quizzes/{TRASH_DIR}/*"))
    out = []
    for d in sorted(found):
        if d.is_symlink() or not d.is_dir():
            continue
        quiz = None
        try:
            quiz = load_json(d / "quiz.json")
        except (ValueError, OSError):
            pass
        quiz = quiz if isinstance(quiz, dict) else {}
        m = TRASH_STAMP.search(d.name)
        when = None
        if m:
            try:
                when = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
        out.append({"name": d.name, "label": trash_label(d.name), "dir": d, "quiz_id": quiz.get("id"),
                    "title": quiz.get("title"), "attempts": len(attempt_paths(d)), "trashed_at": when})
    return out


def trash_restore(root, name):
    """Remet un élément de la corbeille (nom exact, cf. trash_ls) dans `quizzes/` sous son nom d'origine ; renvoie
    {quiz_id, restored_to}. QuizNotFound si le nom est inconnu ; ValueError si le dossier d'origine existe déjà, si le
    quiz.json est absent ou si l'id est déjà pris par un autre quiz (le déplacement n'écrase jamais rien)."""
    matches = [e for e in trash_ls(root) if e["name"] == name]
    if not matches:
        raise QuizNotFound(name)
    if len(matches) > 1:
        raise ValueError(f"« {name} » existe dans plusieurs cours : " + ", ".join(os.path.relpath(e["dir"], root) for e in matches))
    e = matches[0]
    if not (e["dir"] / "quiz.json").is_file():
        raise ValueError(f"{name} : pas de quiz.json, ce n'est pas un quiz déplacé")
    dest = e["dir"].parent.parent / e["label"]
    if is_reserved_label(e["label"]):
        raise ValueError(f"nom d'origine « {e['label']} » réservé")
    if os.path.lexists(dest):
        raise ValueError(f"{os.path.relpath(dest, root)} existe déjà : renommer ou déplacer ce dossier d'abord")
    if e["quiz_id"] and find_quiz(root, e["quiz_id"]):
        raise ValueError(f"un autre quiz porte déjà l'id {e['quiz_id']}")
    os.rename(e["dir"], dest)
    return {"quiz_id": e["quiz_id"], "restored_to": os.path.relpath(dest, root)}
