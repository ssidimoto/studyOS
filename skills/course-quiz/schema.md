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
| `content_style` | int, optionnel | `2` : format des nouveaux quiz (écrit par `skeleton`) — l'`explanation` des questions à barème est la correction complète, la réponse modèle n'est plus montrée à l'étudiant, aucune question ne renvoie à une slide ou à une figure ; **absent** (ou `1`) : ancien format, inchangé. Autre valeur (`"2"`, `3`…) : avertissement, quiz traité comme ancien, et erreur seulement avec `quiz.py validate`. Voir « Format de contenu » |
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

### Format de contenu (`content_style`) et lint de génération

`quiz.content_style == 2` marque un quiz généré avec les règles de `question-design.md` §9 (figures, graphiques et slides) et §10 (explication complète). Seul un quiz **nouveau** porte ce drapeau ; un ancien quiz n'est jamais migré en masse.

| Surface | `content_style: 2` | absent ou `1` |
|---|---|---|
| `explanation` d'un `open` / `tf` justifié | correction **autonome** : reprend, dans l'ordre du barème, chaque critère et chaque point de `model_answer`, sans répétition | explication distincte de la réponse modèle |
| `answer.model_answer` | **obligatoire** (lue par le correcteur IA, `autograde.py` et la correction manuelle ; `quiz.py grade` et le serveur ne la lisent pas pour noter) mais **jamais affichée** à l'étudiant : ni dans `correction.md` (`render.py`, le barème reste), ni dans la page de correction (contrat côté page : `resultCard` masque le tiroir « Model answer » quand `quiz.content_style === 2`, livré par la fonctionnalité result-card, à vérifier à l'intégration) | affichée (tiroir « Model answer », `correction.md`) |
| `quiz.md`, `student_view` | inchangés (`student_view` transmet `content_style`) | — |
| lint (ci-dessous) | **erreurs** avec `lint=True`, avertissements sinon | **avertissements** seulement |

**Lint** (`quizlib.validate(quiz, quiz_path, check_note, lint=False)`) : règles heuristiques, donc sujettes aux faux positifs. Elles ne sont des **erreurs** que si `quiz.content_style == 2` **et** `lint=True`. Seule la commande `quiz.py validate` passe `lint=True` (`--no-lint` les rétrograde en avertissements quand un faux positif est vérifié) ; le serveur (`GET /api/quizzes/<id>` : 422 à toute erreur, `index()` : quiz marqué en erreur, `POST …/attempts`), `render` et `regrade` appellent `validate` sans lint : un faux positif ne rend jamais un quiz injouable.

