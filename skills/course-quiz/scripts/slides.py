#!/usr/bin/env python3
"""Slides cliquables depuis la correction (module d'API de course-quiz, chargé par serve.py ; aussi utilisé par quiz.py).

Bibliothèque de slides d'un cours : <cours>/quizzes/slides/ = copies des PDF + manifest.json (schema.md, « Slides »).
Ce module fait trois choses :
  1. charger et valider le manifest (load_manifest, validate_manifest) ;
  2. résoudre chaque question d'un quiz en deck(s) + plages de pages PDF (parse_pages, parse_note, resolve_question,
     build_quiz_slides : fonctions pures, sans disque) ;
  3. servir (GET seulement ; Host déjà vérifié par serve.py ; jamais de chemin construit depuis la requête : `deck` est
     un id cherché dans le manifest, le fichier est celui du manifest, re-vérifié sous quizzes/slides/) :
       /api/quizzes/<id>/slides                          → les decks ; avec ?attempt=<id> d'une tentative existante du quiz
                                                           (la correction) : aussi decks et plages de chaque question
       /api/quizzes/<id>/slides/<deck>/pages/<n>.png     → page n du deck en PNG (pdftoppm, cache disque)
       /api/quizzes/<id>/slides/<deck>.pdf               → le PDF (Range : 200 / 206 / 416)
     URL canonique seulement : barre finale, « // », « %xx » ou zéros de tête (pages/003.png) → 404.
     Les mêmes decks, sans passer par un quiz (visionneuse « Course material », tous les decks du cours, pas seulement ceux des
     semaines d'un quiz ; cours résolu par quizlib.find_course comme la cheat sheet) :
       /api/courses/<slug>/slides                        → {available, decks (avec rev), reason?, message?, problems?}
       /api/courses/<slug>/slides/<deck>.pdf             → le PDF (mêmes règles que ci-dessus)
       /api/courses/<slug>/slides/<deck>/pages/<n>.png   → page n en PNG (mêmes règles : 403 inter-site, URL canonique…)

Ne jamais faire `import serve` ici : serve.py tourne en __main__, l'import créerait une seconde copie (autre WRITE_LOCK).
Les verrous de ce module sont les siens (par fichier de cache, et un sémaphore pour les rendus simultanés).
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402

SLIDES_DIR = "slides"                       # <cours>/quizzes/slides
MANIFEST = "manifest.json"
MANIFEST_VERSION = 1
KINDS = ("slides", "reader", "notes")
DECK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
DECK_FILE = re.compile(r"^[A-Za-z0-9._-]+\.pdf$")
PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,19}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_MANIFEST_BYTES = 2_000_000
MAX_NOTE_BYTES = 5_000_000                  # la plus grosse note réelle fait 140 Ko ; au-delà : note ignorée (repli sur les semaines du quiz)
MAX_PDF_BYTES = 250_000_000                 # au-delà : 413 (le PDF est lu en entier pour send_ranged)
MAX_PAGES = 20_000
MAX_OFFSET = 10_000
DPI_MIN, DPI_MAX, DPI_DEFAULT = 60, 200, 110
RENDER_TIMEOUT = 30                         # secondes par page
MAX_RENDERS = 3                             # pdftoppm simultanés
CACHE_MB_DEFAULT = 1000


def cache_limit_from_env(environ=None):
    """Limite du cache de rendus en octets, lue dans $QUIZ_SLIDES_CACHE_MB (Mo, décimales permises). Une valeur illisible
    (« abc », « nan », « inf », négative) ne doit pas lever à l'import : elle ferait répondre 500 à toutes les routes de slides.
    On prend alors la valeur par défaut (1000 Mo) et on le dit sur stderr (sauf $QUIZ_QUIET)."""
    environ = os.environ if environ is None else environ
    raw = environ.get("QUIZ_SLIDES_CACHE_MB")
    if raw is None or not str(raw).strip():
        return CACHE_MB_DEFAULT * 1_000_000
    try:
        mb = float(str(raw).strip())
        if not 0 <= mb < 1e9:                  # écarte NaN, infini et les valeurs négatives (comparaison fausse)
            raise ValueError("hors limites")
        return int(mb * 1_000_000)
    except ValueError:
        if not environ.get("QUIZ_QUIET"):
            sys.stderr.write(f"course-quiz: QUIZ_SLIDES_CACHE_MB={str(raw)[:40]!r} illisible (attendu un nombre de Mo "
                             f"≥ 0) : valeur par défaut, {CACHE_MB_DEFAULT} Mo\n")
        return CACHE_MB_DEFAULT * 1_000_000


CACHE_LIMIT = cache_limit_from_env()
PRUNE_EVERY = 25                            # rendus entre deux élagages du cache


def _int(x):
    """Vrai entier (les booléens n'en sont pas)."""
    return isinstance(x, int) and not isinstance(x, bool)


def _list(x):
    """`x` si c'est une liste, sinon [] : un quiz.json mal formé (`"questions": 5`) ne fait jamais lever le serveur."""
    return x if isinstance(x, list) else []


# --------------------------------------------------------------------------- pages citées (« p10–13, p20 »)

_DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_PWORD = r"(?:pp|p|pages?|slides?|sl)"
# Espaces : exactement ceux de JS (`\s` de RegExp et String.trim), pas ceux d'Unicode (qui comptent \x1c–\x1f et \x85 mais pas
# \ufeff) : slides.js et ce module doivent lire les mêmes citations (test de parité, tests/test_slides.py).
JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_WS = r"[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
# `[0-9]` et non `\d` (qui accepte « ３ » et que `int()` convertit) ; `(?a:…)` : « K » (kelvin) et « ſ » ne valent pas k / s
# sous IGNORECASE, comme dans JS.
PAGE_ELEM = re.compile(
    rf"^(?:(?P<prefix>(?a:[A-Za-z][A-Za-z0-9_-]*)){_WS}+)?(?:(?a:{_PWORD})\.?{_WS}*)?(?P<a>[0-9]{{1,5}})"
    rf"(?:{_WS}*[{_DASHES}]+{_WS}*(?:(?a:{_PWORD})\.?{_WS}*)?(?P<b>[0-9]{{1,5}}))?$", re.IGNORECASE)
PAGE_WORDS = {"p", "pp", "page", "pages", "slide", "slides", "sl"}


def parse_pages(text):
    """`source_ref.pages` → [{prefix, a, b, carry}], dans l'ordre cité (aucune exception, texte illisible ignoré).

    Éléments `[préfixe ]pA–B` séparés par « , » ou « ; » (tirets variés, « p. 26–32 », « pp. 3-4 », nombre nu après une
    virgule). Un préfixe (code de deck des notes de ML : `intro`, `reg`, `loss`…) vaut pour les éléments suivants du
    MÊME groupe (jusqu'au prochain « ; » ou préfixe) : `reg p16–20, loss p15` → reg, loss ; `p6–8, p38–39; loss p11–13`
    → sans préfixe, sans préfixe, loss. `prefix` = préfixe effectif (None si aucun) ; `carry` = dernier préfixe vu plus
    haut dans le texte, seulement quand `prefix` est None (repli du résolveur : `loss p5; p31–35`). Plage inversée remise
    à l'endroit ; page 0 ignorée."""
    out = []
    if not isinstance(text, str):
        return out
    carry = None
    for group in re.split(r"[;\n]", text):
        current = None
        for piece in group.split(","):
            piece = re.sub(r"\([^)]*\)", " ", piece).strip(JS_SPACE).rstrip(".").strip(JS_SPACE)
            m = PAGE_ELEM.match(piece)
            if not m:
                continue
            a = int(m.group("a"))
            b = int(m.group("b")) if m.group("b") else a
            if a > b:
                a, b = b, a
            if a < 1:
                continue
            prefix = m.group("prefix")
            if prefix and prefix.lower() in PAGE_WORDS:
                prefix = None
            if prefix:
                current = carry = prefix
            effective = prefix or current
            out.append({"prefix": effective, "a": a, "b": b, "carry": None if effective else carry})
    return out


def fmt_pages(ranges, prefix=None):
    """[(a, b)…] → « p10–13, p20 » (avec le préfixe de deck devant, s'il y en a un)."""
    text = ", ".join(f"p{a}" if a == b else f"p{a}–{b}" for a, b in ranges)
    return f"{prefix} {text}" if prefix and text else text


def merge_ranges(ranges):
    """Plages triées, celles qui se chevauchent ou se touchent fusionnées : [(4, 8), (6, 6), (9, 9)] → [[4, 9]]."""
    out = []
    for a, b in sorted((min(a, b), max(a, b)) for a, b in ranges):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def pdf_page(n, offset, pages):
    """Page du PDF pour la page `n` citée dans la note : n + page_offset, bornée à [1, pages]."""
    return max(1, min(int(n) + int(offset), int(pages)))


# --------------------------------------------------------------------------- manifest

def check_deck(raw):
    """Un deck brut du manifest → (deck normalisé | None, [problèmes]). Champ obligatoire invalide : deck écarté ;
    champ facultatif invalide : ignoré avec un problème."""
    problems = []
    if not isinstance(raw, dict):
        return None, ["deck : objet attendu"]
    did = raw.get("id")
    label = did if isinstance(did, str) else "?"
    if not isinstance(did, str) or not DECK_ID.fullmatch(did):
        return None, [f"deck {label!r} : id invalide (attendu {DECK_ID.pattern})"]
    fname = raw.get("file")
    if not isinstance(fname, str) or not DECK_FILE.fullmatch(fname) or fname.startswith("."):
        return None, [f"deck {did} : file invalide (attendu {DECK_FILE.pattern}, sans « / » ni « . » initial)"]
    weeks = raw.get("weeks")
    if (not isinstance(weeks, list) or not weeks or any(not _int(w) or w < 1 or w > 99 for w in weeks)):
        return None, [f"deck {did} : weeks doit être une liste non vide d'entiers ≥ 1"]
    pages = raw.get("pages")
    if not _int(pages) or not 1 <= pages <= MAX_PAGES:
        return None, [f"deck {did} : pages doit être un entier ≥ 1"]
    deck = {"id": did, "file": fname, "weeks": sorted(set(weeks)), "pages": pages}
    title = raw.get("title")
    deck["title"] = title.strip() if isinstance(title, str) and title.strip() else did
    kind = raw.get("kind", "slides")
    if kind not in KINDS:
        return None, [f"deck {did} : kind invalide {kind!r} (attendu : {', '.join(KINDS)})"]
    deck["kind"] = kind
    offset = raw.get("page_offset", 0)
    if _int(offset) and abs(offset) <= MAX_OFFSET:
        deck["page_offset"] = offset
    else:
        deck["page_offset"] = 0
        problems.append(f"deck {did} : page_offset doit être un entier (0 utilisé)")
    headings = raw.get("headings")
    if headings is None:
        deck["headings"] = []
    elif isinstance(headings, list) and all(isinstance(h, str) and h.strip() for h in headings):
        deck["headings"] = [h.strip() for h in headings]
    else:
        deck["headings"] = []
        problems.append(f"deck {did} : headings ignoré (liste de titres non vides attendue)")
    prefix = raw.get("page_prefix")
    if prefix is None:
        deck["page_prefix"] = None
    elif isinstance(prefix, str) and PREFIX_RE.fullmatch(prefix):
        deck["page_prefix"] = prefix
    else:
        deck["page_prefix"] = None
        problems.append(f"deck {did} : page_prefix ignoré (attendu {PREFIX_RE.pattern})")
    sha = raw.get("sha256")
    deck["sha256"] = sha if isinstance(sha, str) and SHA_RE.fullmatch(sha) else None
    if sha is not None and deck["sha256"] is None:
        problems.append(f"deck {did} : sha256 ignoré (64 caractères hexadécimaux en minuscules attendus)")
    return deck, problems


def validate_manifest(data):
    """Manifest déjà lu (JSON) → (manifest normalisé | None, [problèmes]). None = inutilisable (pas un objet, version
    inconnue, decks absents). Un deck invalide ou en double est écarté avec un problème, les autres restent."""
    if not isinstance(data, dict):
        return None, ["manifest : objet JSON attendu"]
    if data.get("version") != MANIFEST_VERSION or not _int(data.get("version")):
        return None, [f"manifest : version {data.get('version')!r} non prise en charge (attendu {MANIFEST_VERSION})"]
    raw_decks = data.get("decks")
    if not isinstance(raw_decks, list):
        return None, ["manifest : decks doit être une liste"]
    decks, problems, seen = [], [], set()
    for raw in raw_decks:
        deck, found = check_deck(raw)
        problems += found
        if deck is None:
            continue
        if deck["id"] in seen:
            problems.append(f"deck {deck['id']} : id en double (le premier est conservé)")
            continue
        seen.add(deck["id"])
        decks.append(deck)
    course = data.get("course") if isinstance(data.get("course"), dict) else {}
    return {"version": MANIFEST_VERSION, "course": course, "decks": decks}, problems


_MANIFESTS = {}                             # chemin → (mtime_ns, taille, résultat de load_manifest)
_CACHE_GUARD = threading.Lock()


NO_MANIFEST = {"ok": False, "manifest": None, "problems": [], "code": "no_manifest",
               "message": "No slides library for this course yet."}


def load_manifest(slides_dir):
    """Manifest de <slides_dir>/manifest.json → {ok, manifest, problems, code, message}. Ne lève jamais.
    `code` (si pas ok) : "no_manifest" (dossier ou fichier absent) | "invalid_manifest" (illisible, version inconnue…).
    Les PDF ne sont PAS vérifiés ici (voir deck_file) : le résultat est mis en cache selon (mtime, taille)."""
    path = Path(slides_dir) / MANIFEST
    try:
        st = path.stat()
    except OSError:
        return dict(NO_MANIFEST, problems=[])
    key = str(path)
    try:                                              # comme les PDF (deck_file) : un lien symbolique sortant n'est pas lu
        inside = path.resolve().parent == Path(slides_dir).resolve()
    except (OSError, RuntimeError):
        inside = False
    with _CACHE_GUARD:
        hit = _MANIFESTS.get(key)
        if inside and hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
    if not inside or not path.is_file() or st.st_size > MAX_MANIFEST_BYTES:
        result = {"ok": False, "manifest": None, "code": "invalid_manifest", "message": "The slides manifest is unreadable.",
                  "problems": ["manifest illisible, trop gros, ou lien symbolique qui sort du dossier slides (refusé)"]}
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            manifest, problems = validate_manifest(data)
        except OSError:                               # son message contient le chemin absolu : il part dans `problems`
            manifest, problems = None, ["manifest illisible (lecture impossible)"]
        except ValueError as exc:                     # JSONDecodeError, UnicodeDecodeError : message sans chemin
            manifest, problems = None, [f"manifest illisible : {exc}"]
        except RecursionError:                        # « [[[[… » sur des dizaines de milliers de niveaux : json.loads dépasse la pile
            manifest, problems = None, ["manifest illisible : imbrication trop profonde"]
        if manifest is None:
            result = {"ok": False, "manifest": None, "problems": problems, "code": "invalid_manifest",
                      "message": "The slides manifest is invalid."}
        else:
            result = {"ok": True, "manifest": manifest, "problems": problems, "code": None, "message": None}
    with _CACHE_GUARD:
        if len(_MANIFESTS) > 64:
            _MANIFESTS.clear()
        _MANIFESTS[key] = (st.st_mtime_ns, st.st_size, result)
    return result


def deck_file(slides_dir, deck):
    """Chemin du PDF d'un deck du manifest, ou None. Jamais construit depuis la requête : `deck["file"]` vient du
    manifest (déjà contraint par DECK_FILE) ; ni séparateur ni « .. » toléré ici non plus, le chemin résolu doit rester
    directement sous slides_dir (lien symbolique sortant refusé) et être un fichier."""
    try:
        name = deck["file"]
        if not isinstance(name, str) or Path(name).name != name or name in ("", ".", ".."):
            return None
        base = Path(slides_dir).resolve()
        real = (base / name).resolve()
    except (OSError, RuntimeError, KeyError, TypeError):
        return None
    if real.parent != base or not real.is_file():
        return None
    return real


def usable_decks(slides_dir, manifest):
    """Decks du manifest dont le PDF existe : (decks, [problèmes pour les absents])."""
    decks, problems = [], []
    for deck in manifest["decks"]:
        if deck_file(slides_dir, deck) is None:
            problems.append(f"deck {deck['id']} : fichier {deck['file']} absent de quizzes/slides/")
        else:
            decks.append(deck)
    return decks, problems


# --------------------------------------------------------------------------- note : titres, semaines

def parse_note(lines):
    """Titres `#`…`######` de la note (hors blocs de code) : [{line, level, title, week, path, keys}].

    `week` = numéro du `# Week N` qui contient le titre (sa POSITION dans la note, jamais `scope.weeks` du quiz) ou None ;
    `path` = titres nettoyés des ancêtres puis du titre ; `keys` = norm_key de chaque élément de `path`."""
    weeks = ql.week_ranges(lines)
    spans = sorted((a, b, n) for n, (a, b) in weeks.items())
    out, stack, fence = [], [], False
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        m = ql.HEADING.match(line)
        if fence or not m:
            continue
        level = len(m.group(1))
        title = ql.clean_heading(m.group(2))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        path = [t for _, t in stack]
        week = next((n for a, b, n in spans if a <= i <= b), None)
        out.append({"line": i, "level": level, "title": title, "week": week, "path": path,
                    "keys": [ql.norm_key(t) for t in path]})
    return out


def ref_alternatives(ref):
    """Lectures possibles d'un titre cité par une question : le texte entier comme un seul titre (un titre peut contenir
    « > » ou « / »), puis découpé en chemin « A › B » (« › », ou « > » hors des formules `$…$`). `⁄` (U+2044) → `/`."""
    ref = str(ref).replace("\u2044", "/").strip()
    if not ref:
        return []
    alts = [[ref]]
    guarded = re.sub(r"\$[^$]*\$", lambda m: m.group(0).replace(">", "\0"), ref)
    parts = [p.replace("\0", ">").strip() for p in re.split(r"\s*(?:›|>)\s*", guarded)]
    parts = [p for p in parts if p]
    if len(parts) > 1:
        alts.append(parts)
    return alts


def match_ref(headings, ref):
    """Titres de la note désignés par `ref` : le chemin cité doit terminer le chemin du titre (comparaison souple,
    norm_key) ; un titre seul (sans son `##` parent) est accepté. [] si rien."""
    for alt in ref_alternatives(ref):
        keys = [k for k in (ql.norm_key(ql.clean_heading(p)) for p in alt) if k]
        if not keys:
            continue
        hits = [h for h in headings if len(keys) <= len(h["keys"]) and h["keys"][-len(keys):] == keys]
        if hits:
            return hits
    return []


def quiz_weeks(quiz, lines=None):
    """Semaines du quiz : scope.weeks ∪ source.selector.weeks ; à défaut, semaines de la note recouvertes par
    source.ranges (quiz fait avec --lines)."""
    weeks = set()
    scope = quiz.get("scope") if isinstance(quiz.get("scope"), dict) else {}
    src = quiz.get("source") if isinstance(quiz.get("source"), dict) else {}
    selector = src.get("selector") if isinstance(src.get("selector"), dict) else {}
    for coll in (scope.get("weeks"), selector.get("weeks")):
        if isinstance(coll, list):
            weeks |= {w for w in coll if _int(w)}
    if not weeks and lines and isinstance(src.get("ranges"), list):
        try:
            for n, (a, b) in ql.week_ranges(lines).items():
                if any(isinstance(r, (list, tuple)) and len(r) == 2 and r[0] <= b and r[1] >= a for r in src["ranges"]):
                    weeks.add(n)
        except TypeError:
            pass
    return weeks


# --------------------------------------------------------------------------- résolution question → decks → pages

def _deck_lists(deck, key):
    """Le titre `key` (norm_key) figure-t-il dans les `headings` du deck ? Égalité, ou préfixe d'au moins 6 caractères
    (le manifest peut tronquer ou compléter un titre)."""
    for h in deck["headings"]:
        hk = ql.norm_key(ql.clean_heading(h))
        if hk and (hk == key or (min(len(hk), len(key)) >= 6 and (hk.startswith(key) or key.startswith(hk)))):
            return True
    return False


def heading_score(deck, matched):
    """Indices des `headings` du deck pour les titres de note résolus : +2 si le titre lui-même y figure, +1 par ancêtre
    (départage deux decks d'une même semaine, p. ex. Micro Ch3a / Ch3b pour un titre qu'ils ont en commun)."""
    score = 0
    for h in matched:
        if h["week"] not in deck["weeks"]:
            continue
        last = len(h["keys"]) - 1
        for depth, key in enumerate(h["keys"]):
            if key and _deck_lists(deck, key):
                score += 2 if depth == last else 1
    return score


def _prefix_match(deck, prefix):
    return bool(prefix and deck["page_prefix"] and deck["page_prefix"].lower() == prefix.lower())


def heading_owners(pool, matched):
    """Decks de `pool` auxquels les titres résolus renvoient, dans l'ordre de `pool` : pour chaque titre, le seul deck de sa
    semaine, sinon les decks de la semaine dont les `headings` le listent (le meilleur score, parent compris) ; un titre que
    rien ne départage n'apporte aucune information. Plus d'un deck = les titres de la question vivent dans des decks
    différents (deux chapitres d'une même semaine, deux semaines) : sans préfixe de page dans la citation, impossible de
    dire à quel deck va chaque page, l'interface doit proposer les decks candidats."""
    found = set()
    for h in matched:
        serving = [d for d in pool if h["week"] in d["weeks"]]
        scores = [heading_score(d, [h]) for d in serving]
        if len(serving) == 1:
            found.add(serving[0]["id"])
        elif serving and max(scores) > 0:
            found |= {d["id"] for d, s in zip(serving, scores) if s == max(scores)}
    return [d for d in pool if d["id"] in found]


def _best(decks, key):
    """Decks à égalité sur la meilleure clé (ordre du manifest conservé)."""
    scored = [(key(d), d) for d in decks]
    top = max(s for s, _ in scored)
    return [d for s, d in scored if s == top]


def clip_ranges(cited, deck):
    """Plages citées [(a, b)…] → (plages PDF [[a, b]…] bornées à [1, pages], plages citées hors du deck [(a, b)…]).
    Plage partiellement hors du deck : tronquée ; entièrement hors : écartée."""
    kept, dropped = [], []
    off, pages = deck["page_offset"], deck["pages"]
    for a, b in cited:
        lo, hi = a + off, b + off
        if hi < 1 or lo > pages:
            dropped.append((a, b))
        else:
            kept.append((max(lo, 1), min(hi, pages)))
    return merge_ranges(kept), dropped


def resolve_question(source_ref, decks, headings, qweeks):
    """Une `source_ref` → {decks, ranges, cited, label, groups, ambiguous, weeks, dropped, reason, guess}.

    Pure (aucun disque). `decks` = decks utilisables du manifest ; `headings` = parse_note(note) (liste vide si la note
    est introuvable) ; `qweeks` = quiz_weeks(). Étapes :
      1. chaque titre de `source_ref.heading` (str ou liste) → titres de la note (match_ref) ; un titre présent dans
         plusieurs semaines : celles du quiz si possible ; semaines = positions des titres dans la note ;
      2. sans titre retrouvé : semaines du quiz ; sans semaine du tout : decks dont `pages` ≥ la plus grande page citée
         (`guess`) ;
      3. decks = ceux dont `weeks` recoupe ces semaines ; plusieurs decks : préfixe de page explicite (ML : `loss p5`),
         `headings` du deck, plages qui tiennent dans le deck, deck sans `page_prefix` pour les pages sans préfixe ;
         encore plusieurs → tous (`ambiguous`), l'interface propose un sélecteur ;
      4. pages citées + `page_offset`, bornées à [1, pages] (`ranges`, pages PDF ; `cited`, numéros de la note).
    `ranges`, `cited`, `label` et le premier de `decks` décrivent le premier groupe (le cas courant : un seul) ;
    `groups` liste tous les groupes (un par deck ou ensemble de decks ex æquo). `reason` (None si tout va bien) :
    "no_deck" (aucun deck pour ces semaines), "no_pages", "out_of_range" (toutes les pages hors du deck), "deck_missing" (tous
    les préfixes cités désignent un deck absent de la bibliothèque). `missing` (seulement s'il y en a) : [{prefix, label}], les
    citations `intro p12–16` dont le deck est absent : jamais résolues vers un autre deck."""
    ref = source_ref if isinstance(source_ref, dict) else {}
    elements = parse_pages(ref.get("pages"))
    matched = []
    for h in ql.ref_headings(ref):
        hits = match_ref(headings, h)
        in_quiz = [x for x in hits if x["week"] in qweeks]
        matched += in_quiz or hits
    weeks = sorted({h["week"] for h in matched if h["week"] is not None})
    guess = False
    if not weeks:
        weeks = sorted(qweeks)
    candidates = [d for d in decks if set(d["weeks"]) & set(weeks)]
    if not weeks and elements:                    # aucune semaine connue : derniers recours, les decks assez longs
        top = max(e["b"] for e in elements)
        candidates = [d for d in decks if d["pages"] >= top]
        guess = True
    result = {"decks": [], "ranges": [], "cited": [], "label": "", "groups": [], "ambiguous": False, "weeks": weeks,
              "dropped": [], "reason": None}
    if guess:
        result["guess"] = True
    if not candidates:
        result["reason"] = "no_deck"
        return result

    for i, e in enumerate(elements):
        e["i"] = i
    prefixed = [e for e in elements if e["prefix"]]
    plain = [e for e in elements if not e["prefix"]]
    # Un préfixe explicite (ML : intro, reg, loss) désigne un deck précis, dont les numéros de page ne valent que pour lui.
    # Si la bibliothèque a des decks à préfixe et aucun n'a celui-là, le deck cité n'y est pas (PDF absent, retiré du manifest,
    # préfixe inconnu) : on ne devine pas un autre deck de la semaine (sa page 12 n'est pas celle qu'on cite), on le dit.
    # Sans aucun préfixe dans la bibliothèque, un mot devant les pages n'est qu'une manière d'écrire : titres et semaines décident.
    known = {d["page_prefix"].lower() for d in decks if d["page_prefix"]}
    absent = [e for e in prefixed if known and e["prefix"].lower() not in known]
    if absent:
        prefixed = [e for e in prefixed if not any(e is a for a in absent)]
        by_prefix = {}
        for e in absent:
            by_prefix.setdefault(e["prefix"].lower(), (e["prefix"], []))[1].append((e["a"], e["b"]))
        result["missing"] = [{"prefix": pre, "label": fmt_pages(merge_ranges(ranges), pre)} for pre, ranges in by_prefix.values()]
        if not prefixed and not plain:
            result["reason"] = "deck_missing"
            return result
    assigned = []                                  # (liste de decks ex æquo, [éléments])

    def place(els, pick):
        for tied, group in assigned:
            if [d["id"] for d in tied] == [d["id"] for d in pick]:
                group.extend(els)
                return
        assigned.append((pick, list(els)))

    def fits(d, e):
        return e["a"] + d["page_offset"] >= 1 and e["b"] + d["page_offset"] <= d["pages"]

    for e in prefixed:                             # un préfixe explicite désigne le deck de ces semaines qui le porte
        place([e], _best(candidates, lambda d, e=e: (_prefix_match(d, e["prefix"]), heading_score(d, matched), fits(d, e))))
    if plain:
        # Annexe bis : une page sans préfixe est une page d'un deck sans page_prefix (ML : la semaine 2 n'en a pas, les
        # autres si). C'est la règle, pas un départage : tant qu'un tel deck est candidat, aucun deck à préfixe ne reçoit
        # ces pages — que `p10–14` suive ou précède `loss p11–13` dans la citation (carry : seulement sans deck sans préfixe).
        carry = next((e["carry"] for e in plain if e["carry"]), None)
        pool = [d for d in candidates if not d["page_prefix"]] or candidates
        pick = _best(pool, lambda d: (sum(fits(d, e) for e in plain), heading_score(d, matched), int(_prefix_match(d, carry))))
        owners = heading_owners(pool, matched)
        if len(owners) > 1 and not any(_prefix_match(d, carry) for d in pool):
            pick = [d for d in owners if any(fits(d, e) for e in plain)] or owners     # titres de decks différents : les candidats
        place(plain, pick)
    if not elements:                               # titres sans pages : seulement le deck de la semaine
        assigned = [(_best(candidates, lambda d: heading_score(d, matched)), [])]
        result["reason"] = "no_pages"
    assigned.sort(key=lambda pair: min((e["i"] for e in pair[1]), default=0))

    for tied, els in assigned:
        cited = merge_ranges([(e["a"], e["b"]) for e in els])
        pdf, dropped = clip_ranges(cited, tied[0])
        for other in tied[1:]:                     # ex æquo : garder la lecture qui laisse le moins de pages hors du deck
            more, miss = clip_ranges(cited, other)
            if len(miss) < len(dropped):
                pdf, dropped = more, miss
        prefix = next((e["prefix"] for e in els if e["prefix"]), None)
        result["groups"].append({"decks": [d["id"] for d in tied], "ranges": pdf, "cited": cited,
                                 "label": fmt_pages(cited, prefix), "prefix": prefix,
                                 "dropped": [fmt_pages([r]) for r in dropped]})
    first = result["groups"][0]
    result["decks"] = list(dict.fromkeys(i for g in result["groups"] for i in g["decks"]))
    result["ranges"], result["cited"], result["label"] = first["ranges"], first["cited"], first["label"]
    result["dropped"] = [x for g in result["groups"] for x in g["dropped"]]
    result["ambiguous"] = any(len(g["decks"]) > 1 for g in result["groups"])
    if elements and not any(g["ranges"] for g in result["groups"]):
        result["reason"] = "out_of_range"
    return result


def _deck_view(deck):
    view = {k: deck[k] for k in ("id", "title", "kind", "pages", "weeks", "page_offset")}
    if deck["page_prefix"]:
        view["page_prefix"] = deck["page_prefix"]
    return view


def build_quiz_slides(quiz, decks, lines=None, problems=None, detail=True, parts=None):
    """Réponse de GET /api/quizzes/<id>/slides : {available, detail, reason?, message?, decks, questions}. Pure (le contenu
    de la note, `lines`, est fourni par l'appelant ; None = note introuvable → repli sur les semaines du quiz).

    `detail` faux : SEULE la liste des decks des semaines du quiz, `questions` vide. Le détail par question (decks, plages
    de pages, `label`) révèle d'où vient chaque question : `GET /api/quizzes/<id>` retire volontairement `source_ref`
    avant la correction, donc le serveur ne le donne que pour une tentative existante (`?attempt=<id>`, voir handle).
    `parts` (liste de parties, ex. ["core"]) : seules les questions de ces parties ont un détail (la correction d'une tentative
    Concept ne montre rien des questions d'Approfondir, pas encore passées) ; None = toutes."""
    headings = parse_note(lines) if lines else []
    qweeks = quiz_weeks(quiz, lines)
    questions = {}
    for q in _list(quiz.get("questions")) if detail else []:
        if not isinstance(q, dict) or not isinstance(q.get("id"), str) or not isinstance(q.get("source_ref"), dict):
            continue
        if parts is not None and q.get("part") in ql.PARTS and q.get("part") not in parts:
            continue
        ref = q["source_ref"]
        if not ref.get("pages") and not ql.ref_headings(ref):
            continue
        res = resolve_question(ref, decks, headings, qweeks)
        questions[q["id"]] = {k: v for k, v in res.items() if v is not None}
    wanted = {i for r in questions.values() for i in r["decks"]}
    wanted |= {d["id"] for d in decks if set(d["weeks"]) & qweeks}
    shown = [d for d in decks if d["id"] in wanted]
    out = {"available": bool(shown), "detail": bool(detail), "decks": [_deck_view(d) for d in shown], "questions": questions}
    if not shown:
        sorted_weeks = ", ".join(str(w) for w in sorted(qweeks)) or "?"
        out.update(reason="no_deck", message=f"No slides for week {sorted_weeks} of this quiz in the course library.")
    if problems:
        out["problems"] = problems
    return out


# --------------------------------------------------------------------------- note du vault (cache)

_NOTES = {}                                 # chemin → (mtime_ns, taille, lignes)


def note_path(quiz):
    """Chemin de la note du quiz (vault + source.note) ou None. Un quiz.json mal formé (source qui n'est pas un objet,
    note qui n'est pas un texte, vault numérique…) donne None au lieu de lever : ql.note_path_of fait `.get` et `Path()`
    sur ce qu'il trouve."""
    src = quiz.get("source") if isinstance(quiz, dict) else None
    if not isinstance(src, dict) or not isinstance(src.get("note"), str) or not src["note"].strip():
        return None
    vault = src.get("vault")
    try:
        return ql.note_path_of({"source": {"note": src["note"], "vault": vault if isinstance(vault, str) else None}})
    except (TypeError, ValueError, OSError):
        return None


def read_note_lines(quiz):
    """Lignes de la note du quiz (vault + source.note) ou None. Mise en cache selon (mtime, taille).

    Jamais d'autre chose qu'un fichier ordinaire de MAX_NOTE_BYTES au plus : source.note peut désigner n'importe quel chemin
    absolu (`/dev/zero` se lit sans fin, un tube nommé bloque le thread qui répond), et cette route part à chaque page de
    résultats. Ouverture sans blocage, vérification sur le descripteur (pas de course entre le contrôle et la lecture) et
    lecture bornée (le fichier peut grossir entre-temps)."""
    path = note_path(quiz)
    if path is None:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0))
    except (OSError, ValueError):
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_NOTE_BYTES:
            return None
        key = str(path)
        with _CACHE_GUARD:
            hit = _NOTES.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(MAX_NOTE_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > MAX_NOTE_BYTES:
        return None
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None
    with _CACHE_GUARD:
        if len(_NOTES) > 32:
            _NOTES.clear()
        _NOTES[key] = (st.st_mtime_ns, st.st_size, lines)
    return lines


def slides_dir_of(root, entry):
    """Dossier quizzes/slides du cours d'une entrée de scan() — jamais plus loin que la racine —, ou None."""
    if ql.course_dir_of(root, entry) is None:
        return None
    return ql._under(Path(entry["dir"]).parent / SLIDES_DIR, Path(root).resolve())


def library_at(sdir):
    """(résultat de load_manifest, decks utilisables, dossier slides) de la bibliothèque `sdir` (<cours>/quizzes/slides, déjà
    vérifié sous la racine, ou None). Dossier absent : « no_manifest », sans toucher au disque (jamais de chemin prévisible à
    lire). Partagé par les routes d'un quiz et celles d'un cours."""
    if sdir is None or not sdir.is_dir():
        return dict(NO_MANIFEST, problems=[]), [], None
    loaded = load_manifest(sdir)
    if not loaded["ok"]:
        return loaded, [], sdir
    decks, missing = usable_decks(sdir, loaded["manifest"])
    return {**loaded, "problems": loaded["problems"] + missing}, decks, sdir


def course_slides(root, entry):
    """(résultat de load_manifest, decks utilisables, dossier slides) d'un quiz du scan. Dossier absent ou hors de la
    racine (lien symbolique sortant) : « no_manifest »."""
    return library_at(slides_dir_of(root, entry))


def slides_dir_of_course(root, course):
    """Dossier quizzes/slides d'un cours de quizlib.find_course — jamais plus loin que la racine —, ou None."""
    return ql._under(Path(course["quizzes_dir"]) / SLIDES_DIR, Path(root).resolve())


def with_revs(views, decks, sdir):
    """Ajoute `rev` à chaque vue de deck (clé d'URL des pages en PNG : cache navigateur d'une heure), si le PDF se lit."""
    files = {d["id"]: deck_file(sdir, d) for d in decks}
    for view in views:
        rev = deck_rev(files[view["id"]]) if files.get(view["id"]) else None
        if rev:
            view["rev"] = rev
    return views


def read_attempt(entry, attempt_id):
    """La tentative (dict) désignée par `attempt_id` (valeur brute de `?attempt=`) si elle est celle d'une tentative EXISTANTE de
    ce quiz, sinon None. Aucun chemin n'est construit sans avoir passé ATTEMPT_ID ; l'identifiant doit commencer par l'id du
    quiz demandé ; le fichier doit se lire."""
    quiz = entry["quiz"]
    qid = quiz.get("id") if isinstance(quiz, dict) else None
    if not isinstance(attempt_id, str) or not isinstance(qid, str) or not ql.ATTEMPT_ID.match(attempt_id):
        return None
    owner, stem = attempt_id.split("@", 1)
    if owner != qid:
        return None
    path = Path(entry["dir"]) / "attempts" / f"{stem}.json"
    try:
        data = ql.load_json(path) if path.is_file() else None
    except (ValueError, OSError):
        return None
    return data if isinstance(data, dict) else None


def attempt_belongs(entry, attempt_id):
    """`attempt_id` est-il celui d'une tentative EXISTANTE de ce quiz ? (voir `read_attempt`)"""
    return read_attempt(entry, attempt_id) is not None


def quiz_slides(root, entry, detail=True, parts=None):
    """Réponse de /slides pour un quiz du scan. `detail` : résolution par question (réservée à la correction d'une tentative
    existante, voir `read_attempt`) ; sinon la seule liste des decks. `parts` : parties de cette tentative (voir build_quiz_slides)."""
    loaded, decks, sdir = course_slides(root, entry)
    if not loaded["ok"]:
        return {"available": False, "detail": bool(detail), "reason": loaded["code"], "message": loaded["message"],
                "decks": [], "questions": {}}
    quiz = entry["quiz"]
    out = build_quiz_slides(quiz, decks, read_note_lines(quiz), loaded["problems"], detail=detail, parts=parts)
    with_revs(out["decks"], decks, sdir)              # `rev` : clé d'URL des pages en PNG (cache navigateur d'une heure)
    return out


def course_slides_view(root, course):
    """Réponse de GET /api/courses/<slug>/slides : TOUS les decks utilisables du manifest du cours, dans l'ordre du manifest
    (sans filtrer par les semaines d'un quiz), chacun avec les champs de la vue d'un quiz + `rev`. Pas de manifest, manifest
    invalide ou sans deck utilisable : `available: false` avec `reason` (no_manifest | invalid_manifest | no_deck) et `message`
    (toujours 200). `problems` seulement quand le manifest est lisible."""
    loaded, decks, sdir = library_at(slides_dir_of_course(root, course))
    if not loaded["ok"]:
        return {"available": False, "reason": loaded["code"], "message": loaded["message"], "decks": []}
    out = {"available": bool(decks), "decks": with_revs([_deck_view(d) for d in decks], decks, sdir)}
    if not decks:
        out.update(reason="no_deck", message="No usable slide deck in this course's library.")
    if loaded["problems"]:
        out["problems"] = loaded["problems"]
    return out


# --------------------------------------------------------------------------- rendu PNG (pdftoppm) et cache

_SEM = threading.BoundedSemaphore(MAX_RENDERS)
_LOCKS = [threading.Lock() for _ in range(64)]    # verrous « par fichier » répartis par hachage : mémoire bornée
_SHAS = {}                                        # (chemin, mtime_ns, taille) → sha256 du PDF
_RENDERS = [0]


class RenderError(Exception):
    """Rendu impossible : `status` HTTP et `message` (en anglais, montré à l'interface)."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def pdf_sha256(path):
    """sha256 du PDF (clé du cache disque), calculé une fois par version du fichier (chemin, mtime, taille)."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _CACHE_GUARD:
        sha = _SHAS.get(key)
    if sha:
        return sha
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    with _CACHE_GUARD:
        if len(_SHAS) > 256:
            _SHAS.clear()
        _SHAS[key] = h.hexdigest()
    return h.hexdigest()


def clamp_dpi(raw):
    """dpi demandé (str | int | None) → entier borné à [DPI_MIN, DPI_MAX] ; ValueError si ce n'est pas un entier."""
    if raw is None or raw == "":
        return DPI_DEFAULT
    if not re.fullmatch(r"[0-9]{1,5}", str(raw)):
        raise ValueError("dpi must be an integer")
    return max(DPI_MIN, min(DPI_MAX, int(raw)))


def render_width(dpi):
    """Largeur en pixels de l'image pour un `dpi` demandé : celle qu'une diapositive standard de 13,33 pouces (960 pt) aurait
    à ce dpi (110 → 1467 px). Les PDF de slides ont des pages de 450 à 1920 pt de large : `pdftoppm -r` donnerait des
    images de 700 à 3000 px (4 Mo et 6 s de rendu pour une page de 1920 pt) ; une largeur fixée donne des images
    comparables, sans connaître la taille de la page (`-scale-to-x W -scale-to-y -1` conserve les proportions)."""
    return round(dpi * 40 / 3)


def cache_root(root):
    return Path(root) / ".course-quiz" / "slides-cache"


def prune_cache(croot, limit=CACHE_LIMIT):
    """Si le cache dépasse `limit` octets : supprime les PNG les plus anciens jusqu'à 80 % de la limite ; efface aussi
    les dossiers de rendu interrompus (.tmp de plus d'une heure). Renvoie le nombre d'éléments supprimés."""
    files, total, removed, now = [], 0, 0, time.time()
    try:
        for sub in croot.iterdir():
            if sub.name == ".tmp":
                for old in sub.iterdir():
                    try:
                        if now - old.stat().st_mtime > 3600:
                            shutil.rmtree(old, ignore_errors=True)
                            removed += 1
                    except OSError:
                        pass
                continue
            for p in sub.glob("*.png"):
                try:
                    st = p.stat()
                except OSError:
                    continue
                files.append((st.st_mtime, st.st_size, p))
                total += st.st_size
    except OSError:
        return removed
    if total <= limit:
        return removed
    for _, size, p in sorted(files):
        if total <= limit * 0.8:
            break
        try:
            p.unlink()
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def render_page(pdf, page, dpi, croot):
    """PNG de la page `page` (1-indexée) du PDF → chemin du fichier du cache (<croot>/<sha256 du pdf>/<page>-<dpi>.png).

    pdftoppm est lancé par liste d'arguments (jamais de shell), à la largeur render_width(dpi), au plus MAX_RENDERS à la
    fois, RENDER_TIMEOUT secondes chacun ; le fichier est écrit à côté puis déplacé (atomique) ; un verrou par fichier évite le double rendu."""
    sha = pdf_sha256(pdf)
    folder = croot / sha
    target = folder / f"{page}-{dpi}.png"
    if target.is_file():
        return target
    with _LOCKS[hash(str(target)) % len(_LOCKS)]:
        if target.is_file():                          # un autre thread vient de le produire
            return target
        folder.mkdir(parents=True, exist_ok=True)
        with _SEM:
            tmp_root = croot / ".tmp"
            tmp_root.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix="render-", dir=tmp_root))
            try:
                cmd = ["pdftoppm", "-png", "-scale-to-x", str(render_width(dpi)), "-scale-to-y", "-1", "-f", str(page),
                       "-l", str(page), "-singlefile", str(pdf), str(tmp / "page")]
                try:
                    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=RENDER_TIMEOUT,
                                          env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"})
                except FileNotFoundError:
                    raise RenderError(HTTPStatus.SERVICE_UNAVAILABLE,
                                      "pdftoppm is not installed (install poppler-utils) — slides cannot be shown as images")
                except subprocess.TimeoutExpired:
                    raise RenderError(HTTPStatus.GATEWAY_TIMEOUT, f"rendering page {page} took more than {RENDER_TIMEOUT} s")
                out = tmp / "page.png"
                if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
                    raise RenderError(HTTPStatus.INTERNAL_SERVER_ERROR, f"could not render page {page} of this PDF")
                os.replace(out, target)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    _RENDERS[0] += 1
    if _RENDERS[0] % PRUNE_EVERY == 0:
        prune_cache(croot)
    return target


