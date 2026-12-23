"""Statistiques agrégées du skill course-quiz : pages de cours et thématiques de l'interface (GET /api/stats) et profil pour le chat.

Python standard uniquement ; lecture seule (aucune écriture sur disque).

- `course_slug(course)` : slug d'URL d'un cours, "<semester>-<course.id>" en minuscules (ex. "ma1-corpstrat").
- `build(root)` : servi tel quel par GET /api/stats ; ne lève jamais pour un quiz ou une tentative
  illisible (ignoré et signalé dans "errors").
- `student_profile(root, course_key=None, limit=5)` : texte français compact (≤ 900 caractères) pour
  le contexte du chat ; "" si aucune donnée. `profile_text(data, …)` fait de même à partir d'un build.

Forme de build(root) :
  {schema_version: 1, generated_at, levels: {maitrise: 80, en_cours: 50}, kpis: Kpis, errors: [{path, error}],
   semesters: [{key, label, kpis, courses: [Course]}]}
  M  = {score, max, pending, graded_max, percent, level} ; MP = M + {by_part: {core: M, deep: M}}
  Course = {key, slug, id, name, semester, kpis, mastery: MP, trend, weakest, keywords, themes, quizzes, notes_count}
    (notes_count : 1 + nombre de notes du cours, comme `courses[].notes_count` de /api/index ; la page du cours et le menu de gauche n'ont que /api/stats)
  Course.quizzes[] = {id, title, label, created_at, keywords, themes, questions, max_points, attempts, parts, mastery,
           time_s} ; time_s = temps total passé sur le quiz (somme de quizlib.attempt_time sur toutes ses tentatives,
           durées inconnues ou peu fiables ignorées) ; Kpis.study_time_s en est la somme sur le périmètre
  Theme  = {id, label, keywords, mastery: MP, quizzes, concepts, questions: [QT]}
  QT     = {quiz_id, question_id, part, type, prompt, max_points, score, pending, correct, attempt_id} : TOUTES les
           questions du cours rattachées au thème, répondues ou non, dans l'ordre du cours (ordre de Course.quizzes,
           puis ordre des questions du quiz) ; prompt = Markdown complet ; score/pending/correct/attempt_id viennent
           de la tentative retenue de la partie (null si la question n'y figure pas).

Règles :
- chaque tentative est recalculée par quizlib.compute contre le quiz ACTUEL (sur une copie) ;
- tentative « non vide » pour une partie : au moins une question de la partie répondue (dans son périmètre) ;
- tentative retenue pour (quiz, partie) : la plus récente (submitted_at) parmi les non vides qui couvrent la
  partie ; toute la maîtrise somme UNIQUEMENT les grading[qid].result de ces tentatives retenues ;
- maîtrise = 100 · score / (max − pending), arrondie à 0,1 ; null si rien n'est noté ;
  niveaux : ≥ 80 maitrise, ≥ 50 en_cours, sinon a_revoir, non_evalue si null ;
- thèmes fusionnés par id dans un cours (libellé du quiz le plus récent) ; question sans thème déclaré par son
  quiz → thème synthétique "_autres" (« Autres ») ; un concept appartient au thème qui le déclare (quiz le plus
  récent) ; un concept déclaré dans aucun thème est rattaché au thème de la première question qui l'utilise.
"""
import copy
import math
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402

SCHEMA_VERSION = 1
LEVELS = {"maitrise": 80, "en_cours": 50}
LEVEL_LABELS = {"maitrise": "maîtrisé", "en_cours": "en cours", "a_revoir": "à revoir", "non_evalue": "non évalué"}
STATUS = {"reviewed": "corrige_claude", "self_graded": "auto_corrige", "submitted": "soumis"}
AUTRES, AUTRES_LABEL = "_autres", "Other"
WEAKEST = 5
PROFILE_MAX = 900
EPS = 1e-9
NEG_INF = float("-inf")


