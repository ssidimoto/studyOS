#!/usr/bin/env python3
"""Faux binaire `claude` pour les tests de claude_local : aucun appel à la vraie CLI.

Journalise chaque invocation (argv, cwd, env, stdin) dans $FAKE_CLAUDE_LOG (une ligne JSON par appel),
émet un flux `--output-format=stream-json` réaliste et écrit un transcript
$QUIZ_CLAUDE_PROJECTS/<cwd assaini>/<session>.jsonl comme Claude Code.

$FAKE_CLAUDE_MODE :
  ok           flux complet + result success (défaut)
  slow         un delta puis attente ($FAKE_CLAUDE_SLEEP, 30 s) : à tuer (stop / timeout) ;
               touche $FAKE_CLAUDE_MARK une fois le delta émis (synchronisation des tests)
  stubborn     comme slow, mais SIGTERM ignoré : seul SIGKILL en vient à bout (filet de sécurité d'atexit)
  fail         message sur stderr et code de sortie 1, sans result
  error_result result is_error / subtype error_during_execution
  no_result    des deltas, puis sortie 0 sans result
  max_turns    result subtype error_max_turns (clé "errors", pas de "result"), code de sortie 1

Appel de correction (autograde : --no-session-persistence présent) : flux stream-json de blocs texte
« @@@ <qid> / CRITERES: … / feedback / @@@ FIN <qid> », découpés en deltas qui coupent les lignes, puis un
`result`. Questions et critères lus dans le prompt (« ### <qid> — » puis « - <rid> (… pt) : »), premier critère
retenu. Le feedback contient du LaTeX (`\\frac`, `\\nabla`) : il doit arriver intact dans la tentative.
$FAKE_CLAUDE_GRADE :
  ok           tous les blocs dans l'ordre (défaut)
  reverse      blocs dans l'ordre inverse
  partial      dernier bloc omis au premier appel ; tous quand le prompt contient « Essai précédent incomplet »
  partial_always  dernier bloc toujours omis (→ échec, les autres restent notés)
  bad_crit     critère inconnu « zz » pour la première question au premier appel
  half         demi-points : le premier critère de chaque question à moitié (« r1=0.5 »), le deuxième plein
  garbage      du texte sans aucun bloc
  nodelta      aucun delta : tout le texte seulement dans `result`
  slow         premier bloc, touche $FAKE_CLAUDE_MARK, attend $FAKE_CLAUDE_SLEEP s (30), puis la suite
  paced        chaque bloc écrit lentement, $FAKE_CLAUDE_SLEEP s par bloc (démonstration de la page)
  (tout mode) $FAKE_CLAUDE_PACE=<s> : même allure lente que « paced », combinable avec « half » (correction en direct
               avec demi-points : la page remplace les cartes une à une)
  fail         message sur stderr et code de sortie 1
"""
import json
import os
import re
import signal
import sys
import time
from pathlib import Path

VERSION = "9.9.9-fake (Claude Code)"
TEXT = ("Bonne question. Regarde d'abord la définition, puis l'exemple des forces de Porter : "
        "l'idée clé est le pouvoir de négociation.")
CHUNKS = [TEXT[:20], TEXT[20:60], TEXT[60:]]
COST, DURATION, TURNS = 0.0123, 1234, 3


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def sanitize(cwd):
    """Même règle que chat_store._sanitize / la CLI : tout caractère non alphanumérique ASCII → "-"."""
    return "".join(c if c.isascii() and c.isalnum() else ("--" if ord(c) > 0xFFFF else "-") for c in str(cwd))


def opts(argv):
    out = {}
    for arg in argv:
        if arg.startswith("--") and "=" in arg:
            key, _, value = arg[2:].partition("=")
            out[key] = value
    return out


def transcript_file(session):
    projects = os.environ.get("QUIZ_CLAUDE_PROJECTS")
    if not projects or not session:
        return None
    folder = Path(projects) / sanitize(os.getcwd())
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{session}.jsonl"