# --------------------------------------------------------------------------- routes

def matches(method, parts):
    """GET /api/quizzes/<id>/slides[/…] et GET /api/courses/<slug>/slides[/…] (les autres méthodes retombent sur 404 / 405 du
    serveur)."""
    return method == "GET" and len(parts) >= 3 and parts[0] in ("quizzes", "courses") and parts[2] == SLIDES_DIR


def handle(h, method, parts):
    if method != "GET":
        return h.error(HTTPStatus.METHOD_NOT_ALLOWED, "method not supported")
    course = entry = None                             # un cours (/api/courses/<slug>/slides…) ou un quiz (/api/quizzes/<id>/slides…)
    if parts[0] == "courses":
        course = ql.find_course(h.root, parts[1])
        if course is None:
            return h.error(HTTPStatus.NOT_FOUND, "course not found")
    else:
        entry = ql.find_quiz(h.root, parts[1])
        if not entry or not isinstance(entry["quiz"], dict):
            return h.error(HTTPStatus.NOT_FOUND, "quiz not found")
    # URL canonique seulement : « / » final, « // », « %xx » ou zéros de tête (pages/003.png) désignaient le même fichier
    # (et, pour une page, la même entrée de cache) sous plusieurs adresses : 404. Aucun id de quiz, de cours ou de deck n'a
    # besoin d'un caractère codé, donc le chemin brut doit être exactement le chemin reconstitué.
    if urlsplit(h.path).path != "/api/" + "/".join(parts):
        return h.error(HTTPStatus.NOT_FOUND, "not found")
    rest = parts[3:]
    if not rest:
        if entry is None:
            return h.send(HTTPStatus.OK, course_slides_view(h.root, course))
        attempt = read_attempt(entry, h.query().get("attempt"))
        return h.send(HTTPStatus.OK, quiz_slides(h.root, entry, detail=attempt is not None,
                                                 parts=ql.attempt_parts(attempt) if attempt is not None else None))
    sdir = slides_dir_of_course(h.root, course) if entry is None else slides_dir_of(h.root, entry)   # sous la racine, liens suivis
    if len(rest) == 1 and rest[0].endswith(".pdf"):
        return serve_pdf(h, sdir, rest[0][:-4])
    if len(rest) == 3 and rest[1] == "pages" and re.fullmatch(r"[1-9][0-9]{0,4}\.png", rest[2]):
        return serve_page(h, sdir, rest[0], int(rest[2][:-4]))
    return h.error(HTTPStatus.NOT_FOUND, "not found")


