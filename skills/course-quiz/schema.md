# Contrat de données (schema_version 1)

Ce contrat vaut pour tout ce qui lit ou écrit les quiz : le skill, le serveur, la page web et le chat.

**Implémentation de référence** : `scripts/quizlib.py` (`validate`, `compute`, `apply_self`, `apply_review`, `apply_claude_question`, `index`, `parse_parts`, `quiz_changed`).

## Organisation : le système de fichiers comme base de données

```
~/Documents/EPFL/<Semestre>/<Cours>/quizzes/<label>/
    quiz.json                      source de vérité (questions, clé, barèmes)
    quiz.md, correction.md         rendus générés — ne pas éditer
    attempts/<YYYYMMDD-HHMMSS>.json  une tentative par fichier (suffixe -2, -3 si collision)
~/Documents/EPFL/.course-quiz/     dossier de travail du chat (chats.json, CLAUDE.md du tuteur)
```

- **Découverte des quiz** : `~/Documents/EPFL/*/quizzes/*/quiz.json` et `~/Documents/EPFL/*/*/quizzes/*/quiz.json`, à profondeur fixe. Il n'y a pas de registre central.
- **Noms réservés sous `quizzes/`** : `slides` (copie uniforme des slides du cours), `.trash` (quiz supprimés), `cheatsheet*` et `.cheatsheet-history` (cheat sheet du cours) ne sont jamais des quiz : `scan`, l'index, les statistiques et la CLI les ignorent (comparaison insensible à la casse ; tout nom commençant par `.` l'est aussi), et un label de quiz ne peut pas les prendre (`ql.check_label`, `ql.is_reserved_label`).
- **Fichiers autonomes** : chaque fichier porte ses identifiants. Une vue d'ensemble (statistiques, maîtrise) peut tout reconstruire par un scan, ou importer le scan dans SQLite si le volume l'exige.
- **Clés globales** :
  - quiz : `quiz.id` ;
  - tentative : `attempt_id` = `<quiz.id>@<horodatage>` ;
  - cours : `key` de `/api/index` (= `course.dir`, ex. `Ma1/CorpStrat`) ; slug d'URL de la page du cours (`/c/<slug>`) : `<semester>-<course.id>` en minuscules (`ma1-corpstrat`) ; `ql.course_slug` en est la seule définition (`stats` la réutilise), `ql.find_course(root, slug)` renvoie `{key, id, name, semester, dir, quizzes_dir}` en vérifiant que les chemins restent sous la racine ;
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
      "result": {"score": 2, "max": 4, "pending": 0, "rubric_by": "claude | self | empty | cap | null"}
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
- Les questions hors périmètre n'existent pas pour la tentative : réponses ignorées à la création, entrées `grading` supprimées, aucune couche `self` ou `claude` acceptée.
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

**Totaux** : les portions en attente comptent 0 dans `score`, et `pending_points` les signale.