def course_slug(course: dict) -> str:
    """Slug URL d'un cours : "<semester>-<course.id>" en minuscules, ex. "ma1-corpstrat" (sans semestre : "<course.id>").
    Règle unique dans quizlib.course_slug (find_course la réutilise pour résoudre /c/<slug>)."""
    return ql.course_slug(course)


# --------------------------------------------------------------------------- utilitaires

def level(percent):
    """Niveau de maîtrise d'un pourcentage (None → non_evalue)."""
    if percent is None:
        return "non_evalue"
    if percent >= LEVELS["maitrise"]:
        return "maitrise"
    if percent >= LEVELS["en_cours"]:
        return "en_cours"
    return "a_revoir"


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _text(x):
    return x.strip() if isinstance(x, str) and x.strip() else None


def _ts(value):
    """Horodatage ISO 8601 → secondes (naïf = heure locale) ; None si absent ou illisible."""
    if not _text(value):
        return None
    try:
        return datetime.fromisoformat(value.strip()).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _stem_ts(stem):
    """Horodatage d'un nom de fichier de tentative (YYYYMMDD-HHMMSS[-n]) ; None sinon."""
    m = re.match(r"(\d{8}-\d{6})", stem or "")
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _natural(s):
    """Clé de tri naturel (W2 < W10)."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.casefold()) for t in re.split(r"(\d+)", str(s or "")) if t]


def _rel(path, root):
    try:
        return str(Path(path).relative_to(root))
    except ValueError:
        return str(path)


def _ids(value):
    """Identifiants textuels non vides, sans doublons, ordre conservé."""
    return list(dict.fromkeys(v for v in value if _text(v))) if isinstance(value, list) else []


def _words(value):
    """Mots-clés textuels non vides (strip), dédoublonnés sans casse, ordre conservé."""
    out, seen = [], set()
    for w in value if isinstance(value, list) else []:
        w = _text(w)
        if w and w.casefold() not in seen:
            seen.add(w.casefold())
            out.append(w)
    return out


def _uniq_append(lst, item):
    if item not in lst:
        lst.append(item)


class Mastery:
    """Somme de résultats (score, max, pending) → M."""
    __slots__ = ("score", "max", "pending")

    def __init__(self):
        self.score = self.max = self.pending = 0.0

    def add(self, res):
        self.score += res[0]
        self.max += res[1]
        self.pending += res[2]
        return self

    def merge(self, other):
        return self.add((other.score, other.max, other.pending))

    def out(self):
        score, mx, pending = round(self.score, 2), round(self.max, 2), round(self.pending, 2)
        graded = round(mx - pending, 2)
        percent = round(100 * score / graded, 1) if graded > EPS else None
        return {"score": score, "max": mx, "pending": pending, "graded_max": graded,
                "percent": percent, "level": level(percent)}


class PartMastery:
    """Maîtrise globale + par partie → MP."""
    __slots__ = ("all", "parts")

    def __init__(self):
        self.all = Mastery()
        self.parts = {p: Mastery() for p in ql.PARTS}

    def add(self, part, res):
        self.all.add(res)
        self.parts[part].add(res)
        return self

    def merge(self, other):
        self.all.merge(other.all)
        for p in ql.PARTS:
            self.parts[p].merge(other.parts[p])
        return self

    def out(self):
        d = self.all.out()
        d["by_part"] = {p: self.parts[p].out() for p in ql.PARTS}
        return d


class Kpis:
    """Accumulateur des indicateurs d'un périmètre (quiz, cours, semestre, tout)."""

    def __init__(self):
        self.quizzes = self.parts_done = self.attempts = self.answered = self.reviewed = self.hints = 0
        self.study = self.pending_points = 0.0
        self.last_percents = []
        self.pending_attempts = set()
        self.mastery = Mastery()
        self.last = None  # (ts, submitted_at)

    def merge(self, o):
        self.quizzes += o.quizzes
        self.parts_done += o.parts_done
        self.attempts += o.attempts
        self.answered += o.answered
        self.reviewed += o.reviewed
        self.hints += o.hints
        self.study += o.study
        self.pending_points += o.pending_points
        self.last_percents += o.last_percents
        self.pending_attempts |= o.pending_attempts
        self.mastery.merge(o.mastery)
        if o.last and (self.last is None or o.last[0] > self.last[0]):
            self.last = o.last
        return self

    def out(self):
        avg = round(sum(self.last_percents) / len(self.last_percents), 1) if self.last_percents else None
        return {"quizzes": self.quizzes, "parts_total": 2 * self.quizzes, "parts_done": self.parts_done,
                "attempts": self.attempts, "attempts_answered": self.answered, "study_time_s": int(round(self.study)),
                "avg_percent": avg, "pending_points": round(self.pending_points, 2),
                "pending_attempts": len(self.pending_attempts), "reviewed": self.reviewed, "hints": self.hints,
                "mastery": self.mastery.out(), "last_activity": self.last[1] if self.last else None}