def write_records(path, records):
    if path is None:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def log(argv, prompt):
    path = os.environ.get("FAKE_CLAUDE_LOG")
    if not path:
        return
    entry = {"argv": argv, "cwd": os.getcwd(), "stdin": prompt, "env": dict(os.environ), "pid": os.getpid()}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def assistant(session, model, mid, content):
    return {"type": "assistant", "session_id": session, "parent_tool_use_id": None,
            "message": {"id": mid, "type": "message", "role": "assistant", "model": model, "content": content}}


def delta(session, payload):
    return {"type": "stream_event", "session_id": session,
            "event": {"type": "content_block_delta", "index": 0, "delta": payload}}


GRADE_COST = 0.0456
FEEDBACK = (r"You have the right idea, but the link to the gradient is missing: "
            r"$\frac{\partial L}{\partial \theta} = \nabla_\theta L$ and $\beta \to \tau$." "\n"
            r'Reread "Loss functions" (p5).')


def prompt_questions(prompt):
    """[(qid, [rid…])] dans l'ordre du prompt."""
    out, cur = [], None
    lines = prompt.splitlines()
    if "## Questions à noter" in lines:                  # les titres de la note ne sont pas des questions
        lines = lines[lines.index("## Questions à noter"):]
    for line in lines:
        if line.startswith("## Consignes"):
            break
        if line.startswith("### "):
            qid = line[4:].split(" ", 1)[0]
            cur = (qid, [])
            out.append(cur)
        elif cur is not None and line.startswith("- ") and " pt) : " in line and "(" in line:
            cur[1].append(line[2:].split(" ", 1)[0])
    return out


def block(qid, rids, crit=None):
    crit = rids[:1] if crit is None else crit
    return f"@@@ {qid}\nCRITERES: {', '.join(crit) or 'aucun'}\n{qid}: {FEEDBACK}\n@@@ FIN {qid}\n"


def stream(text, pieces=3):
    """Deltas de taille irrégulière (coupent les lignes et les marqueurs)."""
    step = max(1, len(text) // pieces + 1)
    for i in range(0, len(text), step):
        emit(delta("", {"type": "text_delta", "text": text[i:i + step]}))


def grade(prompt):
    mode = os.environ.get("FAKE_CLAUDE_GRADE", "ok")
    retry = "Essai précédent incomplet" in prompt
    if mode == "fail":
        sys.stderr.write("Error: fake claude a échoué\n")
        return 1
    qs = prompt_questions(prompt)
    if mode == "reverse":
        qs = qs[::-1]
    if mode == "partial_always" or (mode == "partial" and not retry):
        qs = qs[:-1]
    def crit_of(i, rids):
        if mode == "bad_crit" and not retry and i == 0:
            return ["zz"]
        if mode == "half":
            return [f"{rids[0]}=0.5"] + rids[1:2] if rids else []
        return None

    blocks = [block(qid, rids, crit_of(i, rids)) for i, (qid, rids) in enumerate(qs)]
    text = "Désolé, je ne vois rien à corriger." if mode == "garbage" else "".join(blocks)
    emit({"type": "system", "subtype": "init", "session_id": "", "model": "sonnet", "tools": []})
    emit(delta("", {"type": "thinking_delta", "thinking": "je lis…"}))
    if mode == "slow":
        stream(blocks[0] if blocks else "")
        mark = os.environ.get("FAKE_CLAUDE_MARK")
        if mark:
            Path(mark).touch()
        time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "30")))
        for b in blocks[1:]:
            stream(b)
    elif mode == "paced" or (os.environ.get("FAKE_CLAUDE_PACE") and mode not in ("garbage", "nodelta")):
        pause = float(os.environ.get("FAKE_CLAUDE_PACE") or os.environ.get("FAKE_CLAUDE_SLEEP", "3"))
        time.sleep(pause / 2)
        for b in blocks:
            for i in range(0, len(b), 12):
                emit(delta("", {"type": "text_delta", "text": b[i:i + 12]}))
                time.sleep(pause * 12 / max(len(b), 1))
    elif mode != "nodelta":
        for b in ([text] if mode == "garbage" else blocks):
            stream(b)
    emit(assistant("", "sonnet", "msg_g", [{"type": "text", "text": text}]))
    emit({"type": "result", "subtype": "success", "is_error": False, "duration_ms": DURATION, "num_turns": 1,
          "session_id": "", "total_cost_usd": GRADE_COST, "result": text})
    return 0