**Réponse donnée** (`is_answered`, identique à `isAnswered` d'`app.js`) : `single` → `choice` ; `multi` → `choices` non vide ; `tf` → `value` booléen ; `numeric` → `raw` non vide ; `open` → `text` non vide après `strip`.

**Statut :**

- `reviewed` : une couche `claude` ou un `claude_review` existe ;
- `self_graded` : plus aucun point en attente ;
- `submitted` : sinon.

## Slides du cours (`quizzes/slides/`)

Dans la correction, la ligne « Reread » d'une question est cliquable : un clic ouvre, devant le quiz, les pages de slides où se trouve l'information. Les quiz sont faits à partir des notes Obsidian ; les slides, elles, ne sont pas au même endroit d'un cours à l'autre. Chaque cours a donc une **bibliothèque uniforme** : des **copies** des PDF, sous un nom régulier, avec un manifest.

```
<cours>/quizzes/slides/
    manifest.json                  inventaire des decks (écrit par `quiz.py slides add`, ou à la main)
    W02-industry.pdf               copies : `W<semaine>[<lettre>]-<slug>.pdf` (`slides add` : pas de lettre pour le premier PDF d'une semaine, `b`, `c`… pour les suivants ; `--name W03a-…` pour choisir)
```

**Implémentation de référence** : `scripts/slides.py` (module d'API chargé par `serve.py`, et bibliothèque de `quiz.py slides …`). Les PDF originaux ne sont jamais déplacés ni modifiés ; ni le contenu de la bibliothèque ni son manifest ne sont lus à travers un lien symbolique qui sortirait de la racine.

### `manifest.json` (version 1)

```json
{"version": 1,
 "course": {"id": "ml", "dir": "Ma1/ML", "note": "Ma1/ML/Notes.md"},
 "generated_at": "2026-12-21T13:31:06+01:00",
 "decks": [{"id": "w01c-loss-functions", "file": "W01c-loss-functions.pdf", "title": "Lecture 1c — Loss Functions",
            "kind": "slides", "weeks": [1], "pages": 16, "page_offset": 0, "page_prefix": "loss",
            "headings": ["Convexity"], "source": "Ma1/ML/ML_course/lectures/01/lecture01c.pdf", "sha256": "…"}],
 "missing": [{"week": 4, "reason": "…"}]}
```

| Champ d'un deck | Règle |
|---|---|
| `id` | `^[a-z0-9][a-z0-9-]{0,60}$`, unique dans le manifest (le premier l'emporte) ; **obligatoire** |
| `file` | nom d'un PDF directement sous `quizzes/slides/` (`^[A-Za-z0-9._-]+\.pdf$`, ni `/`, ni `.` initial) ; **obligatoire** |
| `weeks` | liste d'entiers ≥ 1 : semaines que couvre le deck (une semaine peut avoir plusieurs decks, un deck plusieurs semaines) ; **obligatoire** |
| `pages` | nombre de pages du PDF (entier ≥ 1) ; **obligatoire** : sert à borner les plages |
| `kind` | `slides` (défaut), `reader` (polycopié) ou `notes` |
| `title` | titre affiché (défaut : `id`) |
| `page_offset` | entier : page PDF = page citée dans la note + `page_offset` (défaut 0) ; la note cite parfois le numéro imprimé, le PDF compte depuis la couverture |
| `page_prefix` | étiquette qui désigne ce deck dans les citations de la note (`loss p11–13` : cours ML, plusieurs PDF dont la numérotation recommence) |
| `headings` | titres (de la note) traités dans ce deck : départagent deux decks d'une même semaine |
| `source`, `sha256`, `verified`… | traçabilité (chemin d'origine, empreinte de la copie) ; ignorés par la page, conservés tels quels à la réécriture |
| `missing` (racine) | `[{week, reason}]` : semaines sans slides ; retiré par `slides add` dès qu'un deck couvre la semaine |

Un champ **obligatoire** invalide écarte le deck ; un champ facultatif invalide est ignoré. Dans les deux cas le problème est remonté dans `problems` de la réponse de l'API, sans faire échouer le reste. Manifest absent → `reason: "no_manifest"` ; illisible, lien symbolique qui sort du dossier `slides/` (comme pour un PDF), ou pas un objet de `version` 1 → `reason: "invalid_manifest"` ; un deck dont le PDF manque ou sort du dossier est écarté avec un problème.

### Relier une question à des pages

Le champ `source_ref` d'une question (`{heading: str | [str], pages}`, voir « Question ») porte la citation ; aucun champ n'est ajouté à la question. Le serveur la résout à la demande, sans rien écrire :

1. **Semaine** : chaque `heading` (chemin « A › B », `⁄` lu comme `/`) est cherché dans la note du vault ; sa **position** dans la note donne la semaine (un titre qui existe dans plusieurs semaines : celles du quiz si possible). Sans titre retrouvé : les semaines du quiz (`scope.weeks`). Sans semaine du tout et avec des pages citées : les decks assez longs (`guess: true`).
2. **Deck** : ceux dont `weeks` contient cette semaine. S'il y en a plusieurs :
   - un **préfixe explicite** désigne le deck qui le porte (`loss p11–13`) ;
   - une **page sans préfixe est une page d'un deck sans `page_prefix`** dès qu'un tel deck est candidat : c'est la règle, pas un départage. En ML (semaine 2 sans préfixe, semaines 1, 3, 4 avec), `p10–14; loss p11–13` et `loss p11–13; p10–14` donnent le même résultat — le deck de la semaine 2 et le deck `loss` —, quels que soient les `headings` des decks ; un `;` remet le préfixe à zéro (le préfixe précédent ne sert que si aucun deck candidat n'en est dépourvu) ; des pages au-delà de ce deck sont écartées (`dropped`), jamais données à un deck à préfixe. Entre les decks restants : les plages qui tiennent dans le deck, puis les `headings` du deck, puis le préfixe précédent ;
   - quand les **titres cités vivent dans des decks différents** (deux chapitres d'une même semaine, deux semaines) et que les pages n'ont pas de préfixe, rien ne dit où va chaque page : ces decks sont tous proposés (`ambiguous: true`) au lieu d'en choisir un seul en silence ;
   - un ex æquo reste ambigu : l'interface propose un sélecteur de deck.
3. **Pages** : `pages` est lu par `parse_pages` (`p3–5, p9`, `pp. 6-8`, `slides 4–6`, `loss p5, p11–14; p31–35` : un `;` ou un retour à la ligne sépare des groupes, un préfixe vaut jusqu'à la fin de son groupe) ; chaque plage est décalée de `page_offset` et bornée à `[1, pages]`. Une plage entièrement hors du deck est écartée (`dropped`). Les mêmes règles sont écrites en JS (`parsePages` de `assets/slides.js`) ; `tests/test_slides.py` vérifie que les deux implémentations donnent les mêmes résultats, y compris sur des chaînes hostiles tirées au sort (seuls les chiffres ASCII `0-9` font un numéro de page : `p３` est illisible des deux côtés ; les espaces sont ceux de JS — espace insécable et fine comprises —, `K` kelvin et `ſ` ne valent pas `k` ni `s`).

**`source.slides`** (`quiz.json`, facultatif) : `quiz.py skeleton` y écrit la liste des `id` de decks de la bibliothèque qui couvrent les semaines du quiz (information seulement ; la résolution ci-dessus ne s'y fie pas, elle relit le manifest). `quiz.py validate` ajoute des **avertissements** (jamais d'erreur, et seulement si la bibliothèque existe) pour une page citée au-delà de la fin du deck résolu.

### Routes (`GET` seulement, via `API_MODULE_ROUTES["slides"]`)

| Route | Réponse |
|---|---|
| `/api/quizzes/<id>/slides` | `{available, decks, questions, reason?, message?, problems?}` (ci-dessous) ; 404 quiz inconnu |
| `/api/quizzes/<id>/slides/<deck>.pdf` | le PDF (`application/pdf`, `Content-Disposition: inline`, `Range` : 200 / 206 / 416) ; `<deck>` = un `id` du manifest, jamais un chemin ; 404 deck inconnu ou fichier absent ; 413 au-delà de 250 Mo |
| `/api/quizzes/<id>/slides/<deck>/pages/<n>.png[?dpi=N]` | la page PDF `n` (1-indexée) en PNG ; `dpi` borné à `[60, 200]` (défaut 110, non entier → 400) : l'image fait `dpi × 40/3` pixels de large (1467 px à 110, quelle que soit la taille de la page) ; 404 page hors de `[1, pages]` ; 503 `pdftoppm` absent ; 504 rendu > 30 s ; 500 rendu en échec |

Chaque deck de la réponse de `/slides` porte `rev` (12 hexadécimaux dérivés de la date de modification et de la taille du PDF) : la page l'ajoute aux URL des pages (`…/pages/<n>.png?dpi=110&v=<rev>`), si bien qu'un deck remplacé (`slides add --force`) ne montre pas les pages que le navigateur garde une heure (`Cache-Control: private, max-age=3600`). Un PDF illisible donne un 500 au message constant (« could not read the PDF », jamais le chemin du système) ; une requête `Range` ne lit que sa plage.

Les rendus passent par `pdftoppm` (arguments en liste, jamais de shell ; 3 rendus au plus à la fois) et sont mis en cache dans `<racine>/.course-quiz/slides-cache/<sha256 du PDF>/<n>-<dpi>.png` (écriture atomique ; élagué au-delà de `$QUIZ_SLIDES_CACHE_MB`, 1000 par défaut, les plus anciens d'abord). Le cache est hors des cours : il ne contient que des images reconstructibles.

**Réponse de `/slides`** :

```json
{"available": true,
 "decks": [{"id": "w02-industry", "title": "…", "kind": "reader", "pages": 24, "weeks": [2], "page_offset": 1, "page_prefix": "loss"}],
 "questions": {"A1": {"decks": ["w02-industry"], "ranges": [[4, 5]], "cited": [[3, 4]], "label": "p3–4",
                      "groups": [{"decks": ["w02-industry"], "ranges": [[4, 5]], "cited": [[3, 4]], "label": "p3–4",
                                  "prefix": null, "dropped": []}],
                      "ambiguous": false, "weeks": [2], "dropped": []}}}
```

- `decks` : les decks utiles à ce quiz (ceux qu'une question utilise, plus ceux de ses semaines) ; `page_prefix` n'est présent que s'il existe.
- `questions` : une entrée par question qui a un `source_ref` (titre ou pages). `ranges` = plages **de pages PDF** (`[a, b]` inclusifs, fusionnées, dans l'ordre), `cited` = les mêmes plages **telles que la note les cite**, `label` = `cited` mis en forme (`p3–4`, `loss p11–13`), `ambiguous`, `weeks`, `dropped` (citations écartées). `decks`, `ranges`, `cited` et `label` du dessus décrivent le **premier groupe** ; `groups` liste tous les groupes (un par deck, ou par ensemble de decks ex æquo ; plusieurs groupes quand la citation mêle des préfixes, comme `loss p5; p31–35`). Champs optionnels : `reason` (`no_deck`, `no_pages`, `out_of_range`) et `guess`.
- `available: false` (avec `reason: "no_deck"` et `message`) : aucun deck pour les semaines du quiz ; `reason: "no_manifest"` ou `"invalid_manifest"` (avec `message`) : bibliothèque absente ou illisible. La page garde alors le texte « Reread » sans lien actif.
- Robustesse : `GET /slides` répond toujours 200 (jamais 500) quel que soit le `quiz.json` (`questions` qui n'est pas une liste, `source` qui n'est pas un objet, `note` qui n'est pas un texte… : les champs inutilisables sont ignorés). La note du vault n'est lue que si c'est un **fichier ordinaire de 5 Mo au plus** (la plus grosse note réelle fait 140 Ko) : `source.note` peut être un chemin absolu quelconque, et un périphérique (`/dev/zero`) ou un tube nommé ferait lire sans fin ou bloquerait le serveur ; sinon la note est ignorée et les semaines viennent du quiz. Sans dossier `quizzes/slides/`, aucun fichier n'est lu (`no_manifest` tout de suite).

### Page (`assets/slides.js`, `assets/slides.css`)

`slides.js` s'accroche à `results:card` : il remplace le texte `.src .reread` de la carte par une pastille cliquable par groupe de pages (`Reread: Titre › sous-titre · p3–7` : le titre est celui de la note, en entier — la mise en page l'ellipse seulement s'il dépasse la largeur de la carte, l'infobulle le donne entier — et n'est écrit que sur la première pastille ; une question qui ne cite que des pages, sans titre, a aussi sa ligne « Reread: p3–7 »), pointillée quand **ses propres** pages ne sont dans aucun deck (`loss p40` hors du deck `loss` reste pointillée même si `p6–8` est dans le sien), en n'appelant `/slides` qu'une fois par quiz et par page (cache de 5 minutes ; une erreur n'est pas mise en cache). Une pastille ouvre `CQ.ui.modal` : titre du deck (liste si ambigu), un onglet par plage, zoom `−` `+` `Fit` (touches `+`, `-`, `0`), « Page N / M », lien « Open PDF at page N » (`….pdf?v=<rev>#page=N` : la `rev` du deck, comme pour les pages en PNG, évite le PDF que le navigateur garde 5 minutes après un `slides add --force`), pages chargées à la demande (celles d'un onglet quitté sont abandonnées, aucune image ne reste en mémoire après la fermeture), boutons « Show previous / next page » pour déborder de la plage citée.

| API (`window.CQ.slides`) | Rôle |
|---|---|
| `open({quiz, question, range?, prefix?, explain?})` | ouvre la fenêtre ; `range` = `[a, b]` tel que cité dans la note et `prefix` = son préfixe de deck (`null` = aucun) : l'onglet du même groupe qui contient `range` s'ouvre en premier (les numéros de page recommencent à chaque deck en ML). Rend la modale `CQ.ui.modal`, ou **`false`** (directement ou dans une `Promise`) quand il n'y a rien à montrer — pas de bibliothèque, aucun deck, pages hors du deck — : l'appelant, comme « To review » de `navigator.js`, défile alors jusqu'à la carte. `explain: true` (clic sur une pastille) ouvre toujours une fenêtre qui dit pourquoi |
| `canOpen(quiz)` | `true` si `/slides` a répondu `available` |
| `load(quiz)` | `Promise` de la réponse de `/slides` (en cache) |
| `chipsFor(question)` | pastilles `{label, head, pages, title, prefix, ranges, clickable}` de la question ; `head` = les titres de la note, non raccourcis (`A; B`) |
| `chipAvailable(chip, qi, decks)` | la pastille mène-t-elle à des pages ? (jugée sur son groupe de pages, pas sur celui de tête de la question) |

Les pages sont chargées par `fetch` (une seule requête par page, dont la réponse sert l'image et, en cas d'échec, le message d'erreur du serveur ; Retry la relance) ; une page hors de la plage citée n'est estompée qu'une fois chargée.

La classe `reread` (`<span class="reread">`) est le seul point de contact avec `app.js` : `slides.js` la remplace, sans elle la carte reste identique.

### Ligne de commande (`quiz.py slides …`)

| Commande | Rôle |
|---|---|
| `slides scan <cours>` | PDF candidats du dossier du cours (hors `quizzes/`, dossiers cachés et liens symboliques), avec la semaine devinée et « déjà dans la bibliothèque » |
| `slides list <cours>` | decks du manifest et semaines sans slides ; avertit des problèmes |
| `slides add <cours> <pdf> --week N [--week M] [--kind] [--title] [--headings …] [--offset] [--prefix] [--name] [--force]` | copie le PDF sous `quizzes/slides/`, vérifie la copie (`sha256`), met à jour le manifest (atomique) ; refuse un PDF déjà présent |
| `slides resolve <quiz.json> [--question ID] [--json]` | pages résolues pour chaque question du quiz (diagnostic) |
| `locate <cours>` | ajoute la ligne « slides : » (decks, semaines sans slides) |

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
| `/q/<id>/<partie>` | coquille ; `<partie>` ∈ `concept`, `deep`, `deep-dive`, `approfondir`, `core`, `complet`, `tout`, `all` (sinon 404) |
| `/c/<slug>`, `/c/<slug>/themes`, `/c/<slug>/themes/<theme_id>` (ancien `thematiques` accepté), `/c/<slug>/cheatsheet` | coquille (page de cours : quiz, thématiques, panneau d'une thématique, cheat sheet) ; chaque segment `^[A-Za-z0-9_.:-]{1,120}$`, sinon 404 |
| `/dashboard`, `/dashboard/<cours>[/<s2>[/<s3>]]` | ancien tableau de bord, retiré : `302 Location: /` (sans segment) ou `/c/<cours>` ; segments invalides ou plus de 3 → 404 |
| `/assets/<nom>.js` | `text/javascript` : tout fichier de `assets/` dont le nom suit `^[a-z0-9_-]+\.(js\|css)$` (`app`, `chat`, `ui`, `navigator`, `slides`, `cheatsheet`) ; 404 si absent ou hors du dossier ; 404 aussi avec un `/` final (`/assets/ui.js/`) |
| `/assets/<nom>.css` | `text/css` ; mêmes règles |
| `/vendor/katex/…` | KaTeX local, sinon redirection vers le CDN |

La query string ne compte pas pour le routage de la coquille : `/q/<id>/concept?retake`, `/q/<id>/deep?from=/c/<slug>/themes/<theme_id>` servent `app.html`.

### Quiz et tentatives

| Route | Réponse |
|---|---|
| `GET /api/ping` | `{app: "course-quiz", schema, root, api: 4, features: ["parts", "themes", "stats", "chat", "autograde", "prefs", "slides", "cheatsheet", "trash"], user}` ; `user` = prénom d'affichage local : `$QUIZ_USER_NAME`, sinon 1er mot du champ GECOS, sinon login avec majuscule initiale ; `null` si rien ; `broken_modules` : `{nom: message}`, présent seulement si un module d'API n'importe pas (voir ci-dessous) |
| `GET /api/prefs` | `{archived: [slug, …]}` : préférences de l'interface, lues dans `<root>/.course-quiz/prefs.json` (`scripts/prefs.py`) ; fichier absent ou illisible → `{archived: []}` ; entrées invalides ignorées |
| `PUT /api/prefs` | corps `{archived: [slug, …]}` → `200 {archived}` (liste dédoublonnée dans l'ordre) ; chaque slug `^[A-Za-z0-9_.:-]{1,120}$`, au plus 500, sinon 400 ; écriture atomique sous verrou, champs inconnus du fichier conservés ; mêmes garanties que les autres écritures (Host, Origin, 415, 413) |
| `GET /api/index` | `{schema_version, root, generated_at, courses: [{key, id, name, semester, quizzes: [Q]}]}` |
| `GET /api/quizzes/<id>` | vue élève : sans `answer`, `explanation`, `option_feedback`, `source_ref`, `concepts`, `skill`, `theme` (par question), `coverage`, `errata` ; avec `themes: [{id, label}]`, `keywords`, `part_summary`, `estimated_minutes`, `max_points` ; 422 si quiz invalide |
| `POST /api/quizzes/<id>/attempts` | corps `{started_at, quiz_revision?, answers, parts? \| part?, hints?}` → `201 {attempt_id, status, totals, parts, autograde?}` ; `parts` absent = les deux ; partie inconnue → 400 ; `autograde` présent si la correction automatique a été lancée |
| `GET /api/attempts/<attempt_id>` | `{attempt, quiz (complet, + estimated_minutes, part_summary), quiz_changed, note_status, autograde}` ; `attempt` recalculé par `compute` à la volée (fichier non réécrit) ; `autograde` : état de la correction automatique, `null` si aucune depuis le démarrage du serveur |
| `PATCH /api/attempts/<attempt_id>/self` | corps `{grades: {qid: {criteria: [...] \| null}}}` → `{attempt}` ; qid hors périmètre → 400 (ancienne auto-correction, plus utilisée par la page) |
| `POST /api/attempts/<attempt_id>/review` | corps `{}` → `202 {autograde}` : (re)lance la correction automatique des réponses rédigées pas encore notées ; 404 tentative inconnue ; 409 correction déjà en file ou en cours, ou review complète déjà là (`claude_review`) ; 422 plus aucune réponse rédigée à noter |
| `GET /api/stats` | `{schema_version: 1, generated_at, levels: {maitrise: 80, en_cours: 50}, kpis, semesters: [...], errors: [{path, error}]}` (`scripts/stats.py`, `build(root)`) ; `errors` liste les quiz ou tentatives illisibles, ignorés sans faire échouer le calcul |
| | **Thème** d'un cours (`semesters[].courses[].themes[]`) : `{id, label, keywords, mastery, quizzes, concepts, questions}` ; `questions` = TOUTES les questions du cours rattachées au thème, répondues ou non, dans l'ordre du cours (ordre de `courses[].quizzes`, puis ordre du quiz) : `{quiz_id, question_id, part, type, prompt, max_points, score, pending, correct, attempt_id}` ; `prompt` = Markdown complet ; `score`, `pending`, `correct` (`true`/`false`, `null` si en attente) et `attempt_id` viennent de la tentative retenue de la partie, `null` si la question n'y figure pas. Thème synthétique `_autres` (« Autres ») pour les questions sans thématique déclarée |

**Quiz `Q` de l'index** : `{id, dir, title, language, scope, created_at, revision, questions, max_points, minutes, note_status, concepts, themes: [{id, label}], keywords, part_summary, error, attempts: [A]}`.

**Tentative `A` de l'index** : `{attempt_id, submitted_at, duration_s, status, score, max, percent, pending_points, by_part, quiz_revision, parts, answered, answered_by_part, hints}` ; `answered` = questions du périmètre répondues, `answered_by_part` = `{partie: n}` pour chaque partie du périmètre, `hints` = total des indices. Les tentatives sont listées dans l'ordre chronologique (horodatage du fichier, puis suffixe de collision `-2`, `-3`…).

**`part_summary`** : `{core: {questions, points, minutes}, deep: {questions, points, minutes}}`.

### Correction automatique (`scripts/autograde.py`)

À la soumission (`POST /api/quizzes/<id>/attempts`), si `QUIZ_AUTOGRADE` ne vaut pas `0` et que la tentative a au moins une réponse à noter, le serveur fait corriger les réponses rédigées par la CLI `claude` locale.

**Réponse à noter** : question à barème (`open`, ou `tf` avec justification) du périmètre, texte non vide, pas un `tf` au verdict faux (plafond), et **pas encore notée** (pas de `claude.criteria`) : une relance ne corrige que ce qui reste.

**État `autograde`** (en mémoire, perdu au redémarrage du serveur) :

```json
{"state": "queued | running | done | failed", "started_at": "…", "finished_at": "… | null",
 "error": "message en français | null", "note": "remarque | null", "model": "sonnet", "cost_usd": 0.05, "tries": 1,
 "total": 3, "graded": ["B2", "B4"], "current": "B5 | null"}
```

- `queued` : en attente d'un créneau (au plus `QUIZ_GRADE_MAX_PROCS` corrections simultanées, défaut 2) ;
- `running` : `total` = questions à noter au départ, `graded` = questions déjà notées et écrites (ordre d'arrivée), `current` = question que Claude est en train d'écrire (`null` entre deux) ;
- `done` : toutes notées ; `note` non nul si une review complète (« corrige mon quiz » / « grade my quiz ») est arrivée entre-temps ;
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

`CRITERES: aucun` = aucun critère. Texte hors blocs ignoré ; marqueurs tolérés avec `**` ou `` ` `` autour ; ids de critères sans tenir compte de la casse. Chaque bloc complet et valide (qid demandé, critères du barème, feedback non vide) est écrit **aussitôt** par `apply_claude_question`, sous le verrou, après relecture du fichier. CLI sans deltas : le texte de `result` est lu à la fin.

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
- `POST`, `PUT`, `PATCH` et `DELETE` : en-tête `Origin` absent, ou exactement `http://127.0.0.1:<port>` / `http://localhost:<port>` (sinon `403 {"error": "Origin non autorisée"}`) ;
- écritures en `application/json` seulement (sinon 415), corps ≤ 1 Mo ;
- ids résolus via le scan : aucun chemin n'est construit depuis la requête ;
- exception non gérée dans `stats`, `chat_store` ou `claude_local` → `500 {error}` si les en-têtes ne sont pas encore partis.

### Modules d'API (`API_MODULES`) et primitives du serveur

Les fonctionnalités `slides` et `cheatsheet` vivent dans `scripts/<nom>.py` (`API_MODULES = ("slides", "cheatsheet")`), importés à la demande : un module absent n'existe pas (`404`), un module cassé (import raté : erreur de syntaxe, dépendance manquante ; protocole non respecté ; `matches()` qui lève) est mis de côté sans empêcher les autres : `/api/ping`, les routes intégrées et l'autre module répondent normalement, la panne est écrite dans le journal (et, pour un import ou un protocole en défaut, dans `/api/ping` sous `broken_modules` ; une exception de `matches()` n'est que journalisée), et seules les routes que ce module déclare dans `API_MODULE_ROUTES` (`serve.py` : `slides` → `quizzes/*/slides…`, `cheatsheet` → `courses/*/cheatsheet…`, `*` = un segment quelconque) répondent `500 {error}`. Un module qui change de routes met `API_MODULE_ROUTES` à jour. Aucun cache négatif pour un module absent : ajouter le fichier suffit, sans redémarrer ; un module cassé n'est ré-importé que lorsque son fichier change (le corriger suffit ; après l'installation d'une dépendance manquante, toucher le fichier).

| Élément | Contrat |
|---|---|
| `matches(method, parts)` | `True` si le module traite la requête ; `parts` = segments du chemin **après** `api` (`/api/quizzes/<id>/slides/<deck>.pdf` → `["quizzes", "<id>", "slides", "<deck>.pdf"]`) |
| `handle(h, method, parts)` | répond par `h.send(status, obj)`, `h.send_bytes(status, body, ctype, headers=None)` ou `h.send_ranged(body, ctype, headers=None)` (200, 206 `Content-Range`, 416 ; `Accept-Ranges: bytes`) ; `h.read_json()` lit le corps (objet JSON, ou `None` après avoir répondu l'erreur 400 / 413 / 415) |
| `BODY_REQUIRED` (facultatif) | booléen ou `callable(method, parts)` ; défaut : vrai pour POST / PUT / PATCH, faux pour DELETE. Un corps requis ou non vide qui n'est pas `application/json` → 415 ; `Content-Length` > 1 Mo ou invalide → 413 ; un POST sans corps (ex. `/stop` du chat) doit donc envoyer `{}` |
| Garde-fous communs | `Host` (403), `Origin` pour POST / PUT / PATCH / DELETE (403), segment suspect (non imprimable, `/`, `\`, `.`, `..`) → 404, import ou `matches` qui lève → 500 sur les seules routes de `API_MODULE_ROUTES` du module fautif |
| `send(…, headers)` | les en-têtes passés remplacent `Cache-Control` et `X-Content-Type-Options` par défaut |
| `parse_range(header, size)` | `(début, fin)` inclusifs, `None` (pas de plage) ou `"unsatisfiable"` |
| `DELETE` | `/api/prefs`, `ping`, `index`, `stats` → 405 ; hors modules, tout autre `/api/…` → 404 ; hors `/api/` → 405 |

## Points d'accroche de l'interface (fondation)

Posés par `app.js` et `ui.js` sans fonctionnalité visible ; les modules `navigator.js`, `slides.js`, `cheatsheet.js` (scripts après `app.js` et `chat.js`) s'y branchent. Ordre des CSS : katex, style, chat, ui, navigator, slides, cheatsheet (les derniers l'emportent à spécificité égale).

**Événements** (`CQ.on` / `CQ.emit`) :

| Événement | Payload | Émis |
|---|---|---|
| `take:update` | `{quiz, part, questions, answered: Set<qid>, draft}` | à l'affichage du formulaire, puis à chaque réponse enregistrée (donc à chaque frappe) ; `questions` = celles de la partie ; `draft` = réponses en cours |
| `results:update` | `{attempt, quiz, questions, job}` | après l'affichage de la correction, après chaque carte rafraîchie, à chaque relevé de la correction par Claude (`job` = état `autograde`, `null` si aucun) et au lancement d'une correction |

**Gabarit des pages quiz et correction** : `.page.take.has-qnav` ou `.page.attempt.has-qnav` > `div.qlayout` > `div.qmain` (le contenu habituel) + `aside#qnav.qnav[aria-label="Quiz navigation"]` (vide). Colonne vide : aucune différence visuelle. `.qlayout:has(> .qnav:not(:empty))` passe en grille (`1fr` + 232 px, page de 1260 px max) ; sous 1100 px et tiroir de chat ouvert, la colonne revient à une seule colonne et `.qnav` est masquée (`navigator.css` peut le surcharger). Les billets `.tk` (page du cours) et les `.qitem` (barre latérale) portent `data-quiz-id`.

**`CQ.nav`** : `get()` (index chargé ou `null`), `courseUrl(slug)`, `themesUrl(slug, themeId?)`, `quizUrl(id)`, `partUrl(id, part, {retake})`, `cheatsheetUrl(slug)`, `findCourse(slug)`, `courseOfQuiz(quizId)` (`[cours, quiz]` ou `null`), `setCur({slug, quiz_id})` (cours et quiz actifs de la barre latérale), `reload()` (recharge l'index), `reroute()` (relance le routeur). Une route `CQ.register` peut renvoyer `cur` dans son `ctx` : le routeur appelle `setCur(ctx.cur)`. **`CQ.h`** gagne `partUrl, courseUrl, ptsLabel, shortTitle, rubricOf, isAnswered`. Sans module `cheatsheet.js`, `/c/<slug>/cheatsheet` affiche un message à la place de « Page not found ».

**`CQ.ui`** (`ui.js`, IIFE : aucun nom global en plus de `CQ.ui`) : `menu(x, y, items, {label, onClose})` (items `{label, hint?, danger?, disabled?, separator?, onSelect}` ; ↓ ↑ Début Fin Entrée Espace Échap, clic extérieur, défilement et redimensionnement ferment ; aucun item actif à l'ouverture), `closeMenu()`, `modal({title, body, actions, wide, onClose})` → `{el, dialog, close(), setBody()}` (actions `{label, primary?, danger?, autofocus?, disabled?, keepOpen?, onClick(modal)}`, `onClick` peut être asynchrone et rejeter ; `onClose(raison)` avec `"escape"`, `"overlay"`, `"action"` ou `"api"` ; piège à focus, focus rendu à l'élément précédent ; au-dessus du tiroir de chat), `confirm({title, body, confirmLabel, cancelLabel, danger})` → `Promise<boolean>`, `copy(text)`, `contextMenu.register(fn)` → fonction de retrait. Règle du clic droit (un seul écouteur `contextmenu` global) : menu natif dans `input`, `textarea`, `select` et `contenteditable` ; sinon `fn({event, target, selection, selectionRange})` de chaque fournisseur renvoie des items (ou `null`) ; le menu s'ouvre si des items existent et (sélection non vide ou un item `force: true`) ; « Copy » est ajouté quand il y a une sélection. Z-index : menu 70, fond de modale 60, `.toast` 80. `ui.css` fournit `.btn.danger`.

**Bac à sable** : `python3 tests/sandbox.py` copie les dossiers `quizzes/` d'une source (`--seed`, défaut `~/Documents/EPFL`, jamais modifiée ; fichiers > 5 Mo exclus sauf `--with-slides`), lance `serve.py` sur le port 8790 (`--port N | auto | 0`) avec `tests/fake_claude.py` à la place de `claude` (`--env FAKE_CLAUDE_GRADE=…` pour le scénario), vérifie `/api/ping` (version et racine) et imprime `{"url", "root", "pid", "port"}` ; `--stop <pid|racine>` arrête et supprime. Refuse les ports 8765–8774 (serveur réel).

## Extension de la page (`window.CQ`)

`app.js` expose `window.CQ` avant le routage ; `chat.js` (script `defer`, après `app.js`) s'y branche.

| Membre | Rôle |
|---|---|
| `register(name, match, view)` | route : `match(parts) → ctx \| null`, `view: async (app, ctx)` ; testée avant les routes intégrées, la première qui matche gagne |
| `on(evt, fn)`, `emit(evt, payload)` | hooks synchrones ; un handler en erreur est journalisé sans bloquer les autres |
| `PART_LABEL`, `PART_SLUG`, `partKey(s)` | libellés, slugs d'URL ; `partKey` → `"core"`, `"deep"`, `"all"` ou `null` |
| `page` | dernière page rendue `{name, ctx}` |
| `h` | utilitaires : `el, api, md, mdEl, mdInline, esc, toast, store, fmt, dateFr, duration, aid, words, partUrl, courseUrl, ptsLabel, shortTitle, rubricOf, isAnswered` |
| `nav`, `ui` | navigation (cours, quiz, URLs) et composants (menu, modale, clic droit) : voir « Points d'accroche de l'interface » |

**Routes intégrées** (une page complète par URL, `CQ.page.name` entre parenthèses) :

- `/` (`index`) : accueil — quiz en cours, pas encore commencés, complétés (cours archivés exclus) ;
- `/c/<slug>` (`course`) : page du cours, quiz en billets 2 × 2 ; `/c/<slug>/themes[/<theme_id>]` (`themes`, ctx `{slug, theme_id}` ; ancien `/thematiques` accepté) : maîtrise par thématique, le panneau de la thématique choisie liste ses questions. Ouvrir ou fermer un panneau change l'URL par `history.replaceState`, sans recharger ni émettre `page` (seul `CQ.page.ctx.theme_id` suit) ;
- `/q/<id>/concept`, `/q/<id>/deep` (ancien `/approfondir` accepté) : une partie du quiz. Partie déjà faite → sa correction (`results`, ctx `{attempt_id}` de la tentative retenue) ; sinon le formulaire (`take`, ctx `{quiz_id, part}`). `?retake` (ancien `?nouveau`) force le formulaire (nouvelle tentative) ; `?from=/c/<slug>/themes/<theme_id>` (ancien `?retour=`) fait revenir sur ce panneau (toute autre valeur est ignorée). `/q/<id>`, `/q/<id>/complet` et un slug inconnu redirigent vers la prochaine partie à faire ;
- `/a/<id>` (`results`, ctx `{attempt_id}`) : une tentative quelconque, toutes parties ;
- autre chemin (`unknown`) : « Page not found ». `/dashboard` est redirigé par le serveur.

La barre latérale (`nav#side`) liste les cours actifs par semestre et leurs quiz ; un clic sur le nom d'un cours replie tous les autres et ouvre celui-ci, la flèche ▸ ouvre ou ferme un seul cours sans changer de page ; le cours affiché est toujours déplié à l'arrivée sur une de ses pages (un repli ▸ vaut jusqu'à la navigation suivante) ; un cours s'archive (⤓) et se restaure depuis « Archived » (`PUT /api/prefs`).

Toute l'interface est en anglais (libellés, nombres `66.7%`, dates `en-GB`) ; la partie `deep` s'y affiche « Deep dive ». `ql.PART_LABELS` (fichiers `.md`, profil) garde « Approfondir ».

| Événement | Payload | Émis par |
|---|---|---|
| `page` | `{name, ctx}` | routeur, après chaque rendu |
| `take:card` | `{card, q, quiz, part}` | passage, pour chaque question |
| `results:summary` | `{container, attempt, quiz}` | résultats ; `container` vide sous la bannière |
| `results:card` | `{card, q, attempt, quiz}` | résultats, pour chaque correction |
| `take:update`, `results:update` | voir « Points d'accroche de l'interface » | passage, résultats |
| `hint:used` | `{quiz_id, part, qid}` | `chat.js` |
| `chat:open` | `{context, prompt?}` | n'importe quelle extension (aucun émetteur intégré) ; écouté par `chat.js`. Sur la page de résultats, le bouton 💬 Discuss de chaque carte est posé directement par `chat.js` via le hook `results:card` |

**Valeur de `part`** (ctx de `take`, `take:card`, `hint:used`, `context.part` d'un chat) : partie de la **route**, pas celle de la question : `"core"` (`/q/<id>/concept`) ou `"deep"` (`/q/<id>/deep`). Le formulaire ne porte plus sur le quiz complet : `null` n'apparaît que dans les tentatives anciennes. `partKey` peut renvoyer `"all"`, mais `"all"` n'apparaît jamais dans `ctx` ni dans les payloads. `hint:used.part` reprend `CQ.page.ctx.part` ; la partie d'une question reste `q.part`.

**Gabarit** (`app.html`) : `.layout` = `nav#side` (barre latérale) + `main#app` (contenu), `#toast`, bouton `#chat-toggle` (toujours caché : pas d'accès général au chat dans le menu) et panneau `aside#drawer` (caché), gérés par `chat.js`, qui s'ouvre depuis les boutons 💡 Hint (formulaire) et 💬 Discuss (correction) de chaque question. Mode clair ou sombre selon `prefers-color-scheme`.

## Évolution

- **Nouveau champ optionnel** : même `schema_version`. Les lecteurs ignorent les champs inconnus.
- **Changement incompatible** : `schema_version` + 1, avec une migration dans `quizlib`.
- **Quiz avec tentatives** : on ne supprime et ne renomme jamais une question ou une option. On crée un nouveau quiz (`-v2`). `validate` vérifie cette règle.