# --------------------------------------------------------------------------- quiz et tentatives

def _result(grading, qid):
    layers = grading.get(qid)
    r = layers.get("result") if isinstance(layers, dict) else None
    if not isinstance(r, dict) or not all(_num(r.get(k)) for k in ("score", "max", "pending")):
        return None
    return float(r["score"]), float(r["max"]), float(r["pending"])


def _hint(hints, qid):
    n = hints.get(qid)
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


def _load_attempt(quiz, qd, path, root, errors):
    """Tentative recalculée contre le quiz actuel → dict interne, ou None (erreur signalée)."""
    rel = _rel(path, root)
    try:
        raw = ql.load_json(path)
    except FileNotFoundError:
        return None                            # quiz déplacé à la corbeille pendant le calcul : pas une erreur
    except (ValueError, OSError) as exc:
        errors.append({"path": rel, "error": str(exc)})
        return None
    if not isinstance(raw, dict):
        errors.append({"path": rel, "error": "tentative illisible : objet JSON attendu"})
        return None
    try:
        att = ql.compute(quiz, copy.deepcopy(raw))
    except Exception as exc:  # tentative ou quiz malformé : ignorer, ne jamais casser les statistiques
        errors.append({"path": rel, "error": f"tentative illisible ({type(exc).__name__}: {exc})"})
        return None
    answers = att.get("answers") if isinstance(att.get("answers"), dict) else {}
    grading = att.get("grading") if isinstance(att.get("grading"), dict) else {}
    hints = att.get("hints") if isinstance(att.get("hints"), dict) else {}
    parts = ql.attempt_parts(att)
    total, by_part, nonempty, results = Mastery(), {}, {}, {}
    for p in parts:
        m, answered = Mastery(), False
        for q in qd["by_part"][p]:
            res = _result(grading, q["id"])
            if res is None:
                continue
            results[q["id"]] = res
            m.add(res)
            total.add(res)
            answered = answered or ql.is_answered(q, answers.get(q["id"]))
        by_part[p], nonempty[p] = m, answered
    at = att["submitted_at"] if _text(att.get("submitted_at")) else None
    ts = _ts(at)
    return {
        "id": att["attempt_id"] if _text(att.get("attempt_id")) else f"{qd['id']}@{path.stem}",
        "key": rel, "at": at, "ts": ts,
        # même seconde : <ts>.json avant <ts>-2.json (ordre de création)
        "order": (ts if ts is not None else (_stem_ts(path.stem) or NEG_INF), _natural(path.stem)),
        "status": att.get("status"), "parts": parts, "total": total, "by_part": by_part,
        "nonempty": nonempty, "results": results, "hints": hints, "hints_total": ql.hints_total(att),
        "duration": float(ql.attempt_time(att) or 0),     # temps actif ; durée mur-à-mur d'une ancienne tentative > 3 h : ignorée
    }


