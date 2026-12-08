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

Appel de correction (autograde : --json-schema présent, --output-format=json) : un seul objet `result` sur
stdout, comme la CLI 2.1.x — sortie structurée dans `structured_output`, et la même en texte dans `result`.
Réponse construite depuis le schéma reçu : premier critère de l'enum de chaque question, premier concept.
$FAKE_CLAUDE_GRADE :
  ok           sortie valide (défaut)
  text         pas de structured_output : l'objet JSON est noyé dans le texte de `result` (repli du parseur)
  invalid      summary « » : valide pour le schéma, refusé par apply_review (→ second essai, puis échec)
  invalid_once invalid au premier appel, ok quand le prompt contient « Essai précédent refusé »
  garbage      `result` sans aucun JSON
  slow         attend $FAKE_CLAUDE_SLEEP s (touche $FAKE_CLAUDE_MARK d'abord), puis ok
  fail         message sur stderr et code de sortie 1
"""
import json
import os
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
FEEDBACK = "Tu cites la bonne idée, mais il manque le lien avec le gradient : relis « Loss functions » (p5)."


def grading_output(schema, mode):
    """Sortie structurée plausible, déduite du schéma passé par --json-schema."""
    props = schema["properties"]
    questions = {}
    for qid, spec in props["questions"]["properties"].items():
        enum = spec["properties"]["criteria"]["items"]["enum"]
        questions[qid] = {"criteria": enum[:1], "feedback": f"{qid} : {FEEDBACK}"}
    out = {"questions": questions, "summary": "Bonne base sur les définitions ; les justifications restent trop courtes.",
           "strengths": ["Verdicts justes"], "next_steps": ["Refaire B3 sans regarder la correction"]}
    if "weak_concepts" in props:
        concept = props["weak_concepts"]["items"]["properties"]["concept"]["enum"][0]
        out["weak_concepts"] = [{"concept": concept, "why": "Lien perte → gradient absent.",
                                 "reread": {"heading": "Loss functions", "pages": "p5"}}]
    if mode == "invalid":
        out["summary"] = " "
    return out


def grade(o, prompt):
    """Appel de correction : un objet result unique (--output-format=json)."""
    mode = os.environ.get("FAKE_CLAUDE_GRADE", "ok")
    if mode == "invalid_once":
        mode = "ok" if "Essai précédent refusé" in prompt else "invalid"
    if mode == "fail":
        sys.stderr.write("Error: fake claude a échoué\n")
        return 1
    if mode == "slow":
        mark = os.environ.get("FAKE_CLAUDE_MARK")
        if mark:
            Path(mark).touch()
        time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "30")))
        mode = "ok"
    data = grading_output(json.loads(o["json-schema"]), mode)
    res = {"type": "result", "subtype": "success", "is_error": False, "duration_ms": DURATION, "num_turns": 2,
           "session_id": "00000000-0000-0000-0000-000000000000", "total_cost_usd": GRADE_COST,
           "stop_reason": "tool_use", "permission_denials": [], "terminal_reason": "completed",
           "result": json.dumps(data, ensure_ascii=False), "structured_output": data}
    if mode == "text":
        res.pop("structured_output")
        res["result"] = "Voici la correction :\n" + json.dumps(data, ensure_ascii=False) + "\nBon courage !"
    elif mode == "garbage":
        res.pop("structured_output")
        res["result"] = "Désolé, je ne peux pas {répondre} à ça."
    emit(res)
    return 0


def main():
    argv = sys.argv[1:]
    if "--version" in argv:
        print(VERSION)
        return 0
    prompt = sys.stdin.read() if not sys.stdin.isatty() else ""
    log(argv, prompt)
    o = opts(argv)
    if "json-schema" in o:
        return grade(o, prompt)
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
