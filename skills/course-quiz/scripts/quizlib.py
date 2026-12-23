"""Bibliothèque du skill course-quiz : notes, localisation, validation, notation, stockage.

Toute la logique métier vit ici (le CLI `quiz.py` et le serveur `serve.py` ne font qu'appeler).
Python standard uniquement.
"""
import copy
import difflib
import functools
import hashlib
import json
import math
import os
import re
import threading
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
# Noms de dossier de <cours>/quizzes/ qui ne sont PAS des quiz : slides (PDF copiés), notes (Markdown de l'étudiant),
# corbeille, cheat sheet et son historique. Jamais un label de quiz ; tout nom qui commence par « . » ou « cheatsheet »
# l'est aussi.
RESERVED_LABELS = {"slides", "notes", ".trash", "cheatsheet", ".cheatsheet-history"}
# Format de contenu d'un quiz (champ facultatif `quiz.content_style`, schema.md) : 2 = nouveaux quiz (explication complète
# qui remplace la réponse modèle à l'affichage, aucune question sur une image des slides) ; absent ou 1 = ancien format.
CONTENT_STYLE = 2
CONTENT_STYLES = (1, CONTENT_STYLE)


def is_reserved_label(label):
    """Vrai si `label` ne peut pas nommer un quiz : nom réservé (RESERVED_LABELS, sans tenir compte de la casse),
    ou commençant par « . » ou « cheatsheet »."""
    if not isinstance(label, str):
        return False
    name = label.casefold()
    return name in RESERVED_LABELS or name.startswith(".") or name.startswith("cheatsheet")


MAX_LABEL = 64


