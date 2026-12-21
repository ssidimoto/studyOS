"""Rendu Markdown du layout par défaut : quiz.md (vierge, sans clé) et correction.md (clé complète).

Une section par partie, nettement démarquée, dans les deux fichiers :

    # <titre du quiz>                      correction.md : « # Correction — <titre> », puis ## Récapitulatif
    ---
    # Partie 1 — Concept                   en : « # Part 1 — Concept »
    4 questions · 6 pts · ≈ 10 min         quizlib.part_summary
    *<quiz.parts[].title>*
    <instructions>
    ## Questions                           correction.md : ## Tableau d'auto-correction, puis ## Corrigé
    ### A1 · 1 pt
    ---
    # Partie 2 — Approfondir
    …
"""
import quizlib as ql

L10N = {
    "en": {
        "points": "pt", "points_pl": "pts", "minutes": "min", "source": "Source", "lines": "lines",
        "question": "question", "questions": "questions",
        "select_all": "*(select all that apply)*", "select_one": "*(one answer)*",
        "true": "True", "false": "False", "justify": "Justification", "words": "words", "answer": "Answer",
        "your_answer": "Your answer", "correction": "Correction", "key": "Answer", "explanation": "Explanation",
        "why_wrong": "Why the other options are wrong", "model": "Model answer", "rubric": "Grading rubric",
        "criterion": "Criterion", "score": "Score", "part": "Part", "total": "Total", "tolerance": "tolerance",
        "verdict": "verdict", "see": "Reread", "theme": "Theme", "concepts": "Concepts", "skill": "Skill",
        "partial": "Partial credit: points × max(0, correct ticked/number correct − wrong ticked/number wrong).",
        "overview": "Overview", "self_table": "Self-grading table", "answer_key": "Answer key",
        "col_question": "Question", "col_questions": "Questions", "questions_h": "Questions",
        "errata": "Errata", "scope": "Weeks", "scope1": "Week", "sep": "; ", "c": ":", "cap": "0 if the verdict is wrong", "abs": "|value|",
    },
    "fr": {
        "points": "pt", "points_pl": "pts", "minutes": "min", "source": "Source", "lines": "lignes",
        "question": "question", "questions": "questions",
        "select_all": "*(plusieurs réponses possibles)*", "select_one": "*(une seule réponse)*",
        "true": "Vrai", "false": "Faux", "justify": "Justification", "words": "mots", "answer": "Réponse",
        "your_answer": "Ta réponse", "correction": "Correction", "key": "Réponse", "explanation": "Explication",
        "why_wrong": "Pourquoi les autres options sont fausses", "model": "Réponse modèle", "rubric": "Barème",
        "criterion": "Critère", "score": "Score", "part": "Partie", "total": "Total", "tolerance": "tolérance",
        "verdict": "verdict", "see": "À relire", "theme": "Thématique", "concepts": "Concepts", "skill": "Compétence",
        "partial": "Crédit partiel : points × max(0, bonnes cochées/nb bonnes − fausses cochées/nb fausses).",
        "overview": "Récapitulatif", "self_table": "Tableau d'auto-correction", "answer_key": "Corrigé",
        "col_question": "Question", "col_questions": "Questions", "questions_h": "Questions",
        "errata": "Errata", "scope": "Semaines", "scope1": "Semaine", "sep": " ; ", "c": " :", "cap": "0 si le verdict est faux", "abs": "|valeur|",
    },
}


def t(quiz):
    return L10N.get(quiz.get("language"), L10N["en"])


def fmt(x):
    return f"{x:g}"


def pts(x, T):
    """« 0.5 pt », « 1 pt », « 6 pts »."""
    return f"{fmt(x)} {T['points'] if x <= 1 else T['points_pl']}"


def n_questions(n, T):
    return f"{n} {T['question'] if n == 1 else T['questions']}"


def cell(s):
    return str(s).replace("|", "\\|")


def header(quiz, T):
    c = quiz.get("course") or {}
    total = sum(q["points"] for q in quiz["questions"])
    wl = (quiz.get("scope") or {}).get("weeks") or []
    weeks = ", ".join(map(str, wl)) or "—"
    src = quiz.get("source") or {}
    rng = ", ".join(f"{a}–{b}" for a, b in src.get("ranges") or [])
    return [
        f"# {quiz['title']}",
        "",
        f"**{c.get('name', '')}**{' · ' + c['semester'] if c.get('semester') else ''} · {T['scope1'] if len(wl) == 1 else T['scope']} {weeks} · "
        f"{n_questions(len(quiz['questions']), T)} · {pts(total, T)} · ≈ {ql.estimate_minutes(quiz)} {T['minutes']}",
        "",
        f"*{T['source']}{T['c']} `{src.get('note', '')}` ({T['lines']} {rng}) · id `{quiz['id']}` · rev. {quiz.get('revision', 1)}*",
        "",
    ]


