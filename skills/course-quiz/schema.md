# Contrat de données (schema_version 1)

Ce contrat vaut pour tout ce qui lit ou écrit les quiz : le skill, le serveur, la page web et le chat.

**Implémentation de référence** : `scripts/quizlib.py` (`validate`, `compute`, `apply_self`, `apply_review`, `apply_claude_question`, `apply_manual`, `index`, `parse_parts`, `quiz_changed`).

## Organisation : le système de fichiers comme base de données

```
~/Documents/EPFL/<Semestre>/<Cours>/quizzes/<label>/
    quiz.json                      source de vérité (questions, clé, barèmes)
    quiz.md, correction.md         rendus générés — ne pas éditer
    attempts/<YYYYMMDD-HHMMSS>.json  une tentative par fichier (suffixe -2, -3 si collision)
~/Documents/EPFL/.course-quiz/     dossier de travail du chat (chats.json, CLAUDE.md du tuteur)
```

- **Découverte des quiz** : `~/Documents/EPFL/*/quizzes/*/quiz.json` et `~/Documents/EPFL/*/*/quizzes/*/quiz.json`, à profondeur fixe. Il n'y a pas de registre central.
- **Fichiers autonomes** : chaque fichier porte ses identifiants. Une vue d'ensemble (statistiques, maîtrise) peut tout reconstruire par un scan, ou importer le scan dans SQLite si le volume l'exige.
- **Clés globales** :
  - quiz : `quiz.id` ;
  - tentative : `attempt_id` = `<quiz.id>@<horodatage>` ;
  - cours : `key` de `/api/index` (= `course.dir`, ex. `Ma1/CorpStrat`) ; slug d'URL de la page du cours (`/c/<slug>`) : `<semester>-<course.id>` en minuscules (`ma1-corpstrat`) ;
  - thématique : `<course.id>:<theme.id>` ;
  - concept (sous-thématique) : `<course.id>:<concept.id>` ;
  - partie : `core` / `deep`, clés indépendantes de la langue.

**Parties** :

| Clé | Ids | Libellé affiché | Slug d'URL | Alias acceptés |
|---|---|---|---|---|
| `core` | `A…` | Concept | `concept` | `core`, `concept` |
| `deep` | `B…` | Approfondir | `approfondir` | `deep`, `approfondir` |

`complet`, `tout` et `all` désignent les deux parties.

## `quiz.json`

| Champ | Type | Règle |
|---|---|---|
| `schema_version` | int | `1` |
| `id` | slug | `<semestre>-<cours>-<label>`, ex. `ma1-corpstrat-w02`, `ma1-corpstrat-w02-v2` ; **jamais modifié** |
| `revision` | int ≥ 1 | +1 à chaque correction en place (clé erronée, faute) |
| `errata` | liste | `{revision, date, note}` pour chaque correction en place |
| `title`, `language`, `created_at` | str | `language` : code ISO (`en`, `fr`) ; `created_at` : ISO 8601 |
| `course` | objet | `{id, name, semester, dir, moc}` ; `dir` est relatif à la racine EPFL |
| `scope` | objet | `{label: "W02", weeks: [2]}` |
| `source` | objet | `{vault, note, selector, ranges: [[a, b]], sha256}` ; `note` est relatif au vault ; `sha256` porte sur le texte des plages seulement |
| `coverage.skipped` | liste | `{heading, reason}` : sections volontairement non testées |
| `keywords` | liste de str | 5–20 mots-clés de la section (optionnel, recommandé) |
| `themes` | liste | `{id: kebab-case, label, concepts: [concept ids], keywords?: [str]}` : thématiques (≈ une par section `##`) ; ids stables dans un même cours (optionnel, recommandé) |
| `concepts` | liste | `{id: kebab-case, label}` : sous-thématiques ; ids stables dans un même cours |
| `parts` | liste | exactement `[{key: "core", title, instructions}, {key: "deep", …}]` |
| `questions` | liste | voir ci-dessous ; core (`A…`) avant deep (`B…`) |

**Titres par défaut des parties** (`skeleton`) :

- fr : « Partie 1 — Concept : définitions & notions », « Partie 2 — Approfondir : intuition & maîtrise » ;
- en : « Part 1 — Concept: definitions & notions », « Part 2 — Approfondir: intuition & mastery ».