def check_label(label):
    """Refuse (ValueError en français) un label de quiz invalide ou réservé ; renvoie le label sinon.

    Un label nomme UN SEUL dossier sous quizzes/ : ni séparateur (`/`, `\\`), ni `.` / `..`, ni caractère de contrôle
    (octet nul compris), ni caractère invisible ou non imprimable (U+200B, U+202E, espace insécable… : « slides\u200b » ne
    doit pas ressembler au nom réservé), ni espace ou point en bordure, non vide, ≤ MAX_LABEL caractères, avec au moins une
    lettre ou un chiffre (l'id du quiz en dérive par slugify). La réservation (RESERVED_LABELS, « . » initial, cheatsheet…) se teste
    ensuite sur ce composant unique, sans tenir compte de la casse : « a/slides » ou « x/../y » ne la contournent plus."""
    if not isinstance(label, str):
        raise ValueError(f"label invalide ({label!r}) : une chaîne est attendue")
    shown = label.encode("unicode_escape").decode("ascii")[:80]
    if not label.strip():
        raise ValueError("label invalide : vide")
    if len(label) > MAX_LABEL:
        raise ValueError(f"label invalide « {shown} » : plus de {MAX_LABEL} caractères")
    if any(ord(c) < 32 or ord(c) == 127 for c in label):
        raise ValueError(f"label invalide « {shown} » : caractère de contrôle (octet nul, retour à la ligne…)")
    if not label.isprintable():                     # Cf (U+200B, U+202E…), séparateurs hors espace ASCII (U+00A0, U+2028…), non assignés
        raise ValueError(f"label invalide « {shown} » : caractère invisible ou non imprimable (espace insécable, U+200B, U+202E…)")
    if "/" in label or "\\" in label or label in (".", ".."):
        raise ValueError(f"label invalide « {shown} » : un label nomme un seul dossier (ni « / », ni « \\ », ni « . » / « .. »)")
    if label != label.strip() or label.endswith("."):
        raise ValueError(f"label invalide « {shown} » : ni espace en bordure, ni point final")
    if not slugify(label):
        raise ValueError(f"label invalide « {shown} » : au moins une lettre ou un chiffre est requis")
    if is_reserved_label(label):
        raise ValueError(f"label « {label} » réservé : un quiz ne peut s'appeler ni slides, ni notes, ni cheatsheet…, ni "
                         "commencer par « . » (ces dossiers de quizzes/ contiennent les slides, les notes, la cheat sheet "
                         "et la corbeille) — choisir un autre --label")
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
    """Crée attempts/<ts>.json sans jamais écraser (suffixe -2, -3…). Renvoie (path, attempt_id).

    Le fichier est écrit EN ENTIER dans un temporaire (nom en « . » : jamais pris pour une tentative) puis lié sous son
    nom définitif : une erreur d'encodage ou un plantage ne laisse jamais une tentative tronquée (JSON invalide, signalée en
    erreur par index() et stats). os.link refuse d'écraser (FileExistsError : le nom est pris, on passe au suivant).
    Le dossier du quiz doit exister (FileNotFoundError sinon : un quiz déplacé à la corbeille ne doit pas être recréé à
    moitié, avec un attempts/ sans quiz.json) ; seul attempts/ est créé."""
    attempts = Path(quiz_dir) / "attempts"
    attempts.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    tmp = attempts / f".attempt.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        for n in range(1, 1000):
            stem = ts if n == 1 else f"{ts}-{n}"
            path = attempts / f"{stem}.json"
            data["attempt_id"] = f"{quiz_id}@{stem}"
            payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")   # échoue ici, avant tout fichier
            with open(tmp, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                continue
            return path, data["attempt_id"]
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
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
        if d.parent != base:        # ceinture et bretelles : check_label garantit déjà un seul composant
            raise ValueError(f"label invalide « {label} » : le dossier du quiz sortirait de quizzes/")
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
        "content_style": CONTENT_STYLE,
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
    Les dossiers réservés de quizzes/ (slides, .trash, cheatsheet…) sont ignorés. Un quiz déplacé à la corbeille pendant le
    balayage (DELETE d'une autre requête, sans verrou ici) est simplement absent, jamais une entrée « erreur »."""
    root = Path(root)
    paths = sorted(p for p in set(root.glob("*/quizzes/*/quiz.json")) | set(root.glob("*/*/quizzes/*/quiz.json"))
                   if not is_reserved_label(p.parent.name))
    out = []
    for p in paths:
        try:
            out.append({"path": p, "dir": p.parent, "quiz": load_json(p), "error": None})
        except FileNotFoundError:
            continue                           # quiz.json trouvé par le glob puis déplacé (corbeille) avant la lecture : le quiz n'existe plus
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


# --------------------------------------------------------------------------- lint du contenu (content_style 2)
#
# Règles HEURISTIQUES de génération (question-design.md § « Figures, graphiques et slides » et « Explication complète »).
# Elles tolèrent des faux positifs : elles ne sont donc des ERREURS que dans `quiz.py validate` (lint=True) et pour un quiz
# `content_style == 2` ; partout ailleurs (serveur, index, regrade, render, ancien quiz) elles restent des AVERTISSEMENTS,
# car GET /api/quizzes/<id> répond 422 à toute erreur et index() marque le quiz en erreur : un faux positif rendrait
# un quiz injouable. Jamais d'appel à validate(lint=True) hors de la CLI quiz.py validate.

EXPLANATION_RATIO = 0.7        # explication < 70 % des mots de la réponse modèle → trop courte
EXPLANATION_MIN_WORDS = 12     # en dessous, une réponse modèle est trop courte pour que le ratio ait un sens

# Principe : le lint ne signale que des TOURNURES DE RENVOI (« the chart in the lecture », « on the slides », « Figure 3 »),
# jamais un mot isolé : « figure » (un chiffre, un personnage), « chart » / « diagram » (Gantt, Pareto, UML), « slide » (le verbe
# « to slide », la règle à calcul), « course » (cours de bourse, « of course »), « notes » (billets, notes de frais) ont tous un
# autre sens. Ce qui reste ambigu est écarté plutôt que deviné : un faux positif pousse à couper le lint (--no-lint), qui coupe
# aussi la règle d'explication ; un faux négatif est repris par le test à l'aveugle de l'étape 7 de SKILL.md.
# Le corpus étiqueté tests/fixtures/lint-slides-corpus.json fixe les seuils (précision 100 %, rappel >= 85 %).

# --- briques anglaises
# « figure » sans le sens « chiffre » : « figure of 35 % », « the figure 120 », « figure for 2018 », « figure above of 3 firms »
# (une quantité) ; « figure-of-merit », « figure of speech », « figure skater » ; « figures » (pluriel) n'en fait pas partie.
_FIGW = (r"figure\b(?!-|\s+(?:of\s+(?:merit|speech)|skat\w*)"
         r"|\s+(?:(?:above|below|given|shown|quoted)\s+)?(?:(?:of|for|at|in|from)\s+)?[€$£]?\d)")
# « graph » (théorie des graphes, réseaux) et « image » (traitement d'image) comme notions : « the course graph algorithms »
_GRAPH = (r"graph(?!s?\s+(?:theory|algorithms?|databases?|neural|networks?|structures?|models?|embeddings?|analysis|mining|kernels?"
          r"|clustering|partitioning|search|traversal|problems?|isomorphism|colou?rings?)\b)")
_IMAGE = (r"image(?!s?\s+(?:processing|classification|classifiers?|recognition|segmentation|data(?:sets?)?|augmentation|captioning|generation"
          r"|retrieval|analysis|nets?|patch(?:es)?|pixels?|features?|encoders?|filters?)\b)")
# nom d'une image (« chart of accounts » est une notion comptable)
_FIG = rf"(?:{_FIGW}|(?:chart(?!s?\s+of\s+accounts)|{_GRAPH}|diagram|plot|picture|illustration|{_IMAGE})s?\b)"
_FIG3 = rf"(?:{_FIGW}|(?:chart(?!s?\s+of\s+accounts)|diagram|plot)s?\b)"     # sans graph (théorie des graphes), picture, image, illustration (sens figuré)
_FIG4 = rf"(?:{_FIGW}|(?:chart(?!s?\s+of\s+accounts)|{_GRAPH}|diagram|plot)s?\b)"     # + graph, sauf théorie des graphes
_SHOWN = r"(?:shown|seen|illustrated|depicted|drawn|plotted|displayed|pictured|sketched)"   # verbes visuels : « as presented in the lecture » n'est PAS un renvoi
_ORD = r"(?:first|second|third|fourth|fifth|last|previous|next|opening|final|\d+(?:st|nd|rd|th))"
_UNIT = r"(?:week|lecture|chapter|session|section|module|unit|lesson)\s*\d+(?:\.\d+)?"      # « week 3 », « lecture 4 », « section 3.2 »
# Les supports : « course of » (« in the course of… ») n'en est pas un, ni « lecture hall » ; « class » (aussi une classe de
# classification : « as seen in class imbalance problems ») n'est un support que dans les tournures ci-dessous ; « notes » n'en est
# pas un quand ce sont des notes comptables (« the notes to the financial statements », « notes payable »).
_COURSE_NOUN = (r"course\b(?!\s+(?:of|ratings?|evaluations?|fees?|credits?|schedule|enrol\w*|registration|prices?)\b)"
                r"|lecture\b(?!\s+(?:hall|theat(?:re|er)|room|attendance|schedule|recordings?|evaluations?|ratings?)\b)"
                r"|notes?\b(?!\s+(?:of\b|to\s+the\s+(?:financial|accounts?|statements?|balance)|payable\b|receivable\b))"
                r"|text\s?book\b|handout\b|reader\b|syllabus\b")
_THE = r"(?:the|this|our|my)"
_SRC = rf"{_THE}\s+(?:{_ORD}\s+)?(?:{_COURSE_NOUN})"                                    # the lecture, the first lecture, our notes
_SRC_AS = rf"(?:(?:{_THE}\s+)?(?:{_ORD}\s+)?(?:{_COURSE_NOUN}|class\b(?=\s*(?:[,.;:)!?]|$))))"     # « as seen in class, … » : « class » seulement avant une ponctuation
_SRC_FIG = rf"(?:(?:{_THE}\s+)?(?:{_ORD}\s+)?(?:{_COURSE_NOUN}|class\b(?!-|\s+of\b))|{_UNIT})"      # « the graph presented in class » ; « class of » et « class-… » écartés
_SRC_TEACHER = r"(?:professor|prof|lecturer|teacher|instructor|TA)"

# --- briques françaises
_FIG_FR = r"(?:figure|graphique|sch[ée]ma|courbe|image|illustration)s?"
_FIG_FR3 = r"(?:figure|graphique|sch[ée]ma|diagramme|tableau|image|illustration)s?"        # + diagramme, tableau ; sans courbe (concept du cours) sauf « la courbe du cours »
_DET_FR = r"(?:(?:la|le|les|cette|ce|cet|ces|du|des|au|aux|de\s+la)\s+|[ld]['’])"
# « cours » = aussi cours de bourse ou de change (« le graphique du cours de l'action ») : « cours de / du / des / d' » suivi d'un
# terme financier n'est pas un renvoi ; « la figure du cours de la semaine 3 » ou « du cours de stratégie » en reste un
_COURS_FR = (r"cours\b(?!\s+(?:de|du|des|d['’])\s*(?:l['’]|la\s+|le\s+|les\s+|une?\s+|cette\s+)?(?:actions?|bourse|change|cl[ôo]ture|ouverture|euro"
             r"|dollar|franc|or|p[ée]trole|titres?|baril|devises?|monnaie|bitcoin|crypto\w*|eau)\b)")
_SRC_FR = (rf"(?:{_COURS_FR}|polycopi[ée]|notes\s+de\s+cours|lecture\b|support\b|pr[ée]sentation\b|manuel\b|(?:la\s+)?semaine\s*\d+|(?:le\s+)?chapitre\s*\d+)")
# « sur / dans la … » : seuls les noms qui désignent d'abord une figure (pas « courbe », concept du cours comme « curve » en
# anglais, ni « image » / « illustration »), jamais suivis de « de / du / des / d' » (« dans le schéma de financement proposé par
# le CFO ») ni d'un sigle ou d'un nom propre (« dans le diagramme UML », « le schéma Porter »)
_FIG_FR_SUR = r"(?:figure|graphique|sch[ée]ma|diagramme)(?!\s+(?:(?:de|du|des)\b|d['’])|(?-i:\s+[A-Z]))"
# « figure out », « chart out » sont des verbes (« use the data to figure out… »), pas le nom d'une figure : refusés après le nom,
# et un « to » (ou un auxiliaire) dans la fenêtre « use the … figure » signale l'infinitif, jamais un groupe nominal
_NOT_VERB = r"(?!(?:\s+(?:it|this|that|them))?\s+out\b(?!\s+of\b))"
_NOUN_WINDOW = r"(?:(?!(?:to|then|can|could|will|would|should|must|may|might)\b)[\w-]+\s+){0,3}"

# --- le mot « slide(s) » : un renvoi seulement dans une tournure qui le désigne comme un support (déterminant, support du cours,
# numéro), jamais le mot nu : « the curve slides to the left », « the filter slides the window », « slide rule », « The firm's
# slides claim… », « a 10-slide deck », « Google Slides » n'en sont pas
_SLIDE = r"(?:slides?|diapos?|diapositives?)"
_DET_SLIDE = r"(?:the|these|those|this|our|my|each|every|la|le|les|ces|cette|mes|nos|vos)"
_SLIDE_ADJ = (r"(?:first|second|third|fourth|fifth|last|next|previous|final|opening|closing|summary|title|overview|recap|introductory|relevant"
              r"|corresponding|following|\d+(?:st|nd|rd|th)|lecture|course|class|week\s*\d+"
              r"|premi[èe]re|deuxi[èe]me|troisi[èe]me|derni[èe]re|prochaine|pr[ée]c[ée]dente|suivante)")
_NUMBER_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"

LINT_SLIDE_RULES = (
    # slides
    ("slide", re.compile(rf"\b{_DET_SLIDE}\s+(?:{_SLIDE_ADJ}\s+){{0,2}}{_SLIDE}\b(?!\s+rules?\b)", re.I)),           # on the slides, the last slide, this slide, la diapo
    ("slide", re.compile(rf"\b(?:course|lecture|class|notes?|textbook|reader|{_SRC_TEACHER}|week\s*\d+)(?:['’]s?)?\s+{_SLIDE}\b", re.I)),   # lecture slides, the professor's slides
    ("slide", re.compile(rf"\b{_SLIDE}\s+\d+(?:\s*[-–—]\s*\d+)?\b(?!\s*(?:%|units?|steps?|pixels?|px|positions?|places?|points?|times|cm|mm|rows?|columns?|samples?|frames?|ms|s\b))", re.I)),   # Slide 12, slides 3-5, diapo 3 (« slides 3 units to the left » est le verbe)
    ("slide", re.compile(rf"\b{_SLIDE}\s+{_NUMBER_WORD}\s+(?:shows?|presents?|lists?|says?|displays?|gives?|plots?|depicts?|illustrates?|compares?|explains?|describes?|states?|contains?)\b", re.I)),   # Slide one shows…
    ("slide", re.compile(rf"\b{_SLIDE}\s+(?:of|from|for|in)\s+(?:{_SRC}|{_UNIT})", re.I)),                               # slides from week 3, slides of the course
    ("slide", re.compile(r"\bslide\s+data\b", re.I)),                                                                    # « slide data » (question-design.md §9)
    # une figure et le support où elle se trouve
    ("figure du cours", re.compile(rf"\b(?:course|lecture|notes?|text\s?book|handout|reader|syllabus)(?:['’]s?)?\s+{_FIG}", re.I)),          # course chart, course's figure, notes' picture
    ("figure du cours", re.compile(rf"\b{_FIG}\s+(?:of|in|from|on)\s+{_SRC}", re.I)),                                    # the figure of the course, a graph from the textbook
    ("figure du cours", re.compile(rf"\b{_FIG}\s+(?:in|from|on)\s+{_UNIT}", re.I)),                                      # the figure from week 3, the chart in lecture 4
    ("figure du cours", re.compile(rf"\b(?:in|during|from|on)\s+{_SRC}\s*[,:]\s*(?:the|a|an|this)\s+(?:[\w-]+\s+){{0,2}}{_FIG4}", re.I)),   # In the lecture, the graph of … shows
    ("figure du cours", re.compile(rf"\b{_FIG}\s+(?:(?:of|for|about)\s+(?:the|a|an|this|that)\s+(?:[\w-]+\s+){{0,3}})?(?:(?:is|are|was|were)\s+)?(?:{_SHOWN}|presented|given|used|discussed|covered|studied|reviewed"
                                   rf"|reproduced|included|printed)\s+(?:on|in|during|at)\s+{_SRC_FIG}", re.I)),                # the chart shown in the first lecture, the graph presented in class
    ("figure du cours", re.compile(rf"\b(?:the|this|that|these|those|our)\s+(?:[\w-]+\s+){{0,3}}{_FIG}\s+(?:(?:that|which)\s+)?"
                                   rf"(?:we|the\s+{_SRC_TEACHER}|our\s+{_SRC_TEACHER})\s+(?:(?:have|had|already|all)\s+)?"
                                   r"(?:saw|seen|showed|drew|drawn|discussed|studied|covered|reviewed|looked\s+at|went\s+through)\b", re.I)),   # the graph we saw in class, the chart the professor showed
    ("figure du cours", re.compile(rf"\bthe\s+{_SRC_TEACHER}\s+(?:showed|drew|presented|displayed|sketched|put\s+up)\s+(?:us\s+)?(?:a|an|the|this)\s+(?:[\w-]+\s+){{0,2}}{_FIG}", re.I)),    # the professor drew a picture of … on the board
    # « as shown in the lecture », « as seen in class, … », « as displayed in the notes » ; « in the course of… » n'en est pas
    ("figure du cours", re.compile(rf"\bas\s+{_SHOWN}\s+(?:on|in|during)\s+(?:{_SRC_AS}|{_UNIT})", re.I)),
    ("figure du cours", re.compile(rf"\bas\s+in\s+{_SRC_AS}(?=\s*(?:[,.;:)!?]|$))", re.I)),                              # as in the lecture, …  (« as in the notes' vaccine example » est un exemple)
    ("figure du cours", re.compile(r"\b(?:the|this)\s+(?:notes?|lecture|course|text\s?book|reader|handout)\s+(?:reproduces?|plots?|plotted|depicts?)\b"
                                   r"|\b(?:plotted|drawn|depicted|reproduced)\s+in\s+the\s+(?:notes?|lecture|course)\b", re.I)),
    ("figure du cours", re.compile(r"\b(?:the|this)\s+(?:notes?|lecture|course|text\s?book|reader|handout)\s+(?:shows?|displays?|presents?|illustrates?"
                                   r"|draws?|includes?|contains?|gives?|provides?)\s+(?:(?:a|an|the|this|two|three|four|five|several|some)\s+)?"
                                   rf"(?:[\w-]+\s+){{0,2}}(?:{_FIG3}|graph(?=\s+(?:of|showing|plotting)\b))", re.I)),        # the notes show a graph of the loss
    # français : « la figure du cours », « d'après le tableau du cours », « le schéma vu en cours », « comme vu en cours »
    ("figure du cours", re.compile(rf"\b{_DET_FR}(?:{_FIG_FR3}|courbes?)\s+(?:du|de\s+la|des|de\s+l['’])\s*{_SRC_FR}", re.I)),
    ("figure du cours", re.compile(rf"\b{_DET_FR}{_FIG_FR3}\s+(?:(?:que\s+)?(?:nous|on|vous)\s+(?:avons|avez|a)\s+)?"
                                   r"(?:vu|vue|vus|vues|pr[ée]sent[ée]e?s?|montr[ée]e?s?|[ée]tudi[ée]e?s?|dessin[ée]e?s?|affich[ée]e?s?)\s+"
                                   r"(?:(?:en|au)\s+cours\b(?!\s+(?:de|du|des|d['’]))|(?:pendant|durant|dans)\s+le\s+cours\b|en\s+(?:amphi|td|s[ée]ance|classe)\b)", re.I)),
    ("figure du cours", re.compile(r"\bcomme\s+(?:vu|montr[ée]|illustr[ée]|dessin[ée]|affich[ée])e?s?\s+(?:en\s+cours\b(?!\s+(?:de|d['’]))"
                                   r"|(?:dans|sur)\s+(?:le|la|les)\s+(?:cours|polycopi[ée]|support|notes\s+de\s+cours)\b)", re.I)),
    # figure ou page numérotée : « Figure 3 », « Fig. 2 », « p. 12 », « on page 12 » (Fig en majuscule : « fig » = fruit) et en
    # minuscules derrière une préposition de renvoi (« as shown in figure 3 », « see figure 3 ») ; « the figure 3.5 » (un nombre) non
    ("figure numérotée", re.compile(r"(?-i:\bFig(?:ure)?s?\b\.?)\s*(?!\d{3})\d|\bfig\.\s*\d"
                                    r"|\b(?:in|see|on|from|at|cf\.?|refer(?:ring)?\s+to|sur|dans|voir|à)\s+(?:(?:the|la)\s+)?figures?\s+\d+\b(?![.,]\d)"
                                    r"|\b(?:la|cette)\s+figure\s+\d+\b(?![.,]\d)", re.I)),
    # « p. 12 », « pp. 12–14 » (jamais « p. 0.05 », une probabilité), « on page 12 », « sur la page 12 »
    ("page du cours", re.compile(r"\bpp?\.\s*\d+(?![.,]\d)|\b(?:on|at|see|from|in|sur|voir|à|dans)\s+(?:(?:the|la)\s+)?pages?\s+\d", re.I)),
)
# Règles qui ne s'appliquent qu'en l'absence de données dans l'énoncé (tableau Markdown ou ligne de relations dans prompt/context) :
# « the chart below » est légitime si le tableau est là.
LINT_FIGURE_RULES = (
    ("figure sans données", re.compile(rf"\b(?:in|on|from)\s+(?:the|this)\s+(?:{_FIGW}|(?:chart|diagram|plot)\b)(?!\s+(?:of|for|in)\b)", re.I)),   # on the figure, in the chart,
    ("figure sans données", re.compile(r"\bas\s+(?:shown|seen|illustrated|depicted|drawn|plotted)\s+(?:on|in)\s+(?:the|this|our)\s+"
                                       r"(?:figure|chart|graph|diagram|plot)\b", re.I)),
    # « the chart below », « the following SWOT diagram below », « the cost curve above » (jusqu'à 2 mots entre l'article et le nom)
    ("figure sans données", re.compile(rf"\b(?:the|this|following)\s+(?:[\w-]+\s+){{0,2}}(?:{_FIG}|curve)\s+(?:above|below)\b", re.I)),
    ("figure sans données", re.compile(rf"\b(?:the|this|following)\s+(?:[\w-]+\s+){{0,2}}(?:{_FIG}|curve)\s+(?:shown|displayed|depicted|illustrated"
                                       r"|drawn|plotted|given|presented)\s*(?:here|above|below|opposite|alongside|[,.;:?!)]|$)", re.I)),
    ("figure sans données", re.compile(rf"\b(?:the|this)\s+following\s+{_FIG3}(?=\s*[,.:;?!)]|\s+(?:shows?|displays?|illustrates?|depicts?|represents?"
                                       r"|presents?|to|and|or|for|is|are)\b)", re.I)),                                   # Consider the following chart:  (jamais « the following chart types »)
    ("figure sans données", re.compile(rf"\b(?:la|le|cette|ce)\s+{_FIG_FR}\s+ci-(?:dessus|dessous)\b", re.I)),
    # « In the SWOT figure » : nom propre + « figure » (jamais « chart » / « diagram » : « the Gantt chart », « the SWOT diagram of a firm »)
    ("figure sans données", re.compile(rf"\b(?:in|on|from|of)\s+the\s+(?-i:(?:[A-Z][\w&'’-]*\s+){{1,3}}){_FIGW}", re.I)),
    # « use the figure », « using the performance figure », « based on the chart » ; « the Gantt chart » (un outil) et le verbe
    # « figure out » n'en sont pas
    ("figure sans données", re.compile(r"\b(?:using|use|apply|applying|reading|read|refer(?:ring)?\s+to|according\s+to|based\s+on|from)\s+"
                                       rf"(?:the|this|following)\s+(?:{_NOUN_WINDOW}{_FIGW}{_NOT_VERB}|(?:chart|diagram)\b(?!\s+of\b))", re.I)),
    ("figure sans données", re.compile(rf"\b(?:sur|dans)\s+(?:la|le|cette|ce)\s+{_FIG_FR_SUR}", re.I)),
    # position sur la page : « the graph on the left », « le graphique de droite »
    ("figure sans données", re.compile(r"\b(?:figure|chart|graph|diagram|plot|picture|image)s?\s+(?:on|at|to)\s+the\s+"
                                       r"(?:left|right|top|bottom)\b"
                                       r"|\b(?:figure|graphique|schéma|diagramme|courbe|image)s?\s+(?:de|à)\s+(?:gauche|droite)\b", re.I)),
)
# Une question « décrivez la courbe » sans la courbe : « which description of the curve », « best describes the plot », dès qu'un
# support du cours est cité quelque part dans l'énoncé (« Barnett & Salomon, cited in the lecture, plot … against … ; which
# description of the curve is correct ? »). Sans support cité, « the curve » peut être un concept (une courbe d'offre) : pas signalé.
_DESCRIBE_FIG = re.compile(r"\b(?:descri(?:bes?|ption)|reading|interpretation)\s+(?:of\s+)?(?:the|this|that)\s+"
                           r"(?:curve|graph|chart|plot|figure|diagram)\b(?!\s+(?:of|for)\b)", re.I)
_SOURCE_MENTION = re.compile(rf"\b(?:the|this|our)\s+(?:lecture|course|notes?|text\s?book|reader|slides?)\b(?!\s+(?:of|hall)\b)"
                             r"|\b(?:in|during)\s+(?:class|lecture)\b", re.I)
# « données » d'un énoncé (question-design.md § 9 : tableau Markdown, valeurs, scénario) : ligne de tableau, ligne de relations
# (A → B, flèche Unicode ou ->), puce numérotée ou chiffrée, au moins deux « étiquette = valeur » (« A = 4 », « Cost: 6 »)
# ou deux arêtes « A–B ». Un bloc de code multiligne n'en est pas une (la page n'affiche pas les blocs de code, § 9) :
# _FENCE les retire d'abord.
_DATA = re.compile(r"^[ \t]*\|.*\|.*$|^.*(?:→|⇒|↔|->).*$|^[ \t]*(?:[-*•]|\d+[.)])[ \t].*\d", re.MULTILINE)   # [ \t] et non \s : \s traverse les \n (quadratique)
_VALUES = re.compile(r"\b\w+\s*[=:]\s*[-−+]?[$€£]?\d")
_EDGES = re.compile(r"\b[A-Za-z]\d*\s*[–—-]\s*[A-Za-z]\d*\b")
_FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)


def _has_data(text):
    text = _FENCE.sub("", text)
    return bool(_DATA.search(text)) or len(_VALUES.findall(text)) >= 2 or len(_EDGES.findall(text)) >= 2


# Mentions qui ne sont PAS un renvoi au cours : le nom propre « Google Slides » et le scénario où quelqu'un prépare ou présente
# ses propres slides (« A professor uploads her lecture slides to Moodle ») ; masqués avant l'analyse (mêmes positions). Les
# scénarios sans « lecture / course / class » devant « slides » ne sont pas des renvois par construction (voir _SLIDE).
_NOT_COURSE = re.compile(r"\bGoogle\s+Slides?\b"
                         r"|\b(?:present(?:s|ed|ing)?|prepar(?:e|es|ed|ing)|creat(?:e|es|ed|ing)|build(?:s|ing)?|built"
                         r"|design(?:s|ed|ing)?|draft(?:s|ed|ing)?|upload(?:s|ed|ing)?|post(?:s|ed|ing)?|shar(?:e|es|ed|ing)"
                         r"|send(?:s|ing)?|sent|e-?mail(?:s|ed|ing)?|publish(?:es|ed|ing)?|writ(?:e|es|ing)|wrote|written"
                         r"|print(?:s|ed|ing)?|distribut(?:e|es|ed|ing)|forward(?:s|ed|ing)?)"
                         r"\s+(?:(?:some|new|my|your|our|his|her|their|its|several|\d+)\s+)?"
                         r"(?:(?:lecture|course|class|conference|keynote|training|sales|pitch|marketing)\s+)?slides\b",
                         re.I)


def _question_texts(q):
    """[(champ, texte)] de ce que l'élève lit pour répondre : prompt, context, textes des options. Ni l'explication, ni
    les retours, ni le barème (une correction peut citer une slide : « la slide imprime 222, c'est une coquille »)."""
    out = [("prompt", q.get("prompt")), ("context", q.get("context"))]
    out += [(f"option {o.get('id')}", o.get("text")) for o in q.get("options") or [] if isinstance(o, dict)]
    return [(name, t) for name, t in out if isinstance(t, str) and t.strip()]


def _excerpt(text, start, end, pad=28):
    """Le passage text[start:end] avec ~`pad` caractères de contexte de chaque côté (mots entiers), espaces normalisés."""
    a, b = max(0, start - pad), min(len(text), end + pad)
    while 0 < a < start and not text[a - 1].isspace():              # ne pas couper un mot : avancer jusqu'à un début de mot
        a += 1
    while len(text) > b > end and not text[b].isspace():             # …et reculer jusqu'à une fin de mot
        b -= 1
    return ("… " if a > 0 else "") + " ".join(text[a:b].split()) + (" …" if b < len(text) else "")


@functools.lru_cache(maxsize=8192)
def _lint_texts(texts):
    """Cœur de lint_slides, mémoïsé : `texts` = ((champ, texte), …) d'UNE question (tuple, donc hachable). Renvoie
    ((champ, (extrait, …)), …). Le serveur recalcule validate() (donc le lint, dont il jette les avertissements) à chaque
    index() : sans cache, la vingtaine d'expressions rationnelles sur tous les textes doublait le coût de index() ; avec lui,
    seule une question modifiée est réanalysée."""
    has_data = any(_has_data(t) for name, t in texts if name in ("prompt", "context"))
    rules = LINT_SLIDE_RULES + (() if has_data else LINT_FIGURE_RULES)
    # mêmes positions après masquage : les extraits restent ceux du texte
    masked = [(name, text, _NOT_COURSE.sub(lambda m: " " * len(m.group()), text)) for name, text in texts]
    cited = not has_data and any(_SOURCE_MENTION.search(m) for name, _t, m in masked if name in ("prompt", "context"))
    found = []
    for name, text, mask in masked:
        spans = [m.span() for _label, rx in rules for m in rx.finditer(mask)]
        if cited:
            spans += [m.span() for m in _DESCRIBE_FIG.finditer(mask)]
        merged = []
        for a, b in sorted(spans):                           # plusieurs règles sur le même passage : un seul extrait
            if merged and a < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        hits = tuple(dict.fromkeys(_excerpt(text, a, b) for a, b in merged))
        if hits:
            found.append((name, hits))
    return tuple(found)


def lint_slides(q):
    """Renvois d'une question à une slide ou à une figure du cours, dans prompt / context / options :
    [(champ, [extraits…])]. Voir LINT_SLIDE_RULES / LINT_FIGURE_RULES."""
    if not isinstance(q, dict):
        return []
    return [(name, list(hits)) for name, hits in _lint_texts(tuple(_question_texts(q)))]


def lint_explanation(q):
    """Explication d'une question à barème (open, tf justifié) nettement plus courte que la réponse modèle, dans le
    rapport (nb de mots de l'explication, nb de mots de la réponse modèle) ; None si la règle ne s'applique pas ou est
    respectée. Seul le ratio de longueur est testé (chercher des termes clés par critère serait trop fragile)."""
    if not isinstance(q, dict) or q.get("type") not in ("open", "tf"):
        return None
    ans = q.get("answer") if isinstance(q.get("answer"), dict) else {}
    holder = ans.get("justify") if q.get("type") == "tf" else ans
    if not isinstance(holder, dict) or not isinstance(holder.get("model_answer"), str) or not isinstance(q.get("explanation"), str):
        return None
    n_model, n_expl = len(WORD.findall(holder["model_answer"])), len(WORD.findall(q["explanation"]))
    if n_model >= EXPLANATION_MIN_WORDS and n_expl < EXPLANATION_RATIO * n_model:
        return n_expl, n_model
    return None


def lint_issues(quiz):
    """[(règle, message)] du lint, règle ∈ {"slides", "explication"}. La règle « slides » vaut pour tout quiz ; la règle
    « explication » seulement pour content_style 2 (dans l'ancien format l'explication reste distincte de la réponse
    modèle, affichée à part : une explication plus courte y est normale). Ne lève jamais, même sur un quiz malformé."""
    out = []
    style2 = is_style2(quiz)
    for q in (quiz.get("questions") if isinstance(quiz, dict) and isinstance(quiz.get("questions"), list) else []):
        if not isinstance(q, dict):
            continue
        qid = q.get("id") if isinstance(q.get("id"), str) else "?"
        for field, hits in lint_slides(q):
            quoted = " ; ".join(f"« {h} »" for h in hits[:3])
            out.append(("slides", f"question {qid} › {field}: lint slides — renvoi à une slide ou à une figure du cours ({quoted}). "
                                  "Écrire les données dans le context (tableau, valeurs, scénario *Fictional case*) et demander de les "
                                  "interpréter avec les notions du cours, jamais de décrire ou retrouver une image "
                                  "(question-design.md § Figures, graphiques et slides)"))
        if style2:
            short = lint_explanation(q)
            if short:
                out.append(("explication", f"question {qid} › explanation: lint explication — {short[0]} mots pour {short[1]} dans "
                                           f"model_answer (< {EXPLANATION_RATIO * 100:.0f} %). En content_style 2 l'explication est la correction "
                                           "complète lue seule : elle reprend chaque critère et chaque point de la réponse modèle "
                                           "(question-design.md § Explication complète)"))
    return out


def is_style2(quiz):
    """Vrai si le quiz suit le format de contenu 2 (`content_style: 2`). Absent, 1 ou autre : ancien format.

    Aligné sur le JS (`quiz.content_style === 2`) : JSON ne distingue pas 2 de 2.0, JSON.parse donne le nombre 2 dans les
    deux cas, donc 2 et 2.0 comptent ici aussi. Un booléen (True == 1) ou une chaîne « 2 » ne comptent pas."""
    if not isinstance(quiz, dict):
        return False
    v = quiz.get("content_style")
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == CONTENT_STYLE


def validate(quiz, quiz_path=None, check_note=True, lint=False):
    """(erreurs, avertissements, infos).

    `lint` : durcit les règles heuristiques de contenu (lint_issues) en ERREURS pour un quiz `content_style: 2`.
    Faux par défaut : tout appelant serveur (GET /api/quizzes, index, POST de tentative), render et regrade les voient
    en AVERTISSEMENTS, de sorte qu'un faux positif ne rende jamais un quiz injouable. Seule `quiz.py validate` passe True."""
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
    cs = quiz.get("content_style")
    if cs is not None and not (isinstance(cs, (int, float)) and not isinstance(cs, bool) and cs in CONTENT_STYLES):   # 2.0 = 2 (JSON/JS)
        # erreur seulement pour la CLI (lint=True) : sur le chemin serveur une valeur inconnue (« 2 » en chaîne, un futur 3)
        # donnerait un 422 et rendrait le quiz injouable ; il est alors traité comme un ancien quiz
        (errors if lint else warnings).append(f"content_style doit valoir {CONTENT_STYLE} (explication complète, aucune image des "
                                              f"slides) ou 1 (ancien format), ou être absent ; reçu {cs!r}")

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

    # lint du contenu : erreurs seulement pour un quiz content_style 2 vérifié par la CLI, avertissements sinon
    for _rule, message in lint_issues(quiz):
        (errors if lint and is_style2(quiz) else warnings).append(message)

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


SURROGATES = re.compile("[\ud800-\udfff]")


def strip_surrogates(text):
    """`text` sans surrogate isolée (JSON.stringify en produit pour un `\\ud800` seul ; elle ne s'encode pas en UTF-8)."""
    return SURROGATES.sub("", text)


def sanitize_answers(quiz, raw, parts=None):
    """Garde uniquement des réponses bien formées pour des questions existantes du périmètre (surrogates isolées retirées)."""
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
            if isinstance(a.get("text"), str) and strip_surrogates(a["text"]).strip():
                clean["text"] = strip_surrogates(a["text"])[:MAX_TEXT]
        elif t == "numeric" and isinstance(a.get("raw"), (str, int, float)) and strip_surrogates(str(a["raw"])).strip():
            clean["raw"] = strip_surrogates(str(a["raw"]))[:100]
            clean["value"] = parse_number(clean["raw"])
        elif t == "open" and isinstance(a.get("text"), str) and strip_surrogates(a["text"]).strip():
            clean["text"] = strip_surrogates(a["text"])[:MAX_TEXT]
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
    if isinstance(d, bool) or not isinstance(d, (int, float)):
        return None
    active = att.get("duration_kind") == "active"
    # Toutes les comparaisons se font sur la valeur BRUTE, avant toute conversion : un entier gigantesque (fichier
    # édité à la main) fait lever OverflowError à math.isfinite / round / float(), ce qui ferait tomber index() et
    # stats pour toute la racine. `not d >= 0` écarte aussi NaN ; l'infini est refusé comme avant.
    try:
        if not d >= 0 or d == math.inf:
            return None
        if d > ACTIVE_MAX_S:
            return ACTIVE_MAX_S if active else None   # (LEGACY_MAX_S < ACTIVE_MAX_S : une ancienne durée trop longue est inconnue)
        d = int(round(d))
    except (OverflowError, ValueError):
        return None
    return d if active or d <= LEGACY_MAX_S else None


def quiz_changed(entry, attempt):
    """Le quiz a-t-il changé depuis la tentative (ni son sha256 d'origine, ni celui du dernier regrade) ?"""
    sha = sha256_file(entry["path"])
    return sha not in (attempt.get("quiz_sha256"), (attempt.get("regraded") or {}).get("quiz_sha256"))


def index(root=EPFL_ROOT):
    """Résumé JSON cours → quiz → tentatives (alimente l'index et la barre latérale de l'interface)."""
    courses = {}
    quizzes_dirs = {}                          # clé du cours → dossier quizzes/ SCANNÉ (jamais déduit de `key`, texte de quiz.json)
    for entry in scan(root):
        quiz, qdir = entry["quiz"], entry["dir"]
        rel = str(qdir.relative_to(root))
        if quiz is None:
            key = str(qdir.parent.parent.relative_to(root))
            quizzes_dirs.setdefault(key, qdir.parent)
            courses.setdefault(key, {"key": key, "name": key, "semester": None, "quizzes": []})["quizzes"].append(
                {"id": None, "dir": rel, "error": entry["error"], "attempts": []})
            continue
        course = quiz.get("course") or {}
        key = course.get("dir") or str(qdir.parent.parent.relative_to(root))
        quizzes_dirs.setdefault(key, qdir.parent)
        c = courses.setdefault(key, {"key": key, "id": course.get("id"), "name": course.get("name") or key,
                                     "semester": course.get("semester"), "quizzes": []})
        attempts, time_total = [], 0
        for ap in attempt_paths(qdir):
            try:
                att = load_json(ap)
            except FileNotFoundError:
                continue                       # quiz déplacé à la corbeille pendant le balayage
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
    root_real = Path(root).resolve()
    for c in out:
        c["quizzes"].sort(key=lambda q: q.get("dir") or "")
        # notes_count : la cheat sheet (toujours là) + les notes ; un listage, aucune lecture de texte (voir notes_count)
        folder = quizzes_dirs.get(c["key"])
        c["notes_count"] = notes_count(folder) if folder is not None and _under(folder, root_real) else 1
    return {"schema_version": SCHEMA_VERSION, "root": str(root), "generated_at": now_iso(), "courses": out}


def find_quizzes(root, quiz_id):
    """Toutes les entrées de scan() dont le quiz porte cet id (normalement une seule)."""
    return [e for e in scan(root) if e["quiz"] and e["quiz"].get("id") == quiz_id]


def find_quiz(root, quiz_id):
    found = find_quizzes(root, quiz_id)
    return found[0] if found else None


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


# --------------------------------------------------------------------------- notes d'un cours (lecture seule)
# Écriture et routes : scripts/notes.py. Ici seulement ce que d'autres modules lisent sans l'importer (index() pour le
# compte, cheatsheet.py pour la provenance d'un extrait) : un notes.py cassé ne doit pas toucher /api/index ni la cheat sheet.

NOTES_DIR = "notes"                      # <cours>/quizzes/notes : index.json + <id>.md (+ .trash/)
NOTES_INDEX = "index.json"
NOTE_ID = re.compile(r"^[a-z0-9]{10}$")
MAX_NOTES_INDEX_BYTES = 2_000_000


def read_notes_index(quizzes_dir):
    """Contenu brut de <quizzes_dir>/notes/index.json : l'objet JSON, ou {} s'il est absent, illisible, trop gros, invalide
    (JSON, imbrication démesurée, pas un objet) ou s'il sort de quizzes/ par un lien symbolique. Ne lève JAMAIS : /api/index,
    la provenance de la cheat sheet et notes.py (qui valide ensuite champ par champ) en dépendent."""
    try:
        base = Path(quizzes_dir).resolve()
        real = (base / NOTES_DIR / NOTES_INDEX).resolve()
        if not real.is_relative_to(base) or not real.is_file() or real.stat().st_size > MAX_NOTES_INDEX_BYTES:
            return {}
        data = json.loads(real.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def notes_entries(index):
    """{id: entrée} des notes que déclare un index brut : seuls les ids bien formés (NOTE_ID) dont l'entrée est un objet."""
    notes = index.get("notes") if isinstance(index, dict) else None
    if not isinstance(notes, dict):
        return {}
    return {k: v for k, v in notes.items() if isinstance(k, str) and NOTE_ID.fullmatch(k) and isinstance(v, dict)}


def note_ids_on_disk(quizzes_dir):
    """Ids des fichiers <id>.md de quizzes/notes/ (un seul listage). Vide si le dossier manque, n'est pas un dossier ou sort
    de quizzes/ par un lien symbolique."""
    try:
        base = Path(quizzes_dir).resolve()
        folder = (base / NOTES_DIR).resolve()
        if not folder.is_relative_to(base):
            return set()
        with os.scandir(folder) as it:
            return {e.name[:-3] for e in it if e.name.endswith(".md") and NOTE_ID.fullmatch(e.name[:-3]) and e.is_file()}
    except OSError:
        return set()


def notes_count(quizzes_dir):
    """1 (la cheat sheet, toujours présente) + nombre de notes du cours : entrées de l'index qui ont leur fichier .md (un
    fichier sans entrée, ou une entrée sans fichier, est ignoré). Un listage et la lecture d'un petit JSON, jamais du texte."""
    return 1 + len(set(notes_entries(read_notes_index(quizzes_dir))) & note_ids_on_disk(quizzes_dir))


def note_title(quizzes_dir, note_id):
    """Titre de la note `note_id` de CE cours (entrée de l'index ET fichier présent), sinon None."""
    if not isinstance(note_id, str) or not NOTE_ID.fullmatch(note_id):
        return None
    entry = notes_entries(read_notes_index(quizzes_dir)).get(note_id)
    title = entry.get("title") if entry else None
    if not isinstance(title, str) or not title.strip() or note_id not in note_ids_on_disk(quizzes_dir):
        return None
    return title.strip()


# --------------------------------------------------------------------------- corbeille

TRASH_DIR = ".trash"
TRASH_STAMP = re.compile(r"-(\d{8})-(\d{6})(?:-\d+)?$")      # suffixe « -<YYYYmmdd>-<HHMMSS>[-n] » d'un dossier de la corbeille


class QuizNotFound(LookupError):
    """Aucun quiz (ou aucun dossier de la corbeille) de ce nom."""


class QuizBusy(RuntimeError):
    """Une correction automatique est en cours sur une tentative du quiz : la déplacer ferait écrire dans le vide."""


class QuizRefused(ValueError):
    """Le quiz ne peut pas être déplacé vers la corbeille (lien symbolique, dossier hors de la racine, .trash
    inutilisable, id porté par plusieurs dossiers) : refus net, rien n'a été créé ni déplacé (le serveur répond 409, pas 500)."""


class QuizAmbiguous(QuizRefused):
    """Plusieurs dossiers portent le même id de quiz : lequel déplacer n'est pas décidable (le serveur répond 409)."""


def trash_quiz(root, quiz_id, busy=None, stamp=None):
    """Déplace le dossier d'un quiz vers `<quizzes du cours>/.trash/<dossier>-<YYYYmmdd-HHMMSS>/` ; renvoie
    {quiz_id, trashed_to (chemin relatif à root), attempts (nombre de tentatives emportées)}.

    Rien n'est supprimé (jamais de rmtree) : tentatives, quiz.json et rendus partent tels quels, la restauration est un
    simple déplacement en sens inverse (trash_restore, ou à la main). Le quiz est retrouvé par scan() : aucun chemin
    n'est construit à partir de `quiz_id`. Si plusieurs dossiers portent cet id : QuizAmbiguous (un QuizRefused ; rien n'est déplacé). `busy(attempt_id)` → vrai si une correction automatique tourne sur cette
    tentative : QuizBusy (le serveur répond 409). QuizNotFound si l'id est inconnu. À appeler sous le verrou d'écriture
    du serveur (WRITE_LOCK). Collision de nom (même seconde) : suffixe -2, -3…"""
    found = find_quizzes(root, quiz_id) if isinstance(quiz_id, str) and quiz_id else []
    if not found:
        raise QuizNotFound(quiz_id)
    if len(found) > 1:
        # Deux dossiers déclarent le même id (copie à la main) : l'interface ne sait pas lequel l'utilisateur a cliqué, et
        # déplacer « le premier » pouvait emporter l'autre. Rien n'est touché ; l'utilisateur renomme ou retire l'un des deux.
        names = ", ".join(sorted(os.path.relpath(e["dir"], root) for e in found))
        raise QuizAmbiguous(f"l'id {quiz_id} est porté par plusieurs dossiers ({names}) : renommez ou retirez-en un à la main")
    entry = found[0]
    root_real = Path(root).resolve()
    quiz_dir = Path(entry["dir"])
    quizzes_dir = quiz_dir.parent
    # Tous les refus AVANT de créer quoi que ce soit (pas de .trash vide laissé derrière).
    if quiz_dir.is_symlink():
        # os.replace d'un lien vers un dossier échouerait (IsADirectoryError) ; et déplacer le lien ne retirerait pas
        # le quiz du disque. Le dossier cible n'est jamais touché : à l'utilisateur de décider.
        raise QuizRefused(f"le dossier du quiz {quiz_dir.name} est un lien symbolique : supprimez le lien à la main")
    if _under(quiz_dir, root_real) is None or _under(quizzes_dir, root_real) is None:
        raise QuizRefused("dossier du quiz hors de la racine")
    paths = attempt_paths(quiz_dir)
    if busy is not None and any(busy(f"{quiz_id}@{ap.stem}") for ap in paths):
        raise QuizBusy(f"correction automatique en cours sur une tentative de {quiz_id}")
    trash = quizzes_dir / TRASH_DIR
    if trash.is_symlink() or (trash.exists() and not trash.is_dir()):
        raise QuizRefused(f"{TRASH_DIR} n'est pas un dossier")
    created_trash = not trash.exists()
    trash.mkdir(exist_ok=True)
    if _under(trash, root_real) is None:
        raise QuizRefused(f"{TRASH_DIR} hors de la racine")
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
            if created_trash:
                trash.rmdir()                  # le .trash que nous venons de créer ne reste pas vide derrière un échec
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