def part_questions(quiz, key):
    return [q for q in quiz["questions"] if q["part"] == key]


def part_heading(n, key, T):
    """« Partie 1 — Concept » / « Part 2 — Approfondir » : libellé court (PART_LABELS), indépendant du titre long."""
    return f"{T['part']} {n} — {ql.PART_LABELS.get(key, key)}"


def part_stats(summary, T):
    return f"{n_questions(summary['questions'], T)} · {pts(summary['points'], T)} · ≈ {summary['minutes']} {T['minutes']}"


def part_block(quiz, n, part, summary, T):
    """Début de la section d'une partie : ligne horizontale, titre de niveau 1, chiffres, titre long, instructions."""
    s = summary.get(part["key"]) or {"questions": 0, "points": 0, "minutes": 0}
    out = ["---", "", f"# {part_heading(n, part['key'], T)}", "", part_stats(s, T), ""]
    if (part.get("title") or "").strip():
        out += [f"*{part['title'].strip()}*", ""]
    if (part.get("instructions") or "").strip():
        out += [part["instructions"].strip(), ""]
    return out


def pts_label(q, T):
    return pts(q["points"], T)


def theme_labels(quiz):
    return {th["id"]: th.get("label") or th["id"] for th in quiz.get("themes") or [] if isinstance(th, dict) and th.get("id")}


def theme_of(q, themes):
    return themes.get(q.get("theme"), q.get("theme") or "—")


def quiz_md(quiz):
    T = t(quiz)
    summary = ql.part_summary(quiz)
    out = header(quiz, T)
    for n, part in enumerate(quiz["parts"], 1):
        out += part_block(quiz, n, part, summary, T)
        out += [f"## {T['questions_h']}", ""]
        for q in part_questions(quiz, part["key"]):
            out += [f"### {q['id']} · {pts_label(q, T)}", ""]
            if q.get("context"):
                out += [q["context"].strip(), ""]
            out += [q["prompt"].strip(), ""]
            if q["type"] in ("single", "multi"):
                out += [T["select_all"] if q["type"] == "multi" else T["select_one"], ""]
                out += [f"- [ ] **{o['id']})** {o['text']}" for o in q["options"]] + [""]
            elif q["type"] == "tf":
                out += [f"- [ ] {T['true']}", f"- [ ] {T['false']}", ""]
                if ql.rubric_max(q) > 0:
                    mw = (q["answer"].get("justify") or {}).get("max_words")
                    limit = f" (≤ {mw} {T['words']})" if mw else ""
                    out += [f"**{T['justify']}**{limit}{T['c']}", "", "&nbsp;", "", "&nbsp;", ""]
            elif q["type"] == "numeric":
                unit = q["answer"].get("unit") or ""
                out += [f"**{T['answer']}**{T['c']} ______ {unit}".rstrip(), ""]
            elif q["type"] == "open":
                mw = q.get("max_words")
                limit = f" (≤ {mw} {T['words']})" if mw else ""
                out += [f"**{T['answer']}**{limit}{T['c']}", "", "&nbsp;", "", "&nbsp;", "", "&nbsp;", ""]
    return "\n".join(out).rstrip() + "\n"


def source_line(q, T, themes):
    ref = q.get("source_ref") or {}
    heads = T['sep'].join(ql.ref_headings(ref))
    pages = f" ({ref['pages']})" if ref.get("pages") else ""
    theme = f" · {T['theme']}{T['c']} {theme_of(q, themes)}" if themes else ""
    return f"*{T['see']}{T['c']} {heads}{pages}{theme} · {T['concepts']}{T['c']} {', '.join(q.get('concepts') or [])} · {T['skill']}{T['c']} {q.get('skill')}*"


def rubric_table(holder, T):
    rows = [f"| {T['criterion']} | {T['points']} | ✓ |", "|---|---|---|"]
    for r in holder.get("rubric") or []:
        rows.append(f"| **{r['id']}** — {cell(r['criterion'])} | {fmt(r['points'])} | |")
    return rows


def overview_table(quiz, summary, T):
    """Récapitulatif en tête de correction.md : une ligne par partie, puis le total du quiz."""
    rows = [f"| {T['part']} | {T['col_questions']} | {T['points']} | {T['score']} |", "|---|---|---|---|"]
    for n, part in enumerate(quiz["parts"], 1):
        s = summary.get(part["key"]) or {"questions": 0, "points": 0}
        rows.append(f"| {part_heading(n, part['key'], T)} | {s['questions']} | {fmt(s['points'])} | |")
    total = sum(q["points"] for q in quiz["questions"])
    rows.append(f"| **{T['total']}** | **{len(quiz['questions'])}** | **{fmt(total)}** | |")
    return rows