def _load_quiz(entry, root, errors):
    """Quiz lisible → dict interne (tentatives, tentatives retenues, lignes QRow, maîtrise, kpis). Lève si malformé."""
    quiz, qdir = entry["quiz"], entry["dir"]
    if not isinstance(quiz, dict):
        raise ValueError("objet JSON attendu")
    if not _text(quiz.get("id")):
        raise ValueError("quiz sans id")
    raw_qs = quiz.get("questions")
    if not isinstance(raw_qs, list):
        raise ValueError("questions doit être une liste")
    questions = [q for q in raw_qs if isinstance(q, dict) and q.get("part") in ql.PARTS]
    if any(not _text(q.get("id")) for q in questions):
        raise ValueError("question sans id")
    course = quiz.get("course") if isinstance(quiz.get("course"), dict) else {}
    themes, declared = [], set()
    for t in quiz.get("themes") if isinstance(quiz.get("themes"), list) else []:
        tid = t.get("id") if isinstance(t, dict) else None
        if not _text(tid) or tid == AUTRES or tid in declared:
            continue
        declared.add(tid)
        themes.append({"id": tid, "label": _text(t.get("label")) or tid,
                       "concepts": _ids(t.get("concepts")), "keywords": _words(t.get("keywords"))})
    concept_labels = {}
    for c in quiz.get("concepts") if isinstance(quiz.get("concepts"), list) else []:
        if isinstance(c, dict) and _text(c.get("id")):
            concept_labels.setdefault(c["id"], _text(c.get("label")) or c["id"])
    info = {q["id"]: {"theme": q["theme"] if isinstance(q.get("theme"), str) and q["theme"] in declared else AUTRES,
                      "concepts": _ids(q.get("concepts"))} for q in questions}
    scope = quiz.get("scope") if isinstance(quiz.get("scope"), dict) else {}
    qd = {
        "id": quiz["id"], "dir": _rel(qdir, root), "course": course,
        "course_key": _text(course.get("dir")) or _rel(qdir.parent.parent, root),
        "title": quiz.get("title") if isinstance(quiz.get("title"), str) else None,
        "label": _text(scope.get("label")) or qdir.name,
        "created_at": quiz.get("created_at") if isinstance(quiz.get("created_at"), str) else None,
        "created_ts": _ts(quiz.get("created_at")),
        "keywords": _words(quiz.get("keywords")), "themes": themes, "concept_labels": concept_labels,
        "questions": questions, "info": info, "count": len(raw_qs),
        "by_part": {p: [q for q in questions if q["part"] == p] for p in ql.PARTS},
        "max_points": round(sum(float(q["points"]) for q in raw_qs if isinstance(q, dict) and _num(q.get("points"))), 2),
        "summary": ql.part_summary(quiz),
    }
    attempts = [a for a in (_load_attempt(quiz, qd, ap, root, errors) for ap in ql.attempt_paths(qdir)) if a]
    attempts.sort(key=lambda a: a["order"])
    retained = {}
    for p in ql.PARTS:
        cands = [a for a in attempts if p in a["parts"] and a["nonempty"].get(p)]
        retained[p] = cands[-1] if cands else None

    rows, mp, k, parts_out = [], PartMastery(), Kpis(), {}
    k.quizzes, k.attempts = 1, len(attempts)
    for a in attempts:
        k.answered += any(a["nonempty"].values())
        k.reviewed += a["status"] == "reviewed"
        k.hints += a["hints_total"]
        k.study += a["duration"]
        if a["ts"] is not None and (k.last is None or a["ts"] > k.last[0]):
            k.last = (a["ts"], a["at"])
    for p in ql.PARTS:
        r = retained[p]
        covering = [a for a in attempts if p in a["parts"]]
        pcts = [a["by_part"][p].out()["percent"] for a in covering if a["nonempty"].get(p)]
        last = r["by_part"][p].out()["percent"] if r else None
        hints = 0
        if r:
            k.parts_done += 1
            if last is not None:
                k.last_percents.append(last)
            if r["by_part"][p].pending > EPS:
                k.pending_attempts.add(r["key"])
            for q in qd["by_part"][p]:
                res = r["results"].get(q["id"])
                if res is None:
                    continue
                score, mx, pending = res
                n = _hint(r["hints"], q["id"])
                hints += n
                mp.add(p, res)
                rows.append({"q": q, "info": info[q["id"]], "res": res, "row": {
                    "quiz_id": qd["id"], "question_id": q["id"], "part": p,
                    "skill": q.get("skill") if isinstance(q.get("skill"), str) else None,
                    "score": round(score, 2), "max": round(mx, 2), "pending": round(pending, 2),
                    "correct": None if pending > EPS else abs(score - mx) <= EPS,
                    "attempt_id": r["id"], "at": r["at"], "hints": n}})
        summ = qd["summary"][p]
        parts_out[p] = {"status": STATUS.get(r["status"], "soumis") if r else "non_commence",
                        "questions": summ["questions"], "points": summ["points"], "minutes": summ["minutes"],
                        "attempts": len(covering), "best_percent": max((x for x in pcts if x is not None), default=None),
                        "last_percent": last, "last_attempt_id": r["id"] if r else None,
                        "last_at": r["at"] if r else None, "hints": hints}
    k.pending_points = mp.all.pending
    k.mastery.merge(mp.all)
    qd.update(attempts=attempts, retained=retained, rows=rows, mp=mp, kpis=k, parts=parts_out)
    return qd


