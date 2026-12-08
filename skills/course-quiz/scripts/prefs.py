"""Préférences de l'interface du skill course-quiz, côté serveur (GET / PUT /api/prefs).

Python standard uniquement. Fichier : <root>/.course-quiz/prefs.json (dossier créé au besoin, écriture atomique).
Côté serveur plutôt que localStorage : 127.0.0.1:<port> et localhost:<port> sont deux origines distinctes pour le
navigateur, mais la même instance du skill.

Forme du fichier : {"archived": [slug, …], …} ; les champs inconnus sont conservés à la réécriture.

- `load(root)` → {"archived": [...]} ; fichier absent, illisible ou malformé → {"archived": []} (ne lève jamais).
- `parse_archived(value)` → liste validée (chaînes conformes à SEGMENT, ≤ MAX_ARCHIVED, dédoublonnées dans
  l'ordre) ; ValueError sinon.
- `save_archived(root, archived)` → écrit (l'appelant tient le verrou d'écriture) et renvoie la liste écrite.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402

SEGMENT = re.compile(r"[A-Za-z0-9_.:-]{1,120}")
MAX_ARCHIVED = 500
DIRNAME, FILENAME = ".course-quiz", "prefs.json"


def path_for(root) -> Path:
    return Path(root) / DIRNAME / FILENAME


def _read(root) -> dict:
    """Contenu brut du fichier (dict) ; {} s'il est absent, illisible ou n'est pas un objet JSON."""
    try:
        data = json.loads(path_for(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clean(values) -> list:
    """Slugs valides d'une liste quelconque (lecture tolérante du fichier)."""
    out = []
    for v in values if isinstance(values, list) else []:
        if isinstance(v, str) and SEGMENT.fullmatch(v) and v not in out:
            out.append(v)
    return out[:MAX_ARCHIVED]


def load(root) -> dict:
    return {"archived": _clean(_read(root).get("archived"))}


def parse_archived(value) -> list:
    if not isinstance(value, list):
        raise ValueError("archived doit être une liste de slugs de cours")
    if len(value) > MAX_ARCHIVED:
        raise ValueError(f"archived : au plus {MAX_ARCHIVED} cours")
    out = []
    for v in value:
        if not isinstance(v, str) or not SEGMENT.fullmatch(v):
            raise ValueError(f"slug de cours invalide : {v!r}")
        if v not in out:
            out.append(v)
    return out


def save_archived(root, archived) -> list:
    archived = parse_archived(archived)
    data = _read(root)
    data["archived"] = archived
    target = path_for(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    ql.write_json_atomic(target, data)
    return archived