def self_table(qs, T, themes):
    """Tableau d'auto-correction d'une partie : une ligne par question, puis le total de la partie."""
    total = fmt(sum(q["points"] for q in qs))
    if themes:
        rows = [f"| {T['col_question']} | {T['theme']} | {T['points']} | {T['score']} |", "|---|---|---|---|"]
        rows += [f"| {q['id']} | {cell(theme_of(q, themes))} | {fmt(q['points'])} | |" for q in qs]
        rows.append(f"| **{T['total']}** | | **{total}** | |")
    else:
        rows = [f"| {T['col_question']} | {T['points']} | {T['score']} |", "|---|---|---|"]
        rows += [f"| {q['id']} | {fmt(q['points'])} | |" for q in qs]
        rows.append(f"| **{T['total']}** | **{total}** | |")
    return rows


def answer_key(q, T):
    """Clé courte affichée dans le titre de la question (vide pour open)."""
    ans = q["answer"]
    if q["type"] == "single":
        return f"**{ans['correct']}**"
    if q["type"] == "multi":
        return ", ".join(f"**{c}**" for c in sorted(ans["correct"]))
    if q["type"] == "tf":
        return f"**{T['true'] if ans['value'] else T['false']}**"
    if q["type"] == "numeric":
        tol = ans.get("tolerance", 0)
        tol_s = f" ({T['tolerance']} ± {fmt(tol)}{(' × ' + T['abs']) if ans.get('relative') else ''})" if tol else ""
        return f"**{fmt(ans['value'])}{(' ' + ans['unit']) if ans.get('unit') else ''}**{tol_s}"
    return ""


def correction_md(quiz):
    T = t(quiz)
    themes = theme_labels(quiz)
    summary = ql.part_summary(quiz)
    out = header(quiz, T)
    out[0] = f"# {T['correction']} — {quiz['title']}"
    if quiz.get("errata"):
        out += [f"**{T['errata']}**{T['c']}", ""]
        out += [f"- rev. {e.get('revision', '?')} — {e.get('note', e)}" if isinstance(e, dict) else f"- {e}" for e in quiz["errata"]]
        out += [""]
    out += [f"## {T['overview']}", ""] + overview_table(quiz, summary, T) + [""]

    for n, part in enumerate(quiz["parts"], 1):
        qs = part_questions(quiz, part["key"])
        out += part_block(quiz, n, part, summary, T)
        out += [f"## {T['self_table']}", ""] + self_table(qs, T, themes) + [""]
        out += [f"## {T['answer_key']}", ""]
        for q in qs:
            ans = q["answer"]
            key = answer_key(q, T)
            out += [f"### {q['id']} · {pts_label(q, T)}" + (f" — {T['key']}{T['c']} {key}" if key else ""), ""]
            if q.get("context"):
                out += [q["context"].strip(), ""]
            out += [q["prompt"].strip(), ""]
            if q["type"] in ("single", "multi"):
                correct = {ans["correct"]} if q["type"] == "single" else set(ans["correct"])
                out += [f"- {'✅' if o['id'] in correct else '❌'} **{o['id']})** {o['text']}" for o in q["options"]] + [""]
            explanation = q["explanation"].strip()
            if ql.is_style2(quiz) and "\n" in explanation:     # correction complète en puces : un bloc, pas collé au tiret
                out += [f"**{T['explanation']}**{T['c']}", "", explanation, ""]
            else:
                out += [f"**{T['explanation']}** — {explanation}", ""]
            fb = q.get("option_feedback") or {}
            if fb:
                out += [f"**{T['why_wrong']}**{T['c']}", ""]
                out += [f"- **{k})** {v}" for k, v in sorted(fb.items())] + [""]
            if q["type"] == "multi":
                out += [f"*{T['partial']}*", ""]
            holder = ans.get("justify") if q["type"] == "tf" else ans if q["type"] == "open" else None
            if holder and holder.get("rubric"):
                if q["type"] == "tf":
                    out += [f"*{T['verdict']}{T['c']} {pts(ans['verdict_points'], T)}{T['sep']}{T['justify']}{T['c']} {pts(ql.rubric_max(q), T)} ({T['cap']})*", ""]
                if not ql.is_style2(quiz):      # content_style 2 : l'explication est la correction complète, sans réponse modèle
                    out += [f"**{T['model']}**{T['c']}", "", holder["model_answer"].strip(), ""]
                out += [f"**{T['rubric']}**{T['c']}", ""] + rubric_table(holder, T) + [""]
            out += [source_line(q, T, themes), ""]
    return "\n".join(out).rstrip() + "\n"