| Règle (préfixe du message) | Champs et condition | Motifs |
|---|---|---|
| `lint slides` | `prompt`, `context`, textes des options (**jamais** `explanation`, `option_feedback`, `model_answer`, barème ni `coverage.skipped`, qui peuvent citer une slide) | renvoi à un support du cours (liste 1 ci-dessous) |
| `lint slides` « sans données » | mêmes champs, **sauf** si `prompt` ou `context` contient des données : ligne de tableau Markdown, ligne de relations (`A → B`, `->`, y compris en code inline), puce numérotée ou chiffrée, au moins deux « étiquette = valeur » (`A = 4`, `Cost: 6`) ou deux arêtes `A–B`. Un bloc de code multiligne (```` ``` ````) n'en est **pas** une : la page ne l'affiche pas (`question-design.md` §9) et il est ignoré avant ce test | figure ou graphique cité sans que rien ne le décrive (liste 2) |
| `lint explication` | `open` et `tf` avec `justify` ; `content_style: 2` seulement ; `model_answer` d'au moins 12 mots | `explanation` de **moins de 70 %** des mots de `model_answer` (mots = `[0-9A-Za-zÀ-ÖØ-öø-ÿ]+`, soit les lettres latines accentuées sans `×` ni `÷`, `quizlib.WORD`) ; ratio de longueur uniquement, aucune recherche de termes clés ; aucune règle dans l'ancien format, où une explication courte est normale (la règle y signalerait 62 questions sur les 16 quiz réels de décembre 2026 : bruit pur, d'où cet écart assumé avec « avertissements partout ailleurs » du cahier des charges) |

**Principe** : le lint ne signale que des **tournures de renvoi** (« the chart in the lecture », « on the slides », « Figure 3 »), jamais un mot isolé. « figure », « chart », « diagram », « slide », « course », « notes », « class » ont tous un autre sens (un chiffre, un outil de gestion, le verbe « to slide », un cours de bourse, un billet…) ; ce qui reste ambigu est écarté plutôt que deviné, car un faux positif pousse à couper le lint (`--no-lint` coupe aussi la règle d'explication) alors qu'un faux négatif est repris par le test à l'aveugle de l'étape 7 de `SKILL.md` (signal `missing-figure`).

Motifs (insensibles à la casse ; fr et en). `FIG` = `figure`, `chart`, `graph`, `diagram`, `plot`, `picture`, `illustration`, `image` (+ pluriels, sauf `figures`) ; `SUPPORT` = `the` / `this` / `our` / `my` + (`first`, `last`, `2nd`…) + `course`, `lecture`, `notes`, `textbook`, `reader`, `handout`, `syllabus`, ou `week 3`, `lecture 4`, `chapter 2`, `section 3.2` (sans déterminant).

1. **Renvoi à un support du cours** (toujours une faute, données ou non) :
   - **`slide(s)`, `diapo(s)`, `diapositive(s)`** seulement dans une tournure qui les désigne comme un support : après un déterminant (`the`, `these`, `this`, `our`, `my`, `each`, `every`, `la`, `le`, `les`, `ces`, `cette`, `mes`, `nos`, `vos`), éventuellement avec un adjectif d'ordre (« on the slides », « the last slide », « the slides' examples », « sur la diapo 12 ») ; derrière un support (« lecture / course / class / notes / textbook / professor's / week 3 slides ») ; suivi d'un numéro (« Slide 12 », « slides 3-5 », « Slide one shows ») ; `slides of / from / for / in` + `SUPPORT` ; `slide data` (§9 de `question-design.md`). Ne sont **jamais** signalés : le verbe « to slide » (« the curve slides to the left », « the filter slides the window », « The curve slides 3 units »), la règle à calcul (`slide rule`), les slides d'un scénario (« The firm's slides claim 20 % growth », « a 10-slide deck », « presents slides at the board meeting », « un consultant présente des diapos »), `Google Slides`, ni le scénario où quelqu'un prépare, envoie ou publie ses propres « lecture slides » (« A professor uploads her lecture slides to Moodle ») ;
   - `FIG` et le support où elle se trouve : `course` / `lecture` / `notes` / `textbook`… suivi de `FIG` (« the course chart », « the notes' picture ») ; `FIG` + `of`, `in`, `from`, `on` + `SUPPORT` (« the figure of the course », « the plot from the textbook », « the figure from week 3 », « the diagram in lecture 4 ») ; `FIG` (+ un complément de trois mots au plus) + `shown`, `seen`, `presented`, `displayed`, `given`, `used`, `discussed`, `covered`… + `in` / `on` / `during` + support (« the chart shown in the first lecture », « the graph presented in class » ; `class` seulement s'il n'est pas suivi de `of` ni de `-` : « class imbalance » est une notion) ; `the FIG (that) we saw` / `the professor showed` (« the graph we saw in class », « the chart the professor showed us ») ; `In the lecture, the graph …` ; `the notes show / display / present a chart` (« the notes show a graph of the loss ») ; `the note(s)` / `the lecture` + `reproduces`, `plots`, `plotted`, `depicts`, et `plotted`, `drawn`, `depicted`, `reproduced in the notes` ;
   - `as shown`, `seen`, `illustrated`, `depicted`, `drawn`, `plotted`, `displayed` + `on` / `in` / `during` + support (« as shown in the lecture », « as seen in class, … », « as displayed in the notes ») et `as in the lecture` (article facultatif ; « in the course of… » n'en est pas un ; `class` seulement devant une ponctuation) ; « as presented in the lecture » et « as we saw in the lecture » **ne sont pas** des renvois à une figure ;
   - en français : `la figure`, `le graphique`, `le schéma`, `le diagramme`, `le tableau`, `la courbe`, `l'image`, `l'illustration` + `du` / `de la` / `des` + `cours`, `polycopié`, `notes de cours`, `lecture`, `support`, `présentation`, `manuel`, `semaine 3`, `chapitre 2` (« la figure du cours », « d'après le tableau du cours », « le graphique de la semaine 2 ») ; `FIG` + `vu(e)`, `présenté(e)`, `montré(e)`… + `en cours` / `au cours` / `pendant le cours` / `en amphi` (« le schéma vu en cours » ; « au cours de l'année » n'en est pas un) ; `comme vu` / `montré` / `illustré en cours` ;
   - une figure ou une page **numérotée** : `Figure 3`, `Fig. 2` (F majuscule ; pas un millésime : « Figures 2013 »), `figure 3` en minuscules derrière `in`, `see`, `on`, `from`, `at`, `cf.`, `refer to`, `sur`, `dans`, `voir`, `à` ou précédé de `la` (« as shown in figure 3 », « Regardez la figure 3 » ; `the figure 3.5`, un nombre, non), `p. 12`, `pp. 12–14` (jamais `p. 0.05`), `on page 12`, `see page 12`, `sur la page 12`, `voir page 12` ;
   - **exclusions communes** : `figure` n'est une image que s'il n'est ni une **quantité** (« the figure of 35 % », « the figure 120 », « the figure for 2018 », « the figure above of 3 firms ») ni une expression (`figure-of-merit`, `figure of speech`, `figure skating`) ni le verbe « figure out » ; `graph` (théorie des graphes : « graph theory », « graph algorithms », « graph neural networks ») et `image` (« image classification », « image dataset ») ne comptent pas devant ces mots ; `chart of accounts` non plus ; « course of », « course ratings / fees », « lecture hall / attendance », « notes to the financial statements », « notes payable » ne sont pas des supports ; `cours` suivi de `de`, `du`, `des` ou `d'` puis d'un terme financier (`action(s)`, `bourse`, `change`, `clôture`, `euro`, `dollar`, `or`, `titre`, `devise`, `monnaie`, `eau`…) est un cours de bourse, de change ou d'eau (« le graphique du cours de l'action Tesla ») ; « la figure du cours de la semaine 3 » reste un renvoi ; `curve` seul, `table` seul et `map`, `matrix` ne comptent pas : ce sont des notions du cours (« the course's table » dans les quiz réels, « the BCG matrix of the notes »).
2. **Figure sans données** (règles ignorées si l'énoncé ou le `context` contient des données) :
   - `in` / `on` / `from the figure`, `chart`, `diagram`, `plot` (pas `graph`, pas `chart of`, `diagram of`, `plot of` : « In the SWOT diagram of a firm » est une notion) ; `as shown in the figure`, `chart`, `graph`, `diagram`, `plot` ;
   - `the` / `this` / `following` + jusqu'à 2 mots + `FIG` ou `curve` + `above` ou `below` (« the chart below », « the cost curve above », « the following SWOT diagram below ») ; `the FIG shown` / `displayed` / `given` suivi de `here`, `above`, `below` ou d'une ponctuation (« In the graph shown, which line is demand ? ») ; `the following figure`, `chart`, `diagram`, `plot` suivi d'une ponctuation ou d'un verbe (« Consider the following chart: », jamais « the following chart types ») ; `ci-dessus` / `ci-dessous` ;
   - `in`, `on`, `from` ou `of the` + un nom propre (jusqu'à 3 mots capitalisés) + `figure` (« In the SWOT figure » ; pas `chart` ni `diagram` : « the Gantt chart » est un outil) ;
   - `using`, `use`, `reading`, `based on`, `according to` ou `from the …` (jusqu'à 3 mots, sans `to` ni auxiliaire) + `figure`, ou `the chart` / `the diagram` seul (« Use the following figure », « Using the performance figure », « Based on the diagram » ; « Using the Gantt chart method » et le verbe « figure out » n'en sont pas) ;
   - `sur la` / `dans la figure`, `le graphique`, `le diagramme`, `le schéma` **sauf** suivi de `de` / `du` / `des` / `d'` ou d'un sigle ou nom propre (« dans le schéma de financement proposé par le CFO », « dans le diagramme UML » ne sont pas des renvois ; `courbe`, `image` et `illustration` ne comptent pas ici, comme `curve` en anglais : « sur la courbe de demande ») ;
   - la position sur la page : `the graph on the left`, `the chart at the top`, `le graphique de droite`.
3. **Description d'une courbe sans la courbe** : `description of`, `describes`, `reading of`, `interpretation of` + `the` / `this` / `that` + `curve`, `graph`, `chart`, `plot`, `figure`, `diagram` (« Which description of the curve is correct ? »), **seulement** si un support du cours est cité dans l'énoncé ou le `context` (`the lecture`, `the notes`, `in class`… : « Barnett & Salomon, cited in the lecture, plot … Which description of the curve is correct ? ») et qu'aucune donnée n'est fournie. Sans support cité, « the curve » peut être un concept (une courbe d'offre) : pas signalé.

**Mesure.** Comparaisons équitables d'abord (phrases écrites sans connaître les nouvelles règles) :
- vérification adverse (28 phrases, ses étiquettes ; 11 à signaler, 17 saines) : avant (commit 02a9f53) 9 faux positifs et 5 faux négatifs (précision 40 %, rappel 55 %) ; après 0 et 0 ;
- deux jeux hors échantillon, au premier regard (50 phrases à signaler, 60 saines) : avant 34 sur 50 détectées et 5 faux positifs (rappel 68 %, précision 87 %) ; après 46 sur 50 et 1 faux positif (rappel 92 %, précision 98 %). Le faux positif (arêtes `A–B` sans flèche, non reconnues comme données) et deux des quatre manques ont été corrigés ensuite : ces deux jeux ne sont donc plus à l'aveugle ;
- quiz réels (489 questions, lecture seule) : les 17 questions « image » repérées à la main sont toutes signalées (16 avant : `ma1-corpstrat-w09` A7 manquait), aucune des 472 autres ne l'est. Sur les 5 531 phrases de tous leurs champs, 31 sont signalées : les 17 questions « image » (énoncé, `context`, options) et 14 phrases d'`explanation` ou d'`option_feedback` qui parlent d'une slide ou d'une figure (« the slide's printed intercept… »), champs que le lint ne lit pas. Le passage de ce balayage a trouvé une fausse alerte (« as in the notes' vaccine example »), corrigée (« as in the lecture » exige une ponctuation derrière).

Corpus entier (`tests/fixtures/lint-slides-corpus.json` : 580 phrases fr + en, 271 à signaler, 309 saines), à titre secondaire : il contient des phrases saines ajoutées **pour** les exclusions des nouvelles règles, et les phrases des tests d'avant (que l'ancien code passait). Avant : précision 83,6 % (40 faux positifs), rappel 75,3 % ; après : **précision 100 %, rappel 98,2 %** (5 faux négatifs, tous assumés ci-dessous).

`TestLintCorpus` impose précision 100 % (aucun faux positif) et rappel ≥ 85 %, au total et par groupe ; `TestRealQuizzes` relit les quiz réels en lecture seule et n'est ignoré que si `~/Documents/EPFL` est absent (`QUIZ_TEST_REAL_ROOT` change la racine ; le test vérifie qu'il n'y écrit rien).

Limites connues (faux négatifs assumés : le lint est heuristique et la précision passe avant le rappel ; le test à l'aveugle de l'étape 7 de `SKILL.md` et son signal `missing-figure` prennent le relais) :
- une question qui décrit une courbe du cours sans la citer (« Which description of the curve is correct ? » seul : voir motif 3), « curve » seul, « table » seul en anglais, « map » et « matrix » étant aussi des notions du cours (« the course's table », « the price × perceived value map used in the notes » sont dans les quiz réels et n'en sont pas des renvois à une image) ; « graph » seul peut être un graphe ;
- un renvoi sans nom de figure ni tournure de renvoi (« as we saw last week », « the process flow shown in the lecture », « Which of the following was shown in class? ») ; « the picture of the production process in the lecture » (figure + complément long + support) ;
- `the slides` (avec déterminant) d'un scénario n'est pas distingué des slides du cours : « The consultant presents the slides to the board » est signalé (sans déterminant, « presents slides », il ne l'est pas) ; une slide indéfinie (« a slide shows… ») n'est pas signalée ;
- des données écrites en prose seule (« Firm A is cheaper than firm B ») ne sont pas des données : « the chart below » reste signalé, ce qui est voulu (écrire un tableau ou « A = 4, B = 6 ») ;
- « sur la figure de la page 12 » et « dans le graphique de la semaine 2 » (nom suivi de `de` / `du` / `des` / `d'`) ne sont pas signalés par la règle « sur / dans la » ; le second l'est par la règle du motif 1 (`de la` + semaine), le premier non (seule « sur la page 12 », « p. 12 », « voir page 12 » le sont).

Le lint d'une question est mémoïsé (`quizlib._lint_texts`, clé = textes de la question) : le serveur recalcule `validate` à chaque `index()` et jette les avertissements. Son coût est linéaire en la taille du texte (déterminant cherché dans une fenêtre de quelques mots, `[ \t]` et non `\s` dans le repérage des tableaux) : des textes pathologiques de plusieurs centaines de Ko (« slides to the », lignes vides, « the figure we ») s'analysent en moins de deux secondes ; les 489 questions réelles, à froid, en 0,2 s.

Les messages sont en français, de la forme `question B3 › prompt: lint slides — renvoi à une slide ou à une figure du cours (« … on the slides … »). Écrire les données dans le context…`, donc comptables par `grep "lint slides"`. Implémentation : `quizlib.lint_issues(quiz)`, `lint_slides(q)`, `lint_explanation(q)`, `is_style2(quiz)`.

**Labels de quiz** (`quizlib.check_label`, utilisé par `slot` et `skeleton`) : un label nomme **un seul** dossier de `quizzes/` : ni `/` ni `\`, ni `.` ni `..`, ni caractère de contrôle (octet nul compris), ni espace ou point en bordure, 1 à 64 caractères avec au moins une lettre ou un chiffre. La réservation (`slides`, `.trash`, `cheatsheet*`, tout nom commençant par `.`) se teste ensuite sur ce composant, sans tenir compte de la casse : `a/slides` et `x/../y` sont refusés (« label invalide »).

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