`skeleton` écrit `"keywords": []` et `"themes": []` avant `"concepts"`.

### Thématiques et mots-clés

**`keywords`** : chaque élément est une chaîne non vide après `strip`, ≤ 60 caractères, unique sans tenir compte de la casse.

**`themes`** : chaque concept appartient à **un seul** thème ; les `keywords` d'un thème suivent les règles de `quiz.keywords`, sauf le nombre.

| `validate` | Cas |
|---|---|
| **Erreur** | `keywords` pas une liste, élément non-str, vide, > 60 car. ou doublon |
| **Erreur** | `themes` pas une liste ; `id` invalide ou dupliqué ; `label` vide ; `concepts` pas une liste ; concept inconnu ; concept dans deux thèmes ; `keywords` de thème malformés |
| **Erreur** | `quiz.themes` non vide et question sans `theme`, ou `theme` inconnu (y compris quand `quiz.themes` est vide ou absent) |
| Avertissement | `keywords` absent ou vide (« pas de mots-clés (keywords) ») ; nombre hors 5–20 |
| Avertissement | `themes` absent ou vide (« pas de thématiques (themes) ») ; concept déclaré dans aucun thème ; thème utilisé par aucune question ; thème sans concepts |
| Avertissement | concepts d'une question absents de `themes[theme].concepts`, sauf `skill: "synthesize"` |

### Question

**Champs communs** :

- `id` ;
- `part` ;
- `type` ;
- `points` (> 0) ;
- `theme` : id de thématique (obligatoire dès que `quiz.themes` est non vide) ;
- `concepts` : liste d'ids ;
- `skill` : define | recognize | distinguish | apply | mechanism | transfer | counterfactual | spot-flaw | boundary | predict | synthesize ;
- `source_ref` : `{heading: str | [str], pages}` ;
- `context` (optionnel) ;
- `prompt` ;
- `explanation` ;
- `max_words` (optionnel).

| `type` | Champs propres | `answer` |
|---|---|---|
| `single` | `options: [{id, text}]` (3–5), `option_feedback: {id: text}` | `{correct: "b"}` |
| `multi` | `options` (3–6), `option_feedback` | `{correct: ["a", "c"]}` (au moins 1 bonne et au moins 1 fausse) |
| `tf` | — | `{value: bool, verdict_points, justify?: {max_words, model_answer, rubric}}` ; `justify` obligatoire si `points > verdict_points` |
| `numeric` | — | `{value, tolerance, relative?: bool, unit?}` |
| `open` | `max_words` | `{model_answer, rubric: [{id: "r1", points, criterion}]}` ; Σ rubric = `points` |

## `attempts/<ts>.json`

```json
{
  "schema_version": 1,
  "attempt_id": "ma1-corpstrat-w02@20260915-183012",
  "quiz_id": "ma1-corpstrat-w02", "quiz_revision": 1, "quiz_sha256": "…",
  "started_at": "…", "submitted_at": "…", "duration_s": 2710,
  "status": "submitted | self_graded | reviewed",
  "parts": ["core", "deep"],
  "hints": {"B4": 2},
  "answers": {
    "A1": {"choice": "b"}, "A2": {"choices": ["a", "c"]}, "A3": {"value": false, "text": "…"},
    "B2": {"raw": "0,25", "value": 0.25}, "B4": {"text": "…"}
  },
  "grading": {
    "B4": {
      "auto":   {"score": 1, "correct": true},
      "self":   {"criteria": ["r1", "r2"], "score": 3, "at": "…"},
      "claude": {"criteria": ["r1"], "score": 2, "feedback": "…", "override_auto": {"score": 1, "reason": "…"}, "at": "…"},
      "manual": {"score": 2.5, "at": "…"},
      "result": {"score": 2.5, "max": 4, "pending": 0, "rubric_by": "manual | claude | self | empty | cap | null", "computed_score": 2}
    }
  },
  "totals": {
    "score": 23.5, "max": 40, "percent": 58.8, "pending_points": 0,
    "by_part": {"core": {"score": 14, "max": 18, "pending": 0, "percent": 77.8}, "deep": {"…": "…"}},
    "by_theme": {"five-forces": {"score": 9, "max": 14, "pending": 0}, "_autres": {"…": "…"}},
    "by_concept": {"five-forces-buyer-power": {"score": 2, "max": 4, "pending": 0}},
    "calibration": {"questions": 3, "self": 9, "claude": 7, "max": 12}
  },
  "claude_review": {"at": "…", "quiz_revision": 1, "summary": "…", "strengths": [], "weak_concepts": [{"concept", "why", "reread": {"heading", "pages"}}], "next_steps": []},
  "regraded": {"at": "…", "quiz_revision": 2, "quiz_sha256": "…"}
}
```