def _find_deck(h, sdir, deck_id):
    """(deck, chemin du PDF) du manifest de la bibliothèque `sdir` (celle d'un quiz ou d'un cours), ou (None, None) après avoir
    répondu 404."""
    loaded, decks, sdir = library_at(sdir)
    deck = next((d for d in decks if d["id"] == deck_id), None) if loaded["ok"] and DECK_ID.fullmatch(deck_id) else None
    path = deck_file(sdir, deck) if deck else None
    if path is None:
        h.error(HTTPStatus.NOT_FOUND, "deck not found")
        return None, None
    return deck, path


class _FileBody:
    """Corps « paresseux » pour h.send_ranged (qui n'utilise que len(), le découpage et bytes()) : une requête Range ne lit
    que sa plage au lieu de tout le PDF (36 Mo pour une ML : le navigateur en fait une par morceau). Les erreurs de lecture
    deviennent une OSError SANS chemin : le message part au client."""

    def __init__(self, path, size):
        self.path, self.size = path, size

    def __len__(self):
        return self.size

    def __getitem__(self, key):
        if not isinstance(key, slice) or key.step not in (None, 1):
            raise TypeError("only contiguous slices are supported")
        start, stop, _ = key.indices(self.size)
        try:
            with open(self.path, "rb") as f:
                f.seek(start)
                return f.read(max(0, stop - start))
        except OSError:
            raise OSError("could not read the PDF") from None

    def __bytes__(self):
        return self[:]


