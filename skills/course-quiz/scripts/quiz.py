#!/usr/bin/env python3
"""CLI du skill course-quiz.

Commandes :
  locate <cours>                         dossier EPFL, MOC et notes d'un cours
  extract <note> --week N | --lines a-b  plan de la section, hash, nombre de questions suggéré
  slot <course_dir> --week N             dossier/id du prochain quiz (W01, W01-v2…)
  skeleton ...                           écrit un quiz.json pré-rempli (métadonnées, source, hash)
  concepts <course_dir>                  ids de concepts déjà utilisés dans le cours
  themes <course_dir>                    ids de thématiques déjà utilisés dans le cours (à réutiliser)
  validate <quiz.json> [--no-lint]       schéma, LaTeX, couverture, biais, lint content_style 2 (code 1 si erreur)
  render <quiz.json>                     valide puis écrit quiz.md et correction.md
  grade <quiz.json> <answers.json>       compare des réponses à la clé (test à l'aveugle)
  review-apply <attempt.json> <review>   applique la correction de Claude à une tentative
  regrade <quiz.json>                    recalcule toutes les tentatives après correction de la clé
  ls                                     liste quiz et tentatives (avec les parties passées)

Sortie : ERREUR / ATTENTION ; code 1 s'il reste une erreur.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quizlib as ql  # noqa: E402
import render as rd  # noqa: E402


def parse_lines(values):
    out = []
    for v in values or []:
        m = re.fullmatch(r"(\d+)\s*[-–:]\s*(\d+)", v)
        if not m:
            sys.exit(f"--lines attend a-b, reçu {v!r}")
        out.append((int(m.group(1)), int(m.group(2))))
    return out


def report(errors, warnings):
    for e in errors:
        print(f"ERREUR: {e}")
    for w in warnings:
        print(f"ATTENTION: {w}")


def dump(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


# --------------------------------------------------------------------------- commandes

def cmd_locate(args):
    res = ql.locate(args.query, Path(args.root), Path(args.vault))
    if args.json:
        return dump(res)
    if not res:
        print(f"Aucun cours ne correspond à « {args.query} » sous {args.root}.")
        return 1
    for r in res:
        print(f"[{r['score']:.2f}] {r['course_dir']}  (semestre {r['semester'] or '—'}, id {r['quiz_id_prefix']}, MOC {r['moc'] or '—'})")
        for n in r["notes"]:
            weeks = ", ".join(map(str, n["weeks"])) or "aucun titre # Week"
            print(f"         note : {n['path']}  ({n['lines']} l. ; semaines : {weeks})")
        if not r["notes"]:
            print("         aucune note trouvée via la MOC")
    if len(res) > 1 and res[0]["score"] - res[1]["score"] < 0.15:
        print("\nATTENTION: plusieurs cours plausibles — demander lequel.")
    return 0


def cmd_extract(args):
    note = Path(args.note)
    if not note.is_file():
        sys.exit(f"Note introuvable : {note}")
    lines = note.read_text(encoding="utf-8").splitlines()
    try:
        info = ql.extract(note, args.week, parse_lines(args.lines))
    except ValueError as exc:
        print(f"ERREUR: {exc}")
        weeks = ql.week_ranges(lines)
        print("Semaines trouvées : " + (", ".join(f"Week {n} (l.{a}–{b})" for n, (a, b) in sorted(weeks.items())) or "aucune"))
        print("Titres # / ## de la note (pour choisir --lines a-b) :")
        for i, h in ql.list_headings(lines, 2):
            print(f"  l.{i:>4}  {h}")
        return 1
    if args.json:
        for s in info["sections"]:
            s.pop("body", None)
        return dump(info)
    rng = ", ".join(f"{a}–{b}" for a, b in info["ranges"])
    print(f"Note     : {note}")
    print(f"Lignes   : {rng}   ({info['words']} mots)")
    print(f"sha256   : {info['sha256']}")
    print("\n  ligne  niv  pages        mots surl math tab fig  statut      Q1  titre")
    for s in info["sections"]:
        st = "À COUVRIR" if s["must_cover"] else "hors-exam" if s["not_exam"] else "mince" if s["thin"] else "parent"
        o = s["own"]
        indent = "  " * (s["level"] - 1)
        print(f"  {s['line']:>5}  {'#' * s['level']:<3}  {s['pages'][:11]:<11} {o['words']:>5} {o['highlights']:>4} {o['math']:>4} {o['tables']:>3} {o['figures']:>3}  {st:<10} {s['suggest_core'] or '':>3}  {indent}{s['title']}")
    sg = info["suggest"]
    print(f"\nFeuilles à couvrir : {sg['leaves']}   ## substantiels : {sg['substantive_h2']}")
    print(f"Suggestion : {ql.PART_LABELS['core']} ≈ {sg['core']} questions, {ql.PART_LABELS['deep']} ≈ {sg['deep']} questions (à ajuster, cf. question-design.md §6)")
    requested = set(args.week or [])
    for s in info["sections"]:
        m = re.search(r"\b(?:Week|Semaine)\s+(\d+)", s["title"], re.IGNORECASE)
        if s["level"] > 1 and m and requested and int(m.group(1)) not in requested:
            print(f"ATTENTION: l.{s['line']} « {s['title']} » mentionne la semaine {m.group(1)} dans la section demandée — "
                  "la note n'a peut-être pas de titre # Week pour cette semaine : vérifier et utiliser --lines.")
    return 0


def cmd_slot(args):
    try:
        res = ql.slot(args.course_dir, args.week, args.label, Path(args.root))
    except ValueError as exc:
        sys.exit(f"ERREUR: {exc}")
    dump(res)
    if res["has_quiz"]:
        print(f"ATTENTION: {res['dir']} contient déjà un quiz sans tentative — demander : remplacer, ou créer une nouvelle version (--label {res['label']}-v2).")
    return 0


def cmd_skeleton(args):
    try:
        quiz, s = ql.skeleton(args.course_dir, args.note, args.week, parse_lines(args.lines), args.lang,
                              args.course_name, args.title, args.label, args.as_week, Path(args.root), Path(args.vault))
    except ValueError as exc:
        sys.exit(f"ERREUR: {exc}")
    out = Path(args.out) if args.out else Path(s["dir"]) / "quiz.json"
    if out.exists() and not args.force:
        sys.exit(f"ERREUR: {out} existe déjà (--force pour remplacer, ou choisir une autre version).")
    ql.write_json_atomic(out, quiz)
    print(f"Squelette écrit : {out}")
    print(f"id = {quiz['id']}   ranges = {quiz['source']['ranges']}   sha256 = {quiz['source']['sha256'][:12]}…")
    return 0


def cmd_concepts(args):
    course = Path(args.course_dir)
    seen = {}
    for p in ql.quiz_json_paths(course):
        try:
            quiz = ql.load_json(p)
        except ValueError as exc:
            print(f"ATTENTION: {exc}")
            continue
        for c in quiz.get("concepts") or []:
            e = seen.setdefault(c.get("id"), {"id": c.get("id"), "label": c.get("label"), "quizzes": []})
            e["quizzes"].append(quiz.get("id"))
    if args.json:
        return dump(list(seen.values()))
    if not seen:
        print("Aucun concept existant dans ce cours.")
    for c in seen.values():
        print(f"  {c['id']:<40} {c['label']}   [{', '.join(c['quizzes'])}]")
    return 0


def cmd_themes(args):
    course = Path(args.course_dir)
    seen = {}
    for p in ql.quiz_json_paths(course):
        try:
            quiz = ql.load_json(p)
        except ValueError as exc:
            print(f"ATTENTION: {exc}")
            continue
        themes = quiz.get("themes") if isinstance(quiz.get("themes"), list) else []
        for t in themes:
            if not isinstance(t, dict) or not isinstance(t.get("id"), str):
                continue
            e = seen.setdefault(t["id"], {"id": t["id"], "label": t.get("label"), "concepts": [], "quizzes": []})
            e["concepts"] += [c for c in t.get("concepts") or [] if isinstance(c, str) and c not in e["concepts"]]
            if quiz.get("id") not in e["quizzes"]:
                e["quizzes"].append(quiz.get("id"))
            if t.get("label") and e["label"] and t["label"] != e["label"]:
                print(f"ATTENTION: thème {t['id']} : libellé « {t['label']} » dans {quiz.get('id')} ≠ « {e['label']} »")
            e["label"] = e["label"] or t.get("label")
    if args.json:
        return dump(list(seen.values()))
    if not seen:
        print("Aucune thématique existante dans ce cours.")
    for t in seen.values():
        print(f"  {t['id']:<40} {t['label']}   [{', '.join(map(str, t['quizzes']))}]")
        print(f"  {'':<40} concepts : {', '.join(t['concepts']) or '—'}")
    return 0


def cmd_validate(args):
    path = Path(args.quiz)
    try:
        quiz = ql.load_json(path)
    except ValueError as exc:
        print(f"ERREUR: {exc}")
        return 1
    # lint=True : pour un quiz content_style 2, les règles « slides » et « explication » deviennent des erreurs (porte de la
    # génération). --no-lint les laisse en avertissements (faux positif vérifié à la main). Seule cette commande lint.
    errors, warnings, info = ql.validate(quiz, path, check_note=not args.no_note, lint=not args.no_lint)
    report(errors, warnings)
    c, p = info.get("counts", {}), info.get("points", {})
    tot = sum(p.values()) or 1
    print(f"\n{path} : {ql.PART_LABELS['core']} = {c.get('core', 0)} q / {p.get('core', 0):g} pt, "
          f"{ql.PART_LABELS['deep']} = {c.get('deep', 0)} q / {p.get('deep', 0):g} pt ({100 * p.get('deep', 0) / tot:.0f} %), "
          f"≈ {info.get('minutes', 0)} min")
    if "themes" in info:
        print(f"Thématiques : {info['themes']} ; mots-clés : {info['keywords']}")
    if "coverage" in info:
        cv = info["coverage"]
        print(f"Couverture : {cv['covered']}/{cv['leaves']} sections couvertes, {cv['skipped']} écartées avec motif")
    if ql.is_style2(quiz):
        print("Lint content_style 2 : " + ("désactivé (--no-lint), avertissements seulement." if args.no_lint
                                           else "règles « slides » et « explication » en erreurs."))
    elif quiz.get("content_style") is None or quiz.get("content_style") == 1:
        # un quiz fraîchement généré porte toujours content_style 2 (skeleton) : s'il a disparu à la réécriture, le quiz
        # repasse en ancien format sans qu'aucune règle ne devienne une erreur ; le dire au lieu de sortir 0 en silence
        print(f"Format de contenu : content_style {'absent' if quiz.get('content_style') is None else '1'} = ancien format, règles "
              "« slides » et « explication » en avertissements seulement. Un quiz généré par `skeleton` doit porter "
              "\"content_style\": 2 : le rétablir s'il a été perdu.")
    print(f"{len(errors)} erreur(s), {len(warnings)} avertissement(s).")
    return 1 if errors else 0


def cmd_render(args):
    path = Path(args.quiz)
    try:
        quiz = ql.load_json(path)
    except ValueError as exc:
        print(f"ERREUR: {exc}")
        return 1
    errors, warnings, _ = ql.validate(quiz, path, check_note=False)
    if errors:
        report(errors, warnings)
        print("Rendu annulé : corriger les erreurs (quiz.py validate).")
        return 1
    (path.parent / "quiz.md").write_text(rd.quiz_md(quiz), encoding="utf-8")
    (path.parent / "correction.md").write_text(rd.correction_md(quiz), encoding="utf-8")
    print(f"Écrit : {path.parent / 'quiz.md'}")
    print(f"Écrit : {path.parent / 'correction.md'}")
    return 0


def cmd_grade(args):
    quiz = ql.load_json(args.quiz)
    data = ql.load_json(args.answers)
    raw = data.get("answers", data) if isinstance(data, dict) else {}
    answers = ql.sanitize_answers(quiz, raw)
    flags = data.get("flags", []) if isinstance(data, dict) else []
    mismatches, total, maxi = 0, 0.0, 0.0
    for q in quiz["questions"]:
        a = answers.get(q["id"])
        r = ql.question_result(q, a, {})
        total += r["score"]
        maxi += r["auto_max"]
        if r["auto_max"] > 0:
            ok = r.get("correct")
            if not ok:
                mismatches += 1
            key = q["answer"].get("correct", q["answer"].get("value"))
            given = None if a is None else a.get("choice", a.get("choices", a.get("value", a.get("raw"))))
            print(f"{'OK ' if ok else 'ÉCART'} {q['id']:<4} clé={key!r:<14} réponse={given!r}  ({r['auto_score']:g}/{r['auto_max']:g})")
        if r["rubric_max"] > 0:
            text = (a or {}).get("text", "").strip().replace("\n", " ")
            print(f"BARÈME {q['id']:<4} ({r['rubric_max']:g} pt) réponse : {text[:300] or '—'}")
    for f in flags:
        print(f"SIGNAL {f.get('id')}: {f.get('issue')} — {f.get('note', '')}")
    print(f"\nPortions automatiques : {total:g}/{maxi:g} ; {mismatches} écart(s) avec la clé ; {len(flags)} signalement(s).")
    return 0


def cmd_review_apply(args):
    ap = Path(args.attempt)
    attempt = ql.load_json(ap)
    quiz_path = ap.parent.parent / "quiz.json"
    quiz = ql.load_json(quiz_path)
    review = ql.load_json(args.review)
    try:
        ql.apply_review(quiz, attempt, review)
    except ValueError as exc:
        for line in str(exc).splitlines():
            print(f"ERREUR: {line}")
        return 1
    ql.write_json_atomic(ap, attempt)
    t = attempt["totals"]
    print(f"Revue appliquée : {ap}")
    parts = ", ".join(f"{ql.PART_LABELS.get(k, k)} {bp['score']:g}/{bp['max']:g}" for k, bp in t["by_part"].items())
    print(f"Score {t['score']:g}/{t['max']:g} ({t['percent']} %) — {parts} ; statut {attempt['status']}")
    cal = t["calibration"]
    if cal["questions"]:
        print(f"Calibration ({cal['questions']} q) : auto-notation {cal['self']:g} vs Claude {cal['claude']:g} sur {cal['max']:g}")
    return 0


def cmd_regrade(args):
    path = Path(args.quiz)
    quiz = ql.load_json(path)
    errors, warnings, _ = ql.validate(quiz, path, check_note=False)
    if errors:
        report(errors, warnings)
        return 1
    sha = ql.sha256_file(path)
    for ap in ql.attempt_paths(path.parent):
        att = ql.load_json(ap)
        before = (att.get("totals") or {}).get("score")
        ql.compute(quiz, att)
        att["regraded"] = {"at": ql.now_iso(), "quiz_revision": quiz.get("revision"), "quiz_sha256": sha}
        ql.write_json_atomic(ap, att)
        print(f"{ap.name} : {before} → {att['totals']['score']} / {att['totals']['max']}")
    return 0


def cmd_ls(args):
    idx = ql.index(Path(args.root))
    course_q = ql.norm_key(args.course) if args.course else None
    out = []
    for c in idx["courses"]:
        if course_q and course_q not in ql.norm_key(c["key"]) and course_q not in ql.norm_key(c.get("name") or "") \
                and course_q not in ql.norm_key(c.get("id") or ""):
            continue
        for q in c["quizzes"]:
            if args.week and args.week not in ((q.get("scope") or {}).get("weeks") or []):
                continue
            out.append({"course": c["key"], **q, "quiz_json": str(Path(args.root) / q["dir"] / "quiz.json")})
    if args.json:
        return dump(out)
    if not out:
        print("Aucun quiz.")
    for q in out:
        flag = f"  ERREUR: {q['error']}" if q.get("error") else ""
        print(f"{q['course']} / {q['dir'].split('/')[-1]}  [{q.get('id')}]  {q.get('title') or ''}  "
              f"({q.get('questions')} q, {q.get('max_points')} pt, ≈{q.get('minutes')} min, note {q.get('note_status')}){flag}")
        for a in q["attempts"]:
            if a.get("error"):
                print(f"    {a['file']}  ERREUR: {a['error']}")
                continue
            pend = f", {a['pending_points']:g} pt en attente" if a.get("pending_points") else ""
            parts = a.get("parts") or list(ql.PARTS)
            label = "complet" if list(parts) == list(ql.PARTS) else ", ".join(ql.PART_LABELS.get(k, k) for k in parts)
            hints = f", {a['hints']} indice(s)" if a.get("hints") else ""
            print(f"    {a['attempt_id']}  {label:<11} {a['status']:<11} {a['score']:g}/{a['max']:g} ({a['percent']} %){pend}{hints}")
    return 0


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=str(ql.EPFL_ROOT), help="racine des cours (défaut ~/Documents/EPFL)")
    common.add_argument("--vault", default=str(ql.VAULT), help="vault Obsidian (défaut ~/Documents/obsidian-repo)")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add = sub.add_parser
    sub.add_parser = lambda *a, **k: _add(*a, parents=[common], **k)

    p = sub.add_parser("locate"); p.add_argument("query"); p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_locate)

    p = sub.add_parser("extract"); p.add_argument("note")
    p.add_argument("--week", type=int, action="append"); p.add_argument("--lines", action="append")
    p.add_argument("--json", action="store_true"); p.set_defaults(fn=cmd_extract)

    p = sub.add_parser("slot"); p.add_argument("course_dir")
    p.add_argument("--week", type=int, action="append"); p.add_argument("--label")
    p.set_defaults(fn=cmd_slot)

    p = sub.add_parser("skeleton"); p.add_argument("course_dir"); p.add_argument("note")
    p.add_argument("--week", type=int, action="append"); p.add_argument("--lines", action="append")
    p.add_argument("--as-week", type=int, action="append", help="semaine(s) du quiz quand on utilise --lines")
    p.add_argument("--label"); p.add_argument("--lang", default="en")
    p.add_argument("--course-name"); p.add_argument("--title")
    p.add_argument("--out"); p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_skeleton)

    p = sub.add_parser("concepts"); p.add_argument("course_dir"); p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_concepts)

    p = sub.add_parser("themes"); p.add_argument("course_dir"); p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_themes)

    p = sub.add_parser("validate"); p.add_argument("quiz"); p.add_argument("--no-note", action="store_true")
    p.add_argument("--no-lint", action="store_true", help="règles slides / explication en avertissements (quiz content_style 2)")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("render"); p.add_argument("quiz"); p.set_defaults(fn=cmd_render)

    p = sub.add_parser("grade"); p.add_argument("quiz"); p.add_argument("answers"); p.set_defaults(fn=cmd_grade)

    p = sub.add_parser("review-apply"); p.add_argument("attempt"); p.add_argument("review")
    p.set_defaults(fn=cmd_review_apply)

    p = sub.add_parser("regrade"); p.add_argument("quiz"); p.set_defaults(fn=cmd_regrade)

    p = sub.add_parser("ls"); p.add_argument("--course"); p.add_argument("--week", type=int)
    p.add_argument("--json", action="store_true"); p.set_defaults(fn=cmd_ls)

    args = ap.parse_args()
    try:
        return args.fn(args) or 0
    except ValueError as exc:
        print(f"ERREUR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