**Périmètre** : une tentative peut ne couvrir qu'une partie.

- `parts` : liste canonique ordonnée (`["core"]`, `["deep"]` ou `["core", "deep"]`), toujours écrite par `new_attempt`. **Absente** (tentative ancienne) = les deux parties.
- Les questions hors périmètre n'existent pas pour la tentative : réponses ignorées à la création, entrées `grading` supprimées, aucune couche `self`, `claude` ou `manual` acceptée.
- `hints` : `{qid: nombre d'indices demandés}` (entiers 1–99, questions du périmètre), toujours écrit, éventuellement `{}`.

**Totaux** (tous restreints au périmètre) :

- `by_part` : seulement les parties du périmètre ;
- `by_theme` : `{theme_id: {score, max, pending}}` ; une question sans `theme` va sous `_autres` ; Σ `score` = `totals.score` et Σ `max` = `totals.max` ;
- `by_concept` : `{concept_id: {score, max, pending}}` (une question compte pour chacun de ses concepts) ;
- `calibration` et `status` : mêmes règles qu'avant, sur le périmètre.

**Couches de `grading`** : chaque acteur écrit la sienne, et aucun n'écrase celle d'un autre.

- `auto` : recalculée par `compute` à partir des réponses et de la clé actuelle.
- `self` : auto-correction au barème (`PATCH /api/attempts/<id>/self`), jamais par Claude. La page ne la propose plus ; elle reste lue pour les tentatives anciennes.
- `claude` : écrite par `quiz.py review-apply` (`apply_review` : remplace toutes les couches `claude` d'un coup, avec `claude_review`), ou question par question par la correction automatique du serveur (`scripts/autograde.py`, `apply_claude_question` : couche `claude` de cette question seulement, sans `claude_review`).
- `manual` : points saisis par l'élève sur la page quand il juge la note de Claude fausse (`PATCH /api/attempts/<id>/points`) : total de la question, borné à [0, `points`] ; questions à barème seulement. Jamais écrite par Claude ; la correction automatique ne note pas une question qui en a une.
- `result` et `totals` : caches recalculés à chaque écriture. Ne jamais les éditer.

**Quiz modifié** : `quiz_changed(entry, attempt)` est vrai si le sha256 actuel de `quiz.json` ne vaut ni `attempt.quiz_sha256` ni `attempt.regraded.quiz_sha256`.

## Règles de notation

Chaque question a deux portions : **automatique** et **barème**.

| `type` | Portion automatique | Portion barème |
|---|---|---|
| `single` | `points` si la bonne option est choisie, sinon 0 | — |
| `multi` | `points × max(0, TP/\|C\| − FP/\|W\|)`, arrondi à 0,01 | — |
| `numeric` | `points` si `\|x − v\| ≤ tol` (`tol × \|v\|` si `relative`), sinon 0 ; saisie tolérante (`0,25`, `1/4`, `−`, espaces, `%` retiré) | — |
| `tf` | `verdict_points` si le verdict est juste | `points − verdict_points` : critères cochés ; **0 si le verdict est faux** (plafond) |
| `open` | — | somme des critères cochés |

Dans la formule `multi` : C = options correctes, W = options fausses, TP = correctes cochées, FP = fausses cochées.

**Priorités :**

- **Portion automatique** : `claude.override_auto.score` s'il existe, sinon `auto`.
- **Portion barème** : `claude.criteria`, sinon `self.criteria`. Sans l'un ni l'autre : 0 si la réponse est vide, **en attente** sinon.
- **Score d'un barème** : recalculé depuis les critères.
- **Points de l'élève** (`manual.score`) : remplacent le score de toute la question (portions automatique et barème), plus rien en attente, `rubric_by: "manual"` ; `result.computed_score` garde le score calculé sans eux.

**Totaux** : les portions en attente comptent 0 dans `score`, et `pending_points` les signale.

**Réponse donnée** (`is_answered`, identique à `isAnswered` d'`app.js`) : `single` → `choice` ; `multi` → `choices` non vide ; `tf` → `value` booléen ; `numeric` → `raw` non vide ; `open` → `text` non vide après `strip`.

**Statut :**

- `reviewed` : une couche `claude` ou un `claude_review` existe ;
- `self_graded` : plus aucun point en attente ;
- `submitted` : sinon.

## `review.json` (entrée de `quiz.py review-apply`)

```json
{"attempt_id": "…", "questions": {"<qid>": {"criteria": ["r1"], "override_auto": {"score": 1, "reason": "…"}, "feedback": "…"}},
 "summary": "…", "strengths": ["…"], "weak_concepts": [{"concept": "<concept id>", "why": "…", "reread": {"heading": "…", "pages": "…"}}],
 "next_steps": ["…"]}
```

**Refusée si :**

- une question est hors du périmètre de la tentative (`parts`) ;
- un critère n'existe pas dans le barème ;
- une question à barème répondue **du périmètre** n'a pas de `criteria` (sauf `tf` plafonné) ;
- un `override_auto` sort de `[0, portion automatique]` ou n'a pas de raison ;
- un concept est inconnu ;
- `summary` est vide.

## API du serveur (`scripts/serve.py`, 127.0.0.1)

### Pages et fichiers

| Route | Réponse |
|---|---|
| `/`, `/q/<id>`, `/a/<attempt_id>` | coquille `app.html` |
| `/q/<id>/<partie>` | coquille ; `<partie>` ∈ `concept`, `approfondir`, `core`, `deep`, `complet`, `tout`, `all` (sinon 404) |
| `/c/<slug>`, `/c/<slug>/thematiques`, `/c/<slug>/thematiques/<theme_id>` | coquille (page de cours : quiz, thématiques, panneau d'une thématique) ; chaque segment `^[A-Za-z0-9_.:-]{1,120}$`, sinon 404 |
| `/dashboard`, `/dashboard/<cours>[/<s2>[/<s3>]]` | ancien tableau de bord, retiré : `302 Location: /` (sans segment) ou `/c/<cours>` ; segments invalides ou plus de 3 → 404 |
| `/assets/app.js`, `chat.js` | `text/javascript` ; 404 si le fichier n'existe pas (`dashboard.js` n'est plus servi) |
| `/assets/style.css`, `chat.css` | `text/css` ; 404 si le fichier n'existe pas (`dashboard.css` n'est plus servi) |
| `/vendor/katex/…` | KaTeX local, sinon redirection vers le CDN |

La query string ne compte pas pour le routage de la coquille : `/q/<id>/concept?nouveau`, `/q/<id>/approfondir?retour=/c/<slug>/thematiques/<theme_id>` servent `app.html`.

### Quiz et tentatives

| Route | Réponse |
|---|---|
| `GET /api/ping` | `{app: "course-quiz", schema, root, api: 3, features: ["parts", "themes", "stats", "chat", "autograde", "prefs"], user}` ; `user` = prénom d'affichage local : `$QUIZ_USER_NAME`, sinon 1er mot du champ GECOS, sinon login avec majuscule initiale ; `null` si rien |
| `GET /api/prefs` | `{archived: [slug, …]}` : préférences de l'interface, lues dans `<root>/.course-quiz/prefs.json` (`scripts/prefs.py`) ; fichier absent ou illisible → `{archived: []}` ; entrées invalides ignorées |
| `PUT /api/prefs` | corps `{archived: [slug, …]}` → `200 {archived}` (liste dédoublonnée dans l'ordre) ; chaque slug `^[A-Za-z0-9_.:-]{1,120}$`, au plus 500, sinon 400 ; écriture atomique sous verrou, champs inconnus du fichier conservés ; mêmes garanties que les autres écritures (Host, Origin, 415, 413) |
| `GET /api/index` | `{schema_version, root, generated_at, courses: [{key, id, name, semester, quizzes: [Q]}]}` |
| `GET /api/quizzes/<id>` | vue élève : sans `answer`, `explanation`, `option_feedback`, `source_ref`, `concepts`, `skill`, `theme` (par question), `coverage`, `errata` ; avec `themes: [{id, label}]`, `keywords`, `part_summary`, `estimated_minutes`, `max_points` ; 422 si quiz invalide |
| `POST /api/quizzes/<id>/attempts` | corps `{started_at, quiz_revision?, answers, parts? \| part?, hints?}` → `201 {attempt_id, status, totals, parts, autograde?}` ; `parts` absent = les deux ; partie inconnue → 400 ; `autograde` présent si la correction automatique a été lancée |
| `GET /api/attempts/<attempt_id>` | `{attempt, quiz (complet, + estimated_minutes, part_summary), quiz_changed, note_status, autograde}` ; `attempt` recalculé par `compute` à la volée (fichier non réécrit) ; `autograde` : état de la correction automatique, `null` si aucune depuis le démarrage du serveur |
| `PATCH /api/attempts/<attempt_id>/points` | corps `{grades: {qid: {score: nombre \| null}}}` → `{attempt}` : points de l'élève (couche `manual`, total de la question) ; `null` les efface (retour à la note de Claude) ; qid inconnu, hors périmètre ou sans barème, score hors de [0, points], booléen ou non numérique, `grades` vide → 400 ; écriture sous verrou après relecture |
| `PATCH /api/attempts/<attempt_id>/self` | corps `{grades: {qid: {criteria: [...] \| null}}}` → `{attempt}` ; qid hors périmètre → 400 (ancienne auto-correction, plus utilisée par la page) |
| `POST /api/attempts/<attempt_id>/review` | corps `{}` → `202 {autograde}` : (re)lance la correction automatique des réponses rédigées pas encore notées ; 404 tentative inconnue ; 409 correction déjà en file ou en cours, ou review complète déjà là (`claude_review`) ; 422 plus aucune réponse rédigée à noter |
| `GET /api/stats` | `{schema_version: 1, generated_at, levels: {maitrise: 80, en_cours: 50}, kpis, semesters: [...], errors: [{path, error}]}` (`scripts/stats.py`, `build(root)`) ; `errors` liste les quiz ou tentatives illisibles, ignorés sans faire échouer le calcul |
| | **Thème** d'un cours (`semesters[].courses[].themes[]`) : `{id, label, keywords, mastery, quizzes, concepts, questions}` ; `questions` = TOUTES les questions du cours rattachées au thème, répondues ou non, dans l'ordre du cours (ordre de `courses[].quizzes`, puis ordre du quiz) : `{quiz_id, question_id, part, type, prompt, max_points, score, pending, correct, attempt_id}` ; `prompt` = Markdown complet ; `score`, `pending`, `correct` (`true`/`false`, `null` si en attente) et `attempt_id` viennent de la tentative retenue de la partie, `null` si la question n'y figure pas. Thème synthétique `_autres` (« Autres ») pour les questions sans thématique déclarée |

**Quiz `Q` de l'index** : `{id, dir, title, language, scope, created_at, revision, questions, max_points, minutes, note_status, concepts, themes: [{id, label}], keywords, part_summary, error, attempts: [A]}`.

**Tentative `A` de l'index** : `{attempt_id, submitted_at, duration_s, status, score, max, percent, pending_points, by_part, quiz_revision, parts, answered, answered_by_part, hints}` ; `answered` = questions du périmètre répondues, `answered_by_part` = `{partie: n}` pour chaque partie du périmètre, `hints` = total des indices. Les tentatives sont listées dans l'ordre chronologique (horodatage du fichier, puis suffixe de collision `-2`, `-3`…).

**`part_summary`** : `{core: {questions, points, minutes}, deep: {questions, points, minutes}}`.

### Correction automatique (`scripts/autograde.py`)

À la soumission (`POST /api/quizzes/<id>/attempts`), si `QUIZ_AUTOGRADE` ne vaut pas `0` et que la tentative a au moins une réponse à noter, le serveur fait corriger les réponses rédigées par la CLI `claude` locale.

**Réponse à noter** : question à barème (`open`, ou `tf` avec justification) du périmètre, texte non vide, pas un `tf` au verdict faux (plafond), et **pas encore notée** (ni `claude.criteria`, ni `manual`) : une relance ne corrige que ce qui reste.

**État `autograde`** (en mémoire, perdu au redémarrage du serveur) :

```json
{"state": "queued | running | done | failed", "started_at": "…", "finished_at": "… | null",
 "error": "message en français | null", "note": "remarque | null", "model": "sonnet", "cost_usd": 0.05, "tries": 1,
 "total": 3, "graded": ["B2", "B4"], "current": "B5 | null"}
```

- `queued` : en attente d'un créneau (au plus `QUIZ_GRADE_MAX_PROCS` corrections simultanées, défaut 2) ;
- `running` : `total` = questions à noter au départ, `graded` = questions déjà notées et écrites (ordre d'arrivée), `current` = question que Claude est en train d'écrire (`null` entre deux) ;
- `done` : toutes notées ; `note` non nul si une review complète (« corrige mon quiz ») est arrivée entre-temps ;
- `failed` : CLI introuvable, délai `QUIZ_GRADE_TIMEOUT` dépassé (défaut 300 s), ou questions toujours manquantes après deux appels ; les questions déjà notées le restent ;
- `tries` : appels de la CLI (un second, pour les seules questions manquantes, avec la raison jointe au prompt) ; `cost_usd` : coût cumulé.

**Appel** : `claude -p --output-format=stream-json --verbose --include-partial-messages --model=$QUIZ_GRADE_MODEL --tools "" --strict-mcp-config --disable-slash-commands --no-session-persistence --permission-mode=dontAsk --max-turns=2`, prompt sur stdin, environnement nettoyé comme le chat, dossier de travail neutre (`<tmp>/course-quiz-autograde`).

**Sortie, lue au fil de l'eau** (deltas `text_delta`) : un bloc texte par question, sans JSON (le LaTeX du feedback y serait abîmé par les échappements) :

```
@@@ B2
CRITERES: r1, r3
Feedback en Markdown, formules $…$ telles quelles.
@@@ FIN B2
```

`CRITERES: aucun` = aucun critère. Texte hors blocs ignoré ; marqueurs tolérés avec `**` ou `` ` `` autour ; ids de critères sans tenir compte de la casse. Chaque bloc complet et valide (qid demandé, critères du barème, feedback non vide) est écrit **aussitôt** par `apply_claude_question`, sous le verrou, après relecture du fichier ; une question notée à la main entre-temps (`manual`) n'est pas touchée. CLI sans deltas : le texte de `result` est lu à la fin.

### Chat avec Claude (local)

| Route | Réponse |
|---|---|
| `GET /api/chats?course=&quiz=&attempt=&mode=&archived=` | `{chats: [méta]}`, du plus récent au plus ancien ; filtres optionnels (`course` = clé de cours de l'index, `quiz` = `quiz.id`, `attempt` = `attempt_id`, `mode` = `tutor` \| `hint`) ; `archived=1` inclut les conversations archivées (exclues par défaut) |
| `POST /api/chats` | corps `{context, title?}` → `201` méta |
| `GET /api/chats/<id>` | `{chat: méta, messages: [{role: "user" \| "assistant", text, at, tools: [{name, detail}]}], transcript: "ok" \| "missing"}` |
| `PATCH /api/chats/<id>` | corps `{title?, archived?}` → méta |
| `POST /api/chats/<id>/messages` | corps `{text, page?}` → `200` flux NDJSON (ci-dessous) |
| `POST /api/chats/<id>/stop` | corps `{}` (`application/json`, sinon 415) → `{stopped: bool}` (`false` si aucun tour en cours) |
| `GET /api/claude/status` | `{available, bin, version, model}` |

Tant que les modules ne sont pas installés, `/api/chats…` et `/api/claude/status` répondent `503 {error}`.

**`context`** : `{kind, course_key?, quiz_id?, part?, attempt_id?, theme_id?, question_id?}`.

| `kind` | Sujet | Champs utiles |
|---|---|---|
| `general` | révision en général | — |
| `course` | un cours | `course_key` |
| `quiz` | un quiz | `quiz_id`, `part?` |
| `attempt` | une tentative corrigée | `attempt_id` |
| `theme` | une thématique | `course_key`, `theme_id` (le seau synthétique `_autres` est accepté : il regroupe les questions sans thématique) |
| `question` | une question corrigée | `attempt_id`, `question_id` |
| `hint` | indice pendant un quiz (mode `hint`) | `quiz_id`, `part?`, `question_id` |

**Méta d'un chat** : `{id, title, context, mode: "tutor" | "hint", cwd, created_at, updated_at, message_count, last_preview, persisted, archived, busy, total_cost_usd, last_error, last_question_id}`.

- `id` = uuid de la session Claude Code (`^[0-9a-f]{8}-…-[0-9a-f]{12}$`, sinon 404) ;
- `persisted` : le transcript de la session existe sur disque ;
- `busy` : un tour est en cours pour ce chat.

**`page`** (optionnel) : la page affichée au moment du message, `{name, ctx}` (`window.CQ.page`).

**Flux de `POST /api/chats/<id>/messages`** : `application/x-ndjson`, un objet JSON par ligne, connexion fermée à la fin.

| `type` | Champs | Quand |
|---|---|---|
| `start` | `chat_id, session_id, model` | premier événement |
| `delta` | `text` | morceau de réponse |
| `tool` | `name, detail` | Claude lit un fichier ou cherche |
| `done` | `text, cost_usd, duration_ms, turns, persisted` | réponse complète ; dernier événement |
| `error` | `code, message` | échec ou arrêt ; dernier événement (codes ci-dessous) |

Codes de l'événement `error` (liste fermée ; `message` en français, lisible par l'élève) :

| `code` | Sens |
|---|---|
| `stopped` | arrêt demandé par `POST /api/chats/<id>/stop` (pas un échec : l'UI garde le texte déjà reçu) |
| `claude_failed` | la CLI `claude` a échoué (code de sortie non nul, sortie illisible, erreur signalée par Claude) |
| `timeout` | le tour a dépassé le délai maximal |
| `internal` | exception non gérée côté serveur (émis par `serve.py`) ; peut arriver après `start` et des `delta` |

Les erreurs détectées avant le flux sont des réponses JSON classiques : 400 (texte vide, corps invalide), 404 (chat inconnu), 409 (tour déjà en cours), 503 (Claude local indisponible).

**Stockage du chat :**

- **Dossier de travail** : `~/Documents/EPFL/.course-quiz/` (`QUIZ_CHAT_CWD`) : index `chats.json` (métadonnées) et `CLAUDE.md` (consignes du tuteur).
- **Messages** : transcripts Claude Code `~/.claude/projects/-home-anas-Documents-EPFL--course-quiz/<uuid>.jsonl` (`QUIZ_CLAUDE_PROJECTS`), **source de vérité** des messages ; `chats.json` n'en garde qu'un résumé.
- **Claude** : CLI `claude` locale, modèle `sonnet` (`QUIZ_CHAT_MODEL`), outils en **lecture seule**.
- **Mode `hint`** : aide pendant un quiz sans accès à la clé (ni `quiz.json`, ni `correction.md`) ; un indice = un clic sur 💡 suivi d'un envoi réussi (compté une fois par clic dans `hints` de la tentative) ; les messages de suivi de la conversation d'indices ne sont pas comptés.

### Garanties

- `Host` obligatoirement `127.0.0.1:<port>` ou `localhost:<port>` (sinon 403) ;
- `POST` et `PATCH` : en-tête `Origin` absent, ou exactement `http://127.0.0.1:<port>` / `http://localhost:<port>` (sinon `403 {"error": "Origin non autorisée"}`) ;
- écritures en `application/json` seulement (sinon 415), corps ≤ 1 Mo ;
- ids résolus via le scan : aucun chemin n'est construit depuis la requête ;
- exception non gérée dans `stats`, `chat_store` ou `claude_local` → `500 {error}` si les en-têtes ne sont pas encore partis.

## Extension de la page (`window.CQ`)

`app.js` expose `window.CQ` avant le routage ; `chat.js` (script `defer`, après `app.js`) s'y branche.

| Membre | Rôle |
|---|---|
| `register(name, match, view)` | route : `match(parts) → ctx \| null`, `view: async (app, ctx)` ; testée avant les routes intégrées, la première qui matche gagne |
| `on(evt, fn)`, `emit(evt, payload)` | hooks synchrones ; un handler en erreur est journalisé sans bloquer les autres |
| `PART_LABEL`, `PART_SLUG`, `partKey(s)` | libellés, slugs d'URL ; `partKey` → `"core"`, `"deep"`, `"all"` ou `null` |
| `page` | dernière page rendue `{name, ctx}` |
| `h` | utilitaires : `el, api, md, mdEl, mdInline, esc, toast, store, fmt, dateFr, duration, aid, words` |

**Routes intégrées** (une page complète par URL, `CQ.page.name` entre parenthèses) :

- `/` (`index`) : accueil — quiz en cours, pas encore commencés, complétés (cours archivés exclus) ;
- `/c/<slug>` (`course`) : page du cours, quiz en billets 2 × 2 ; `/c/<slug>/thematiques[/<theme_id>]` (`themes`, ctx `{slug, theme_id}`) : maîtrise par thématique, le panneau de la thématique choisie liste ses questions. Ouvrir ou fermer un panneau change l'URL par `history.replaceState`, sans recharger ni émettre `page` (seul `CQ.page.ctx.theme_id` suit) ;
- `/q/<id>/concept`, `/q/<id>/approfondir` : une partie du quiz. Partie déjà faite → sa correction (`results`, ctx `{attempt_id}` de la tentative retenue) ; sinon le formulaire (`take`, ctx `{quiz_id, part}`). `?nouveau` force le formulaire (nouvelle tentative) ; `?retour=/c/<slug>/thematiques/<theme_id>` fait revenir sur ce panneau (toute autre valeur est ignorée). `/q/<id>`, `/q/<id>/complet` et un slug inconnu redirigent vers la prochaine partie à faire ;
- `/a/<id>` (`results`, ctx `{attempt_id}`) : une tentative quelconque, toutes parties ;
- autre chemin (`unknown`) : « Page introuvable ». `/dashboard` est redirigé par le serveur.

La barre latérale (`nav#side`) liste les cours actifs par semestre et leurs quiz ; un cours s'archive (⤓) et se restaure depuis « Archivés » (`PUT /api/prefs`).

| Événement | Payload | Émis par |
|---|---|---|
| `page` | `{name, ctx}` | routeur, après chaque rendu |
| `take:card` | `{card, q, quiz, part}` | passage, pour chaque question |
| `results:summary` | `{container, attempt, quiz}` | résultats ; `container` vide sous la bannière |
| `results:card` | `{card, q, attempt, quiz}` | résultats, pour chaque correction |
| `hint:used` | `{quiz_id, part, qid}` | `chat.js` |
| `chat:open` | `{context, prompt?}` | n'importe quelle extension (aucun émetteur intégré) ; écouté par `chat.js`. Sur la page de résultats, le bouton 💬 Discuter de chaque carte est posé directement par `chat.js` via le hook `results:card` |

**Valeur de `part`** (ctx de `take`, `take:card`, `hint:used`, `context.part` d'un chat) : partie de la **route**, pas celle de la question : `"core"` (`/q/<id>/concept`) ou `"deep"` (`/q/<id>/approfondir`). Le formulaire ne porte plus sur le quiz complet : `null` n'apparaît que dans les tentatives anciennes. `partKey` peut renvoyer `"all"`, mais `"all"` n'apparaît jamais dans `ctx` ni dans les payloads. `hint:used.part` reprend `CQ.page.ctx.part` ; la partie d'une question reste `q.part`.

**Gabarit** (`app.html`) : `.layout` = `nav#side` (barre latérale) + `main#app` (contenu), `#toast`, bouton `#chat-toggle` (toujours caché : pas d'accès général au chat dans le menu) et panneau `aside#drawer` (caché), gérés par `chat.js`, qui s'ouvre depuis les boutons 💡 Indice (formulaire) et 💬 Discuter (correction) de chaque question. Mode clair ou sombre selon `prefers-color-scheme`.

## Évolution

- **Nouveau champ optionnel** : même `schema_version`. Les lecteurs ignorent les champs inconnus.
- **Changement incompatible** : `schema_version` + 1, avec une migration dans `quizlib`.
- **Quiz avec tentatives** : on ne supprime et ne renomme jamais une question ou une option. On crée un nouveau quiz (`-v2`). `validate` vérifie cette règle.