def deck_rev(path):
    """Révision d'un PDF (12 hexa de (mtime, taille)) : clé d'URL des pages en PNG, pour qu'un deck remplacé (`slides add
    --force`) ne serve pas les pages que le navigateur garde pendant une heure. Sans disque : None."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return hashlib.sha256(f"{st.st_mtime_ns}:{st.st_size}".encode()).hexdigest()[:12]


def cross_site(h):
    """Vrai (après avoir répondu 403) si la requête GET vient d'une autre origine que l'appli. Réservé au RENDU des pages en PNG
    (pdftoppm + cache disque) : un <img src> d'une page quelconque peut demander ces URL : sans Origin (un GET d'image n'en envoie pas) mais avec Sec-Fetch-Site: cross-site, que
    seul le navigateur écrit. Autorisés : same-origin (l'appli), none (barre d'adresse, favori), un client sans cet en-tête ;
    refusés : tout autre Sec-Fetch-Site (cross-site, same-site, vide) et un Origin que serve.origin_ok() refuse."""
    site = h.headers.get("Sec-Fetch-Site")
    if (site is not None and site.strip() not in ("same-origin", "none")) or not h.origin_ok():
        h.error(HTTPStatus.FORBIDDEN, "cross-site requests are not allowed here")
        return True
    return False


def serve_pdf(h, sdir, deck_id):
    # Pas de cross_site() ici : servir un fichier ne coûte presque rien (contrairement au rendu PNG) et le lecteur PDF intégré du
    # navigateur recharge le document par ses propres requêtes (Range) dont l'en-tête Sec-Fetch-Site n'est pas garanti.
    deck, path = _find_deck(h, sdir, deck_id)
    if deck is None:
        return None
    try:
        size = path.stat().st_size
        if size > MAX_PDF_BYTES:
            return h.error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "PDF too large to serve")
        with open(path, "rb"):                        # illisible (droits, fichier parti) : 500 ici, pas au milieu de la réponse
            pass
    except OSError:                                   # le message d'une OSError contient le chemin absolu : jamais renvoyé
        return h.error(HTTPStatus.INTERNAL_SERVER_ERROR, "could not read the PDF")
    return h.send_ranged(_FileBody(path, size), "application/pdf", {"Cache-Control": "private, max-age=300",
                                                                     "Content-Disposition": f'inline; filename="{deck["file"]}"'})


def serve_page(h, sdir, deck_id, page):
    if cross_site(h):                                 # avant tout : ni lecture du manifest, ni pdftoppm, ni cache
        return None
    deck, path = _find_deck(h, sdir, deck_id)
    if deck is None:
        return None
    if not 1 <= page <= deck["pages"]:
        return h.error(HTTPStatus.NOT_FOUND, "page not found")
    try:
        dpi = clamp_dpi(h.query().get("dpi"))
    except ValueError as exc:
        return h.error(HTTPStatus.BAD_REQUEST, str(exc))
    try:
        png = render_page(path, page, dpi, cache_root(h.root))
        body = png.read_bytes()
    except RenderError as exc:
        return h.error(exc.status, exc.message)
    except OSError:                                   # idem : pas de chemin dans la réponse
        return h.error(HTTPStatus.INTERNAL_SERVER_ERROR, "could not read the slide page")
    return h.send_bytes(HTTPStatus.OK, body, "image/png", {"Cache-Control": "private, max-age=3600"})


# =========================================================================== bibliothèque d'un cours (CLI : quiz.py slides …)

def library_dir(course_dir):
    """<cours>/quizzes/slides."""
    return Path(course_dir) / "quizzes" / SLIDES_DIR


def pdf_info(path):
    """{pages, title} d'un PDF par `pdfinfo` (liste d'arguments, jamais de shell). ValueError (en français) si pdfinfo
    est absent ou refuse le fichier : on n'enregistre jamais un deck dont le nombre de pages n'est pas vérifié."""
    try:
        proc = subprocess.run(["pdfinfo", str(path)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=30, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"})
    except FileNotFoundError:
        raise ValueError("pdfinfo introuvable (installer poppler-utils) : impossible de vérifier le PDF") from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"pdfinfo : délai dépassé sur {path}") from None
    if proc.returncode != 0:
        raise ValueError(f"pdfinfo refuse {path} : {(proc.stderr or '').strip()[:200] or 'PDF illisible'}")
    pages = re.search(r"^Pages:\s+(\d+)", proc.stdout, re.MULTILINE)
    if not pages or int(pages.group(1)) < 1:
        raise ValueError(f"pdfinfo : nombre de pages introuvable pour {path}")
    title = re.search(r"^Title:\s+(.+)$", proc.stdout, re.MULTILINE)
    return {"pages": int(pages.group(1)), "title": title.group(1).strip() if title else None}


def load_library(course_dir):
    """Manifest du cours tel que le lit le serveur : (résultat de load_manifest, decks dont le PDF existe)."""
    sdir = library_dir(course_dir)
    loaded = load_manifest(sdir)
    if not loaded["ok"]:
        return loaded, []
    decks, missing = usable_decks(sdir, loaded["manifest"])
    return {**loaded, "problems": loaded["problems"] + missing}, decks


def library_state(course_dir, note_weeks=None):
    """État de la bibliothèque d'un cours (pour `locate` et `slides list`) :
    {manifest, decks, weeks, missing_weeks, problems}. `note_weeks` = semaines de la note : celles sans deck sont listées."""
    loaded, decks = load_library(course_dir)
    covered = sorted({w for d in decks for w in d["weeks"]})
    state = {"manifest": loaded["ok"], "decks": len(decks), "weeks": covered, "problems": loaded["problems"],
             "missing_weeks": sorted(set(note_weeks or []) - set(covered)) if loaded["ok"] else sorted(set(note_weeks or []))}
    if not loaded["ok"] and loaded["code"] == "invalid_manifest":
        state["invalid"] = True
    return state


def deck_ids_for_weeks(course_dir, weeks):
    """Ids des decks du manifest qui servent ces semaines, dans l'ordre du manifest ([] sans manifest) : `source.slides`."""
    _, decks = load_library(course_dir)
    wanted = {w for w in weeks or [] if _int(w)}
    return [d["id"] for d in decks if set(d["weeks"]) & wanted]