# --------------------------------------------------------------------------- cours

def _course(key, qds):
    """Agrégats d'un cours → (Course, Kpis)."""
    qds = sorted(qds, key=lambda d: _natural(d["dir"]))
    recent = sorted(qds, key=lambda d: (d["created_ts"] if d["created_ts"] is not None else NEG_INF, _natural(d["dir"])),
                    reverse=True)
    quiz_pos = {d["id"]: i for i, d in enumerate(qds)}

    def meta(field):
        return next((_text(d["course"].get(field)) for d in recent if _text(d["course"].get(field))), None)

    cid = meta("id") or ql.slugify(key.rsplit("/", 1)[-1]) or key
    semester = meta("semester") or (key.split("/")[0] if "/" in key else None)

    # thèmes fusionnés par id : libellé et mots-clés du quiz le plus récent d'abord
    themes = {}

    def theme(tid, label):
        if tid not in themes:
            themes[tid] = {"label": label, "keywords": [], "quizzes": [], "concepts": [], "mp": PartMastery()}
        return themes[tid]

    home = {}
    for d in recent:
        for t in d["themes"]:
            th = theme(t["id"], t["label"])
            th["keywords"] = _words(th["keywords"] + t["keywords"])
            for c in t["concepts"]:
                home.setdefault(c, t["id"])
    for d in recent:
        for t in d["themes"]:
            for c in t["concepts"]:
                if home[c] == t["id"]:
                    _uniq_append(themes[t["id"]]["concepts"], c)
    order = []
    for d in qds:
        for t in d["themes"]:
            _uniq_append(order, t["id"])
            _uniq_append(themes[t["id"]]["quizzes"], d["id"])
        for q in d["questions"]:
            inf = d["info"][q["id"]]
            th = theme(inf["theme"], AUTRES_LABEL)
            _uniq_append(th["quizzes"], d["id"])
            for c in inf["concepts"]:
                if c not in home:
                    home[c] = inf["theme"]
                    th["concepts"].append(c)
    if AUTRES in themes:
        order.append(AUTRES)
    labels = {}
    for d in recent:
        for c, lab in d["concept_labels"].items():
            labels.setdefault(c, lab)

    # maîtrise : uniquement les résultats des tentatives retenues
    course_mp, course_k = PartMastery(), Kpis()
    concept_mp, concept_rows = {}, {}
    for d in qds:
        course_mp.merge(d["mp"])
        course_k.merge(d["kpis"])
        for r in d["rows"]:
            part = r["row"]["part"]
            themes[r["info"]["theme"]]["mp"].add(part, r["res"])
            for c in r["info"]["concepts"]:
                concept_mp.setdefault(c, PartMastery()).add(part, r["res"])
                concept_rows.setdefault(c, []).append(r)

    # questions de chaque thème, répondues ou non (ordre du cours), résultat de la tentative retenue s'il existe
    theme_qs = {tid: [] for tid in themes}
    for d in qds:
        answered = {r["row"]["question_id"]: r["row"] for r in d["rows"]}
        for q in d["questions"]:
            row = answered.get(q["id"])
            pts = q.get("points")
            max_points = round(float(pts), 2) if _num(pts) else (row["max"] if row else None)
            theme_qs[d["info"][q["id"]]["theme"]].append({
                "quiz_id": d["id"], "question_id": q["id"], "part": q["part"],
                "type": q.get("type") if isinstance(q.get("type"), str) else None,
                "prompt": q.get("prompt") if isinstance(q.get("prompt"), str) else "",
                "max_points": max_points,
                "score": row["score"] if row else None, "pending": row["pending"] if row else None,
                "correct": row["correct"] if row else None, "attempt_id": row["attempt_id"] if row else None})

    out_themes, weak = [], []
    for tid in order:
        th = themes[tid]
        concepts = []
        for c in th["concepts"]:
            m = concept_mp.get(c, PartMastery()).out()
            rows = concept_rows.get(c, [])
            concepts.append({"id": c, "label": labels.get(c, c), "mastery": m, "questions": [r["row"] for r in rows]})
            if m["percent"] is None:
                continue
            reread = []
            for r in rows:
                if r["row"]["correct"] is False:
                    ref = r["q"].get("source_ref") if isinstance(r["q"].get("source_ref"), dict) else {}
                    pages = ref.get("pages")
                    reread.append({"quiz_id": r["row"]["quiz_id"], "question_id": r["row"]["question_id"],
                                   "heading": " ; ".join(ql.ref_headings(ref)) or None,
                                   "pages": str(pages) if pages not in (None, "") else None})
            weak.append({"concept_id": c, "label": labels.get(c, c), "theme_id": tid,
                         "mastery": {f: v for f, v in m.items() if f != "by_part"}, "reread": reread})
        out_themes.append({"id": tid, "label": th["label"], "keywords": th["keywords"], "mastery": th["mp"].out(),
                           "quizzes": th["quizzes"], "concepts": concepts, "questions": theme_qs[tid]})
    weak.sort(key=lambda w: (w["mastery"]["percent"], w["label"].casefold(), w["concept_id"]))

    # mots-clés : union quiz + thèmes, dédoublonnés sans casse (quiz le plus récent d'abord)
    kws = {}
    for d in recent:
        carried = [(w, None) for w in d["keywords"]] + [(w, t["id"]) for t in d["themes"] for w in t["keywords"]]
        for w, tid in carried:
            e = kws.setdefault(w.casefold(), {"word": w, "quizzes": [], "themes": []})
            _uniq_append(e["quizzes"], d["id"])
            if tid:
                _uniq_append(e["themes"], tid)
    by_id = {d["id"]: d for d in qds}
    keywords = []
    for e in kws.values():
        e["quizzes"].sort(key=quiz_pos.get)
        e["themes"].sort(key=order.index)
        m = Mastery()
        for src in [themes[t]["mp"].all for t in e["themes"]] or [by_id[q]["mp"].all for q in e["quizzes"]]:
            m.merge(src)
        m = m.out()
        e["mastery"] = m if m["percent"] is not None else None
        keywords.append(e)

    trend = sorted(((a, d) for d in qds for a in d["attempts"] if any(a["nonempty"].values())), key=lambda x: x[0]["order"])
    course = {
        "key": key, "slug": course_slug({"semester": semester, "id": cid}), "id": cid,
        "name": meta("name") or key, "semester": semester, "kpis": course_k.out(), "mastery": course_mp.out(),
        "trend": [{"at": a["at"], "attempt_id": a["id"], "quiz_id": d["id"], "quiz_label": d["label"],
                   "parts": a["parts"], "percent": a["total"].out()["percent"]} for a, d in trend],
        "weakest": weak[:WEAKEST],
        "keywords": keywords,
        "themes": out_themes,
        "quizzes": [{"id": d["id"], "title": d["title"], "label": d["label"], "created_at": d["created_at"],
                     "keywords": d["keywords"],
                     "themes": [t["id"] for t in d["themes"]]
                     + ([AUTRES] if any(i["theme"] == AUTRES for i in d["info"].values()) else []),
                     "questions": d["count"], "max_points": d["max_points"], "attempts": len(d["attempts"]),
                     "parts": d["parts"], "mastery": d["mp"].out(),
                     "time_s": int(round(sum(a["duration"] for a in d["attempts"])))} for d in qds],
    }
    return course, course_k