# --------------------------------------------------------------------------- cheat sheet
# Appel de cheat sheet (cheatsheet.py : le prompt contient « <<<FEUILLE_ACTUELLE:<jeton> » et « <<<EXTRAIT:<jeton> »,
# --no-session-persistence présent aussi) : renvoie la feuille COMPLÈTE entre `<<<CHEATSHEET` et `CHEATSHEET>>>` puis
# `SECTION: <titre>`. L'extrait est condensé sur une ligne et ajouté en puce sous « ## <thématique de la question> »
# (« ## Notes » sinon), suivi de la balise de provenance du prompt ; une feuille qui contient déjà cette puce est rendue
# inchangée. Rien de ce que dit l'extrait n'est exécuté.
# $FAKE_CLAUDE_CHEAT :
#   ok           feuille mise à jour, comme ci-dessus (défaut)
#   lossy        feuille réduite à la seule nouvelle puce (perd tout l'existant : garde-fou → « ## Inbox »)
#   noheadings   feuille mise à jour comme « ok » mais sans aucun titre (lignes `#`) : les puces restent, la structure
#                disparaît (garde-fou des titres → « ## Inbox »)
#   ctrl         feuille mise à jour comme « ok » + une puce (une seule fois) qui contient une surrogate isolée, ESC, BEL et
#                U+202E, et une ligne SECTION qui en contient aussi (nettoyés : rien de tout cela ne doit arriver dans
#                cheatsheet.md ni dans l'état du job)
#   bloat        feuille mise à jour comme « ok », puis répétée 40 fois (aucune ligne perdue, mais une feuille démesurée :
#                garde-fou de croissance → « ## Inbox »)
#   stray        comme « ok », puis un `CHEATSHEET>>>` littéral de plus après la ligne SECTION (la feuille ne doit contenir ni lui
#                ni la ligne SECTION : le corps s'arrête à la PREMIÈRE fermeture)
#   twoopen      deux ouvertures `<<<CHEATSHEET` avant la fermeture : réponse ambiguë, refusée (rien n'est écrit)
#   nomarkers    texte libre sans marqueurs
#   empty        marqueurs avec une feuille vide
#   big          feuille de plus de 200 ko
#   fail         message sur stderr et code de sortie 1
#   slow         touche $FAKE_CLAUDE_MARK, attend $FAKE_CLAUDE_SLEEP s (30), puis répond comme « ok »

CHEAT_SHEET = re.compile(r"<<<FEUILLE_ACTUELLE:(\w+)\n(.*?)\nFEUILLE_ACTUELLE:\1>>>", re.S)
CHEAT_EXCERPT = re.compile(r"<<<EXTRAIT:(\w+)\n(.*?)\nEXTRAIT:\1>>>", re.S)
CHEAT_COST = 0.0789


def cheat_emit(obj):
    """emit() qui échappe une surrogate isolée en \\udXXX (comme JSON.stringify) au lieu de lever UnicodeEncodeError."""
    line = json.dumps(obj, ensure_ascii=False)
    try:
        line.encode("utf-8")
    except UnicodeEncodeError:
        line = json.dumps(obj)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def is_cheat_prompt(prompt):
    return "<<<FEUILLE_ACTUELLE:" in prompt and "<<<EXTRAIT:" in prompt