_WEEK_KEYWORD = r"(?:^|[/_ -])(?:ch|w|week|lecture|lec|chapter|semaine)[-_ ]?0*(\d{1,2})(?:\D|$)"
_WEEK_FOLDER_PATTERNS = (_WEEK_KEYWORD, r"(?:^|/)lectures?/0*(\d{1,2})(?:\D|/|$)", r"(?:^|/)0*(\d{1,2})\s*[-_. ]")
_NAME_SEPARATORS = re.compile(r"[\s_.-]+")


def _week_in(text, patterns):
    """Premier motif de `patterns` qui trouve, dans `text`, un numéro de semaine plausible (1 à 52), sinon None."""
    for rx in patterns:
        m = re.search(rx, text, re.IGNORECASE)
        if m and 1 <= int(m.group(1)) <= 52:
            return int(m.group(1))
    return None


def week_guess(relative):
    """Numéro de semaine probable d'après le chemin d'un PDF. Le NOM DU FICHIER d'abord : mot-clé suivi d'un nombre (`Week 7`,
    `Lecture 02`, `Micro_Ch3_…`, `lecture03a`), à défaut le dernier nombre isolé de 1 à 2 chiffres entre séparateurs (espace, `_`,
    `-`, `.` : `MGT581_Fall2026_02_OLS.pdf` → 2 ; `Fall2026`, `2026`, `v3` et le `27` de `2026-27` ne comptent pas). Les dossiers parents seulement
    ensuite (`Week 7/`, `lectures/03/`, `02 - Industry/`) : un préfixe de dossier comme `01_Lecture_Slides/` est le même pour tout
    le cours et ne dit rien de la semaine d'un fichier qui porte la sienne."""
    name = re.sub(r"\.pdf$", "", str(relative).rpartition("/")[2], flags=re.IGNORECASE)
    week = _week_in(name, (_WEEK_KEYWORD,))
    if week is None:
        tokens = _NAME_SEPARATORS.split(name)
        for i in range(len(tokens) - 1, -1, -1):
            # « 2026-27 » est une année scolaire, pas la semaine 27
            if re.fullmatch(r"\d{1,2}", tokens[i]) and 1 <= int(tokens[i]) <= 52 and not (i and re.fullmatch(r"\d{4}", tokens[i - 1])):
                week = int(tokens[i])
                break
    return week if week is not None else _week_in(str(relative), _WEEK_FOLDER_PATTERNS)