# --------------------------------------------------------------------------- API

def build(root) -> dict:
    """Agrégats (pages de cours, thématiques) pour tous les quiz sous root (forme : docstring du module)."""
    root = Path(root)
    errors, by_course, quizzes_dirs = [], {}, {}
    root_real = root.resolve()
    for entry in ql.scan(root):
        if entry["quiz"] is None:
            errors.append({"path": _rel(entry["path"], root), "error": entry["error"]})
            continue
        try:
            qd = _load_quiz(entry, root, errors)
        except Exception as exc:  # quiz.json malformé : ignoré, signalé
            errors.append({"path": _rel(entry["path"], root), "error": f"quiz illisible ({type(exc).__name__}: {exc})"})
            continue
        by_course.setdefault(qd["course_key"], []).append(qd)
        quizzes_dirs.setdefault(qd["course_key"], entry["dir"].parent)       # le dossier quizzes/ SCANNÉ (jamais déduit du texte de quiz.json)

    semesters = {}
    for key, qds in by_course.items():
        try:
            course, k = _course(key, qds)
            # notes_count : la cheat sheet (toujours là) + les notes du cours, comme dans /api/index ; la page du cours et le menu de gauche
            # n'ont que ces statistiques (pastille « Notes ⑤ » dès le chargement, sans ouvrir la fenêtre)
            folder = quizzes_dirs.get(key)
            course["notes_count"] = ql.notes_count(folder) if folder is not None and ql._under(folder, root_real) else 1
        except Exception as exc:  # garde-fou : un cours incohérent ne casse pas les statistiques
            errors.append({"path": key, "error": f"cours illisible ({type(exc).__name__}: {exc})"})
            continue
        sem = semesters.setdefault(course["semester"] or AUTRES, {"courses": [], "kpis": Kpis()})
        sem["courses"].append(course)
        sem["kpis"].merge(k)
    total, out = Kpis(), []
    for skey in sorted(semesters, key=lambda s: (s == AUTRES, _natural(s))):
        sem = semesters[skey]
        total.merge(sem["kpis"])
        out.append({"key": skey, "label": AUTRES_LABEL if skey == AUTRES else skey, "kpis": sem["kpis"].out(),
                    "courses": sorted(sem["courses"], key=lambda c: (str(c["name"]).casefold(), c["key"]))})
    return {"schema_version": SCHEMA_VERSION, "generated_at": ql.now_iso(), "levels": dict(LEVELS),
            "kpis": total.out(), "errors": errors, "semesters": out}