def cheat_update(sheet, excerpt, theme, tag):
    """(nouvelle feuille, titre de section) : puce ajoutée à la fin de « ## <theme> » (section créée au besoin)."""
    line = " ".join(excerpt.split())[:160]
    bullet = f"- {line}" + (f" {tag}" if tag else "")
    lines = sheet.rstrip("\n").split("\n") if sheet.strip() else []
    if any(" ".join(l.split()).startswith(f"- {line}") for l in lines):
        return sheet, theme
    start = next((i for i, l in enumerate(lines) if l.strip().casefold() == f"## {theme}".casefold()), None)
    if start is None:
        return "\n".join(lines + ([""] if lines else []) + [f"## {theme}", bullet]) + "\n", theme
    end = next((j for j in range(start + 1, len(lines)) if lines[j].startswith("#")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[:end] + [bullet] + lines[end:]) + "\n", theme


def cheat(prompt):
    mode = os.environ.get("FAKE_CLAUDE_CHEAT", "ok")
    if mode == "fail":
        sys.stderr.write("Error: fake claude a échoué\n")
        return 1
    sheet = CHEAT_SHEET.search(prompt).group(2)
    sheet = "" if sheet.strip() == "(feuille vide)" else sheet
    excerpt = CHEAT_EXCERPT.search(prompt).group(2)
    theme = (re.search(r"^  Thématique : (.+)$", prompt, re.M) or [None, "Notes"])[1].strip()
    tag = (re.search(r"^- Balise de provenance à utiliser : (.+)$", prompt, re.M) or [None, ""])[1].strip()
    cheat_emit({"type": "system", "subtype": "init", "session_id": "", "model": "sonnet", "tools": []})
    if mode == "slow":
        cheat_emit(delta("", {"type": "text_delta", "text": "<<<CHEAT"}))
        mark = os.environ.get("FAKE_CLAUDE_MARK")
        if mark:
            Path(mark).touch()
        time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "30")))
    new, section = cheat_update(sheet, excerpt, theme, tag)
    if mode == "lossy":
        new = f"## Notes\n- {' '.join(excerpt.split())[:160]}\n"
        section = "Notes"
    elif mode == "noheadings":
        new = "".join(f"{l}\n" for l in new.splitlines() if not l.lstrip().startswith("#"))
    elif mode == "ctrl":
        new = new if "- ctrl" in new else new + "- ctrl \ud800 \x1b[31m\x07 \u202e end\n"
        section = "Weird \ud800 \x1b[31m title"
    elif mode == "bloat":
        new = new * 40
    elif mode == "empty":
        new = ""
    elif mode == "big":
        new = new + "- " + "x" * 210_000 + "\n"
    text = (f"<<<CHEATSHEET\n{new}CHEATSHEET>>>\nSECTION: {section}\n" if mode != "nomarkers"
            else "Voici la feuille mise à jour : j'ai ajouté ta notion, bonne révision !")
    if mode == "stray":
        text += "CHEATSHEET>>>\n"
    elif mode == "twoopen":
        text = f"<<<CHEATSHEET\n{sheet}<<<CHEATSHEET\n{new}CHEATSHEET>>>\nSECTION: {section}\n"
    for i in range(0, len(text), 400):
        cheat_emit(delta("", {"type": "text_delta", "text": text[i:i + 400]}))
    cheat_emit(assistant("", "sonnet", "msg_c", [{"type": "text", "text": text}]))
    cheat_emit({"type": "result", "subtype": "success", "is_error": False, "duration_ms": DURATION, "num_turns": 1,
          "session_id": "", "total_cost_usd": CHEAT_COST, "result": text})
    return 0