def scan_candidates(course_dir, limit=500):
    """PDF du dossier du cours (hors quizzes/ et dossiers cachés) : [{path, relative, bytes, pages, week_guess,
    annotated, in_library}] triés par chemin. `pages` : pdfinfo (None s'il échoue) ; `in_library` : id du deck dont le
    sha256 est identique. `truncated` n'est pas signalé ici : `limit` borne seulement le travail."""
    course_dir = Path(course_dir)
    known = {}
    _, decks = load_library(course_dir)
    for d in decks:
        path = deck_file(library_dir(course_dir), d)
        if path:
            known[path.stat().st_size] = known.get(path.stat().st_size, []) + [(d["id"], path)]
    out = []
    for p in sorted(course_dir.rglob("*.pdf")):
        rel = p.relative_to(course_dir)
        if "quizzes" in rel.parts or any(part.startswith(".") for part in rel.parts) or not p.is_file() or p.is_symlink():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        match = None
        for deck_id, copy in known.get(size, []):
            if pdf_sha256(p) == pdf_sha256(copy):
                match = deck_id
        try:
            pages = pdf_info(p)["pages"]
        except ValueError:
            pages = None
        out.append({"path": str(p), "relative": str(rel), "bytes": size, "pages": pages, "week_guess": week_guess(str(rel)),
                    "annotated": bool(re.search(r"annot", p.name, re.IGNORECASE)), "in_library": match})
        if len(out) >= limit:
            break
    return out