def _pct(p):
    """66.7 → « 66,7 % », 60.0 → « 60 % », None → « non évalué »."""
    if p is None:
        return "non évalué"
    return (f"{p:.1f}".rstrip("0").rstrip(".") or "0").replace(".", ",") + " %"


def _pts(x):
    return (f"{x:.2f}".rstrip("0").rstrip(".") or "0").replace(".", ",")


def profile_text(data, course_key=None, limit=5) -> str:
    """Profil compact (fr, ≤ 900 caractères) à partir d'un résultat de build ; "" si aucune donnée."""
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 5
    courses = [c for s in data.get("semesters") or [] for c in s.get("courses") or []]
    if course_key is not None:
        courses = [c for c in courses if c.get("key") == course_key]
    if not courses or not sum(c["kpis"]["parts_done"] for c in courses):
        return ""
    multi = len(courses) > 1

    def prefix(c):
        return f"{c['name']} › " if multi else ""

    overall, parts = Mastery(), {p: Mastery() for p in ql.PARTS}
    done = total = answered = 0
    pending = 0.0
    for c in courses:
        m = c["mastery"]
        overall.add((m["score"], m["max"], m["pending"]))
        for p in ql.PARTS:
            b = m["by_part"][p]
            parts[p].add((b["score"], b["max"], b["pending"]))
        done += c["kpis"]["parts_done"]
        total += c["kpis"]["parts_total"]
        answered += c["kpis"]["attempts_answered"]
        pending += c["kpis"]["pending_points"]
    ov = overall.out()
    if multi:
        scope = f"{len(courses)} cours"
    else:
        scope = courses[0]["name"] + (f" ({courses[0]['semester']})" if courses[0].get("semester") else "")
    head = (f"Profil de révision — {scope} : maîtrise {_pct(ov['percent'])} ({LEVEL_LABELS[ov['level']]}) ; "
            + ", ".join(f"{ql.PART_LABELS[p]} {_pct(parts[p].out()['percent'])}" for p in ql.PARTS)
            + f" ; {done}/{total} parties faites, {answered} tentative(s).")
    if pending > EPS:
        head += f" {_pts(pending)} pt en attente de correction."

    themes = sorted(((t["mastery"]["percent"], prefix(c) + t["label"]) for c in courses for t in c["themes"]
                     if t["id"] != AUTRES and t["mastery"]["level"] in ("a_revoir", "en_cours")),
                    key=lambda x: (x[0], x[1].casefold()))
    concepts = sorted(((k["mastery"]["percent"], prefix(c) + k["label"]) for c in courses for t in c["themes"]
                       for k in t["concepts"] if k["mastery"]["level"] in ("a_revoir", "en_cours")),
                      key=lambda x: (x[0], x[1].casefold()))
    todo = [f"{prefix(c)}{q['label']} {ql.PART_LABELS[p]}" for c in courses for q in c["quizzes"]
            for p in ql.PARTS if q["parts"][p]["status"] == "non_commence" and q["parts"][p]["questions"]]

    def render(n):
        lines = [head]
        if themes:
            lines.append("Thèmes les plus faibles : " + " ; ".join(f"{lab} {_pct(p)}" for p, lab in themes[:n]) + ".")
        if concepts:
            lines.append("Concepts à revoir : " + " ; ".join(f"{lab} ({_pct(p)})" for p, lab in concepts[:n]) + ".")
        if todo:
            more = f" (+{len(todo) - n})" if len(todo) > n else ""
            lines.append("Parties non commencées : " + " ; ".join(todo[:n]) + more + ".")
        return "\n".join(lines)

    text = ""
    for n in range(limit, 0, -1):
        text = render(n)
        if len(text) <= PROFILE_MAX:
            return text
    return text[:PROFILE_MAX - 1] + "…"


def student_profile(root, course_key=None, limit=5) -> str:
    """Profil compact (fr) de l'étudiant pour le contexte du chat Claude ; "" si aucune donnée."""
    return profile_text(build(root), course_key, limit)