def main():
    argv = sys.argv[1:]
    if "--version" in argv:
        print(VERSION)
        return 0
    prompt = sys.stdin.read() if not sys.stdin.isatty() else ""
    log(argv, prompt)
    o = opts(argv)
    if is_cheat_prompt(prompt):               # cheat sheet (cheatsheet.py) : section distincte de la correction
        return cheat(prompt)
    if "--no-session-persistence" in argv:
        return grade(prompt)
    mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
    model = o.get("model", "sonnet")
    session = o.get("session-id") or o.get("resume") or ""
    path = transcript_file(session)

    if o.get("resume") and (path is None or not path.is_file()):
        sys.stderr.write(f"No conversation found with session ID: {o.get('resume')}\n")
        return 1
    if mode == "fail":
        sys.stderr.write("Error: fake claude a échoué\n")
        return 1

    records = []
    if o.get("session-id"):
        records.append({"type": "custom-title", "sessionId": session, "customTitle": o.get("name", "")})
    records.append({"type": "user", "uuid": f"u-{os.getpid()}", "timestamp": now(), "isSidechain": False,
                    "sessionId": session, "message": {"role": "user", "content": prompt}})

    emit({"type": "system", "subtype": "init", "session_id": session, "model": model, "cwd": os.getcwd(),
          "tools": ["Read", "Glob", "Grep"], "permissionMode": "dontAsk"})
    emit({"type": "system", "subtype": "status", "session_id": session, "status": "thinking"})
    emit(delta(session, {"type": "thinking_delta", "thinking": "hmm…"}))
    emit(delta(session, {"type": "signature_delta", "signature": "abc"}))
    emit(delta(session, {"type": "text_delta", "text": CHUNKS[0]}))

    if mode in ("slow", "stubborn"):
        if mode == "stubborn":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        write_records(path, records)
        mark = os.environ.get("FAKE_CLAUDE_MARK")    # signale aux tests que le 1er delta est parti
        if mark:
            Path(mark).touch()
        time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "30")))
        return 0

    for chunk in CHUNKS[1:]:
        emit(delta(session, {"type": "text_delta", "text": chunk}))
    emit(assistant(session, model, "msg_1", [{"type": "text", "text": TEXT}]))  # déjà reçu en deltas
    tool = {"type": "tool_use", "id": "tu_1", "name": "Read",
            "input": {"file_path": os.path.join(os.getcwd(), "CLAUDE.md"), "limit": 50}}
    emit(assistant(session, model, "msg_2", [tool]))
    emit(assistant(session, model, "msg_2", [tool]))  # même bloc : dédupliqué par id
    emit({"type": "user", "session_id": session,
          "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "…"}]}})
    emit(delta(session, {"type": "input_json_delta", "partial_json": "{\"pat"}))
    emit(assistant(session, model, "msg_3", [{"type": "tool_use", "id": "tu_2", "name": "Grep",
                                              "input": {"pattern": "forces de Porter", "path": os.getcwd()}}]))
    emit({"type": "rate_limit_event", "session_id": session, "status": "ok"})
    records.append({"type": "assistant", "uuid": f"a-{os.getpid()}", "timestamp": now(), "isSidechain": False,
                    "sessionId": session,
                    "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": model,
                                "content": [{"type": "text", "text": TEXT}]}})
    write_records(path, records)

    if mode == "no_result":
        return 0
    if mode == "max_turns":
        emit({"type": "result", "subtype": "error_max_turns", "is_error": True, "session_id": session,
              "errors": ["Reached max turns (12)"], "total_cost_usd": COST, "duration_ms": DURATION, "num_turns": 12})
        return 1
    if mode == "error_result":
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": session,
              "result": "API Error: 500 overloaded_error", "total_cost_usd": COST, "duration_ms": DURATION,
              "num_turns": 1})
        return 1
    emit({"type": "result", "subtype": "success", "is_error": False, "session_id": session, "result": TEXT,
          "total_cost_usd": COST, "duration_ms": DURATION, "num_turns": TURNS, "permission_denials": [],
          "usage": {"input_tokens": 1200, "output_tokens": 200}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