def _slug(text):
    return ql.slugify(re.sub(r"\.pdf$", "", str(text), flags=re.IGNORECASE)) or "deck"


def deck_name(weeks, slug, existing_decks):
    """Nom uniforme du PDF et id du deck : `W<NN>-<slug>.pdf` pour le premier deck de la semaine (on ne renomme jamais un
    deck existant : son id est cité par les quiz), puis `W<NN>b-…`, `c`… quand la semaine en a déjà (`--name W03a-…` pour
    imposer un autre nom). → (file, id)."""
    first = min(weeks)
    siblings = [d for d in existing_decks if min(d["weeks"]) == first]
    letter = "" if not siblings else "abcdefghijklmnopqrstuvwxyz"[min(len(siblings), 25)]
    stem = f"W{first:02d}{letter}-{slug}"[:60].rstrip("-")
    return f"{stem}.pdf", stem.lower()


def add_deck(course_dir, pdf, weeks, kind="slides", title=None, headings=None, offset=0, prefix=None, name=None,
             source=None, root=None, force=False):
    """Copie `pdf` dans <cours>/quizzes/slides/ sous un nom uniforme et l'enregistre dans manifest.json (écriture atomique).

    Vérifie le PDF (pdfinfo : nombre de pages), calcule son sha256 et vérifie la copie. Refuse (ValueError) : PDF absent
    ou illisible, semaines vides, sha256 déjà présent dans le manifest (deck en double), nom ou id déjà pris sans
    `force`. Le manifest existant est conservé tel quel (champs inconnus des decks compris) ; les entrées `missing`
    dont la semaine est désormais couverte sont retirées. → le deck ajouté (dict du manifest)."""
    course_dir, pdf = Path(course_dir), Path(pdf)
    if not pdf.is_file():
        raise ValueError(f"PDF introuvable : {pdf}")
    weeks = sorted({int(w) for w in weeks or []})
    if not weeks or any(w < 1 for w in weeks):
        raise ValueError("au moins une semaine (--week N) est obligatoire")
    if kind not in KINDS:
        raise ValueError(f"--kind doit valoir {', '.join(KINDS)}")
    if prefix is not None and not PREFIX_RE.fullmatch(prefix):
        raise ValueError(f"--prefix invalide (attendu {PREFIX_RE.pattern})")
    if not _int(offset) or abs(offset) > MAX_OFFSET:
        raise ValueError("--offset doit être un entier")
    info = pdf_info(pdf)
    sha = pdf_sha256(pdf)
    sdir = library_dir(course_dir)
    mpath = sdir / MANIFEST
    if mpath.exists():
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"manifest existant illisible ({exc}) : le corriger avant d'ajouter un deck") from None
        if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION or not isinstance(data.get("decks"), list):
            raise ValueError("manifest existant invalide (version 1 et liste decks attendues) : le corriger avant d'ajouter un deck")
    else:
        data = {"version": MANIFEST_VERSION, "course": {"id": ql.slugify(course_dir.name), "dir": str(
            course_dir.relative_to(root) if root and Path(course_dir).resolve().is_relative_to(Path(root).resolve()) else course_dir.name)},
                "decks": []}
    existing, _ = validate_manifest(data)
    existing_decks = existing["decks"] if existing else []
    for d in data["decks"]:
        if isinstance(d, dict) and d.get("sha256") == sha:
            raise ValueError(f"ce PDF est déjà dans la bibliothèque (deck {d.get('id')}, même sha256)")
    if name:
        file = name if name.endswith(".pdf") else f"{name}.pdf"
        deck_id = file[:-4].lower()
    else:
        file, deck_id = deck_name(weeks, _slug(title or pdf.stem), existing_decks)
    if not DECK_FILE.fullmatch(file) or file.startswith(".") or not DECK_ID.fullmatch(deck_id):
        raise ValueError(f"nom de fichier ou id invalide : {file} / {deck_id}")
    if not force and (any(d.get("id") == deck_id for d in data["decks"] if isinstance(d, dict)) or (sdir / file).exists()):
        raise ValueError(f"{file} ou le deck {deck_id} existe déjà (--force pour remplacer, ou --name autre-nom)")
    sdir.mkdir(parents=True, exist_ok=True)
    tmp = sdir / f".{file}.{os.getpid()}.tmp"
    try:
        shutil.copyfile(pdf, tmp)
        if pdf_sha256(tmp) != sha:
            raise ValueError("copie corrompue (sha256 différent) : rien n'a été écrit")
        os.replace(tmp, sdir / file)
    finally:
        tmp.unlink(missing_ok=True)
    if source is None:
        try:
            source = str(pdf.resolve().relative_to(Path(root).resolve())) if root else str(pdf.resolve())
        except ValueError:
            source = str(pdf.resolve())
    deck = {"id": deck_id, "file": file, "title": title or info["title"] or pdf.stem, "kind": kind, "weeks": weeks,
            "pages": info["pages"], "page_offset": offset}
    if headings:
        deck["headings"] = list(headings)
    if prefix:
        deck["page_prefix"] = prefix
    deck.update(source=source, sha256=sha)
    data["decks"] = [d for d in data["decks"] if not (isinstance(d, dict) and d.get("id") == deck_id)] + [deck]
    data["decks"].sort(key=lambda d: (min(d.get("weeks") or [99]) if isinstance(d, dict) and isinstance(d.get("weeks"), list) and d["weeks"] else 99,
                                      str(d.get("file")) if isinstance(d, dict) else ""))
    if isinstance(data.get("missing"), list):
        data["missing"] = [m for m in data["missing"] if not (isinstance(m, dict) and m.get("week") in weeks)]
    data["generated_at"] = ql.now_iso()
    ql.write_json_atomic(mpath, data)
    with _CACHE_GUARD:
        _MANIFESTS.pop(str(mpath), None)
    return deck


def resolve_quiz(quiz, course_dir, only=None):
    """Résout toutes les questions (ou `only` = [ids]) d'un quiz contre la bibliothèque de `course_dir`, comme le serveur.
    → {available, reason, rows: [{id, heading, pages, result}], problems}. Disque : manifest, note du vault."""
    loaded, decks = load_library(course_dir)
    if not loaded["ok"]:
        return {"available": False, "reason": loaded["code"], "rows": [], "problems": loaded["problems"]}
    lines = read_note_lines(quiz)
    headings = parse_note(lines) if lines else []
    qweeks = quiz_weeks(quiz, lines)
    rows = []
    for q in _list(quiz.get("questions")):
        if not isinstance(q, dict) or (only and q.get("id") not in only):
            continue
        ref = q.get("source_ref") if isinstance(q.get("source_ref"), dict) else {}
        rows.append({"id": q.get("id"), "heading": ql.ref_headings(ref), "pages": ref.get("pages"),
                     "result": resolve_question(ref, decks, headings, qweeks) if (ref.get("pages") or ref.get("heading")) else None})
    return {"available": True, "reason": None, "rows": rows, "problems": loaded["problems"], "note": bool(lines)}


def page_warnings(quiz, course_dir):
    """Avertissements de `validate` : pages citées au-delà du nombre de pages du deck résolu (jamais une erreur ; vide sans
    bibliothèque). Une plage tronquée par la fin du deck compte aussi."""
    resolved = resolve_quiz(quiz, course_dir)
    warnings = []
    if not resolved["available"]:
        return warnings
    _, decks = load_library(course_dir)
    by_id = {d["id"]: d for d in decks}
    for row in resolved["rows"]:
        res = row["result"]
        if not res:
            continue
        if row["pages"] and res["reason"] == "no_pages":
            warnings.append(f"{row['id']} : source_ref.pages « {' '.join(str(row['pages']).split())[:60]} » illisible (attendu « p10–13, p20 »)")
        for m in res.get("missing", []):
            warnings.append(f"{row['id']} : source_ref.pages « {m['label']} » cite un deck absent de la bibliothèque (préfixe « {m['prefix']} »)")
        for g in res["groups"]:
            deck = by_id.get(g["decks"][0])
            names = ", ".join(f"{i} ({by_id[i]['pages']} p.)" for i in g["decks"] if i in by_id)
            for label in g["dropped"]:
                warnings.append(f"{row['id']} : source_ref.pages « {label} » dépasse le deck {names}")
            for a, b in g["cited"]:
                if deck and a + deck["page_offset"] <= deck["pages"] < b + deck["page_offset"]:
                    warnings.append(f"{row['id']} : source_ref.pages « {fmt_pages([(a, b)])} » dépasse la fin du deck "
                                    f"{deck['id']} ({deck['pages']} p.)")
    return warnings
