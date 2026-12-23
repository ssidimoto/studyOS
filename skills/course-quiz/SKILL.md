---
name: course-quiz
description: Génère un quiz de révision en deux parties (Concept : définitions et notions, puis Approfondir : intuition et maîtrise) à partir des notes Obsidian d'un cours EPFL pour une ou plusieurs semaines, avec correction complète, page web locale pour le passer et résultats stockés en JSON dans le dossier du cours ; corrige aussi une tentative et donne un feedback. À utiliser pour toute demande de quiz, QCM, test, « teste-moi sur… », « fais-moi un quiz sur <cours> semaine N », ou « corrige mon quiz » / « grade my quiz ».
---

# Quiz de révision à partir des notes de cours

Deux modes :

- **GÉNÉRER** : note → `quiz.json`, `quiz.md` et `correction.md`, dans le dossier du cours.
- **CORRIGER** : une tentative enregistrée par la page web → notation des questions ouvertes et feedback de Claude, écrits dans le fichier de la tentative. Le serveur le fait désormais **automatiquement à la soumission** (voir « Correction automatique ») ; le mode manuel sert à une correction plus approfondie.

Objectif du quiz : vérifier que l'étudiant **connaît** le cours (partie **Concept**, clé `core`), puis qu'il l'a **compris en profondeur**, avec la bonne intuition (partie **Approfondir**, clé `deep`). Chaque partie peut se passer seule. Les règles de conception des questions sont dans `question-design.md`, **à lire avant d'écrire la moindre question**. Le contrat des fichiers est dans `schema.md`.

```bash
SKILL="${CLAUDE_SKILL_DIR}"
Q="python3 $SKILL/scripts/quiz.py"
```

## Chemins

| Quoi | Où |
|---|---|
| Notes (lecture seule) | vault `~/Documents/obsidian-repo`, note trouvée via la MOC `Index & MOCs/02xx <Cours> MOC.md` (Ma1 : `Ma1/<Cours>/Notes.md`) |
| Dossier du cours | `~/Documents/EPFL/<Semestre>/<Cours>/` (le nom peut différer du vault : `econometrics` ↔ `Ecotrics`) |
| Quiz | `<dossier du cours>/quizzes/<W01 \| W01-W02 \| W01-v2>/` → `quiz.json`, `quiz.md`, `correction.md`, `attempts/*.json` |

`quiz.json` est la **source de vérité** : `quiz.md` et `correction.md` en sont dérivés par `render`. On ne les édite jamais à la main.

## Mode GÉNÉRER

### Entrées

| Entrée | Obligatoire | Défaut |
|---|---|---|
| Cours | oui | — |
| Semaine(s) | non | dernière `# Week N` de la note, **à confirmer** avec l'utilisateur |
| Taille | non | couverture complète (§6 de `question-design.md`) ; « court » = partie Concept réduite aux notions surlignées |
| Langue | non | celle de la note |

### 1. Localiser

```bash
$Q locate corpstrat
```

Affiche le dossier du cours, la MOC et les notes, avec leurs semaines détectées. S'il y a plusieurs cours ou plusieurs notes plausibles, ou aucun : **demander** à l'utilisateur.

La ligne `slides :` donne l'état de la bibliothèque de slides du cours (`<cours>/quizzes/slides/`, copies uniformes des PDF + `manifest.json` ; voir `schema.md`, « Slides du cours ») : les decks par semaine, et les semaines de la note **sans slides**. Elle sert à la correction : chaque `source_ref` du quiz devient un lien qui ouvre les pages. Une semaine sans slides ne bloque rien (la ligne « Reread » reste du texte) ; pour l'ajouter :

```bash
$Q slides scan corpstrat                          # PDF du dossier du cours, semaine devinée, déjà dans la bibliothèque ?
$Q slides add corpstrat <pdf> --week 2            # copie sous quizzes/slides/ + manifest.json (--offset, --prefix, --headings…)
$Q slides list corpstrat
```

Ne choisir que les PDF de la semaine (la version annotée d'un deck seulement si l'utilisateur la veut). `--offset k` si les pages citées par la note ne sont pas les pages du PDF (page PDF = page citée + k) ; plusieurs PDF pour une semaine : `--headings` (titres de la note servis par chacun), et `--prefix` si la note préfixe ses pages (`loss p11–13`).

### 2. Extraire et lire la section

```bash
$Q extract "<note>" --week 2            # plusieurs semaines : --week 2 --week 3
$Q extract "<note>" --lines 210-486     # note sans titre « # Week N » (ex. ML semaine 2)
```

La commande donne :

- les lignes et le sha256 de la section ;
- le plan : chemin de chaque titre, pages, mots, surlignages `==…==`, blocs math, tableaux, figures ;
- le statut de chaque section : **À COUVRIR**, mince, hors-exam ou parent ;
- le nombre de questions suggéré.

**Titre de semaine absent.** Si le titre `# Week N` n'existe pas, la commande échoue et liste les titres `#` et `##` avec leurs numéros de ligne : choisir la plage avec `--lines`. Si elle signale un titre qui mentionne une autre semaine, vérifier la plage.

**Lire la section.** Lire ensuite **toute** la section avec Read (`offset` / `limit`), sans survoler. Si une figure `![[…png]]` porte une information que le texte ne décrit pas, la lire (`<vault>/attachments/<Cours>/<fichier>`). **Une figure ne sert qu'à comprendre** : si elle porte une idée, en extraire les **données** (valeurs, comparaison, message) pour les écrire dans le `context` d'une question d'interprétation (§9 de `question-design.md`). L'étudiant ne verra jamais l'image : aucune question n'y renvoie.

### 3. Préparer

- **Lire `question-design.md`** en entier, dont §9 (figures, graphiques et slides : jamais d'image) et §10 (explication complète).
- **Récupérer les thématiques et les concepts existants** : `$Q themes "<dossier du cours>"` et `$Q concepts "<dossier du cours>"`. Réutiliser leurs ids plutôt que d'en créer des synonymes : c'est ce qui permet de suivre une thématique ou un concept d'un quiz à l'autre (tableau de bord).

### 4. Plan de couverture (avant d'écrire)

Établir le plan dans le scratchpad, sous forme de **tableau court** : une ligne par question prévue (id, section, thématique, concept, type, compétence, points), en quelques mots.

- **Thématiques** : environ une par section `##`, avec ses concepts (les sous-thématiques). Chaque concept dans exactement un thème ; chaque question reçoit une thématique.
- **Pour chaque section À COUVRIR** : sa ou ses notions clés → ids de concepts → questions Concept prévues (type, compétence).
- **Questions Approfondir prévues** : patron (§3 de `question-design.md`) et sections mobilisées. Au moins une question doit croiser plusieurs sections.
- **Mots-clés** : 5–20 termes techniques centraux de la section (§7 de `question-design.md`).
- **Figures porteuses d'une idée** : la notion qu'elles illustrent et les données à mettre dans le `context` (jamais un renvoi à l'image).
- **Sections écartées** : chacune avec son motif (hors examen, purement administrative…). Elles iront dans `coverage.skipped`.
- **Comparaison avec la suggestion** d'`extract`. Justifier tout écart important.

**Ne pas rédiger les questions à ce stade**, ni dans le plan ni dans la réflexion : pas d'énoncés, d'options, de barèmes ou de réponses modèles. Ils s'écrivent une seule fois, directement dans `quiz.json` à l'étape 5. Rédiger le quiz deux fois (en tête, puis dans le fichier) double le temps de génération.

### 5. Squelette

```bash
$Q skeleton "<dossier du cours>" "<note>" --week 2 --lang en \
   --course-name "Corporate Strategy" --title "Corporate Strategy — Week 2: Strategic Analysis: Industry"
# note sans # Week : --lines 210-486 --as-week 2
```

**Ce que produit la commande.** Elle choisit le dossier (`W02`, ou `W02-v2` si `W02` a déjà des tentatives) et écrit `quiz.json` avec les métadonnées, `"content_style": 2` (explication complète, aucune image des slides), la source, le hash, des listes `keywords` et `themes` vides et les titres des deux parties (Concept, Approfondir). Elle refuse d'écraser un `quiz.json` existant. Dans ce cas, **demander** à l'utilisateur : remplacer (`--force`, seulement s'il n'y a aucune tentative) ou créer une nouvelle version (`--label W02-v2`).

**Remplir le squelette.** Lire le squelette, puis écrire le `quiz.json` complet avec Write, en suivant le plan de l'étape 4 :

- ne pas toucher aux champs `id`, `content_style`, `course`, `scope` et `source` ;
- remplir `keywords` et `themes` (chaque thème avec ses `concepts`) ;
- ajouter `concepts`, `questions` (chacune avec son `theme`) et `coverage.skipped` ;
- pour chaque `open` et `tf` justifié, écrire l'`explanation` comme la **correction complète** (chaque critère et chaque point de la `model_answer`, §10) : la réponse modèle n'est plus montrée à l'étudiant ;
- **doubler chaque backslash LaTeX** (`\\frac`, `\\nabla`, `\\theta`) et écrire les montants `\\$`.

`source.slides` (dans `source`, écrit par `skeleton`) : les decks de la bibliothèque de slides qui couvrent les semaines du quiz, liste vide si le cours n'en a pas ; ne pas y toucher. Les pages citées dans `source_ref.pages` sont des pages **de la note** (`page_offset` du manifest fait le reste), jamais des pages de PDF.

### 6. Valider

```bash
$Q validate "<dossier du quiz>/quiz.json"
```

**Ce que la commande vérifie :**

- le schéma et les ids ;
- les mots-clés (5–20, sans doublon) et les thématiques : chaque concept dans un seul thème, chaque question avec un `theme` connu, concepts de la question inclus dans son thème (sauf `synthesize`) ;
- les barèmes (somme = points) ;
- les caractères de contrôle, signe d'un backslash LaTeX non doublé ;
- le Markdown interdit et les `$` impairs ;
- les `source_ref`, qui doivent correspondre à un titre de la section ;
- la couverture de chaque section À COUVRIR ;
- les biais de la clé : position ou longueur de la bonne réponse, verdicts vrai/faux ;
- le contenu d'un quiz `content_style: 2`, en **erreurs** (avertissements pour un ancien quiz) : renvoi à une slide ou à une figure du cours dans l'énoncé, le `context` ou les options (« on the slides », « the course chart », « the figure from week 3 », « d'après le tableau du cours »…) : seules des tournures de renvoi sont signalées, jamais le mot « slide », « figure » ou « chart » seul (« figure out », « the figure of 35 % », « the Gantt chart », « to slide » restent sains ; précision 100 % et rappel ≥ 85 % sur un corpus étiqueté, `schema.md`) ; `explanation` de moins de 70 % des mots de la `model_answer` (cette dernière règle ne vaut que pour `content_style: 2` : aucun avertissement pour un ancien quiz). Règles heuristiques : un faux positif vérifié à la main se rétrograde avec `validate --no-lint`, à signaler dans le rapport. Limite connue : le lint des renvois « slides » n'attrape que les renvois explicites (« on the slides », « the course chart »…), pas une question du type « What does the chart show? » sans données dans le `context` ; le test à l'aveugle (drapeau `missing-figure`, étape 7) et la relecture de l'étape 8 couvrent ce cas ;
- la part de la partie Approfondir dans le total ;
- la compatibilité avec les tentatives existantes.

**Un quiz généré doit afficher la ligne `Lint content_style 2 : règles « slides » et « explication » en erreurs.`** Si la commande affiche à la place `Format de contenu : content_style absent…`, le champ a disparu à la réécriture du `quiz.json` : le rétablir (`"content_style": 2`, jamais retiré à la main) avant de continuer, sinon le quiz repasse en ancien format et plus aucune règle de contenu n'est une erreur.

**Critère d'arrêt.** Corriger et relancer jusqu'à **0 erreur**. Chaque avertissement est soit corrigé, soit assumé explicitement dans le rapport (par ex. une section mince volontairement non couverte → `coverage.skipped`).

### 7. Rendu, puis test à l'aveugle

```bash
$Q render "<dossier du quiz>/quiz.json"      # écrit quiz.md (sans clé) et correction.md
```

Lancer un **sous-agent neuf** (Agent, `general-purpose`, **`model: "sonnet"`**), qui ne voit ni la clé ni ce contexte. Un modèle plus rapide suffit : il joue l'étudiant, il n'a pas à concevoir le quiz. Prompt type :

> Tu passes un quiz de révision. Lis `<dossier>/quiz.md` et la note `<note>` (lignes `<a>–<b>` seulement). **N'ouvre pas** `quiz.json` ni `correction.md`. Réponds à chaque question en t'appuyant uniquement sur la note et sur ton raisonnement.
>
> Écris `<scratchpad>/blind.json` : `{"answers": {"A1": {"choice": "b"}, "A2": {"choices": ["a","c"]}, "A3": {"value": true, "text": "…"}, "B2": {"raw": "0.25"}, "B4": {"text": "…"}}, "flags": [{"id": "A5", "issue": "ambiguous | not-derivable | several-defensible | trivial | missing-figure", "note": "…"}]}`.
>
> Signale toute question ambiguë, impossible à résoudre avec la note, avec plusieurs réponses défendables, ou triviale : réponse devinable sans avoir compris, par l'énoncé, par la structure des options ou parce qu'une autre question la donne. Signale aussi toute option ou paraphrase inexacte par rapport à la note, et toute question qui renvoie à une slide, à une figure ou à une image que tu n'as pas (`missing-figure`).

Puis :

```bash
$Q grade "<dossier du quiz>/quiz.json" <scratchpad>/blind.json
```

**Traiter chaque ÉCART et chaque SIGNAL :**

- **clé fausse** → corriger la clé ;
- **question ambiguë** → reformuler ;
- **distracteur défendable** → le remplacer ;
- **question non déductible** → ajouter les données dans le `context` ou supprimer la question ;
- **question triviale** → la durcir ou la supprimer ;
- **renvoi à une slide ou à une figure absente** → écrire les données dans le `context` (tableau, valeurs, *Fictional case*) et reformuler en question d'interprétation (§9), ou supprimer.

**Questions à barème.** Vérifier qu'une réponse juste mais formulée autrement (celle de l'agent) obtiendrait ses points. Sinon, élargir les critères, puis mettre à jour la `model_answer` **et** l'`explanation` : en `content_style` 2 l'explication est la correction lue seule, et elle doit continuer à couvrir chaque critère (barème, `model_answer` et explication restent alignés).

Revalider, puis relancer `render`.

**Second test à l'aveugle : seulement pour les questions réécrites sur le fond**, c'est-à-dire avec un nouveau cas, une nouvelle clé, des options remplacées ou une question ajoutée. Il se limite à ces questions et utilise lui aussi `model: "sonnet"`. Pas de second test pour une simple reformulation, un distracteur retouché ou un barème élargi : la relecture de l'étape 8 suffit.

### 8. Relecture de `correction.md` — obligatoire

Relire le fichier écrit avec Read, et contrôler :

- **Approfondir.** Aucune réponse n'est une citation de la note. Chacune demande au moins une étape de raisonnement absente du texte, sinon la question passe en Concept ou est réécrite.
- **Parties autonomes.** Approfondir se comprend sans avoir vu les questions Concept, et aucune question d'une partie ne donne la réponse d'une autre.
- **Fidélité.** Aucune réponse ne requiert une connaissance extérieure à la note.
- **Aucune image.** Aucune question ne renvoie à une slide ni à une figure du cours (énoncé, `context`, options) ; les données d'une figure sont dans le `context` et la question demande de les interpréter.
- **Explication complète.** `correction.md` ne montre plus la réponse modèle (il garde le barème) : la comparaison point par point se fait donc avec la `model_answer` lue dans `quiz.json`. Pour chaque `open` et `tf` justifié, l'`explanation` couvre **tous** les critères du barème et chaque point de la `model_answer`, dans l'ordre du barème, sans répétition.
- **Distracteurs.** Chaque distracteur correspond à une erreur plausible, et son `option_feedback` l'explique.
- **Concept.** Pas de question de pure mémoire de chiffres ou de sources (§2).
- **Justesse.** Les explications sont correctes, et les renvois `source_ref` et les pages exacts.

### 9. Rapport et lancement

**Rapport en quelques lignes :**

- dossier du quiz ;
- nombre de questions et de points par partie (Concept, Approfondir), durée estimée ;
- thématiques (id, label, nombre de questions) et mots-clés ;
- couverture (sections couvertes, sections écartées avec motif) ;
- ce que le test à l'aveugle et la relecture ont corrigé.

**Lancement.** Proposer de lancer la page (voir « Serveur »), en donnant les URL `http://127.0.0.1:8765/q/<id>/concept` et `http://127.0.0.1:8765/q/<id>/deep` (quiz complet : `/q/<id>`).

## Mode CORRIGER

Déclencheurs : « grade my quiz `<attempt_id>` » (phrase proposée par la page de résultats si la correction automatique échoue), « corrige mon quiz `<attempt_id>` », « corrige mon dernier quiz de corpstrat », « feedback sur mon quiz semaine 2 ».

### Correction automatique (à la soumission, sans Claude Code)

Dès qu'une tentative contenant des réponses rédigées est soumise (questions `open`, justifications des `tf` au verdict juste), le serveur les fait corriger par la CLI `claude` locale (`scripts/autograde.py`) :

- **Appel** : `claude -p` sans aucun outil (`--tools ""`, `--strict-mcp-config`, sans session gardée), dossier de travail neutre, prompt sur stdin construit par le serveur : énoncés, barèmes, réponses modèles, explications, réponses de **cette** tentative et section de la note (≤ 60 000 caractères). Pas de bilan.
- **Règles** : celles de « 3. Noter » ci-dessous (demi-points, raisonnement implicite) ; le prompt joint cinq exemples de calibrage (dont un à zéro et un demi-crédit à la limite). Sortie lue au fil de l'eau : un bloc texte par question (`@@@ B2` / `CRITERES: r1, r2=0.5, r3` / feedback / `@@@ FIN B2` ; `r2=0.5` = critère à moitié rempli, format dans `schema.md` § « Demi-points et réponses implicites »).
- **Écriture** : question par question, dès que son bloc est complet (couche `claude` de cette question, avec `partial` pour les demi-points, statut `reviewed`, pas de `claude_review`), sous le verrou du serveur, après relecture du fichier : une question déjà notée entre-temps n'est pas réécrite. Questions manquantes → un second appel pour celles-là seulement, puis échec (le reste reste noté).
- **Page** : barre de progression « Claude is grading B3… 2 / 5 », chaque carte se remplit dès que sa note arrive (texte de Claude avec une barre violette ; barème ✓ / ½ / ✗ par critère ; QCM : bloc « Your answer » (options cochées), puis une barre à la couleur du résultat avec toutes les options ✓ / ✗, le retour de chaque option fausse et l'explication ; correction fixe avec une barre sauge : tiroir « Model answer » replié pour un ancien quiz, explication directe sous « Correction » en `content_style: 2`). Plus d'auto-correction au barème. En cas d'échec : « Retry » pour les questions restantes ; tentative ancienne ou serveur relancé : « Have Claude grade it » (`POST /api/attempts/<id>/review`).
- **Une relance ne renote jamais** une question déjà notée par Claude ; une review complète (`claude_review`) bloque toute relance (409) : elle effacerait les `override_auto` d'une correction manuelle.
- **Selon `content_style`** : la puce « Page » ci-dessus décrit les deux formats. **Ancien format** (champ absent ou `1`) : tiroir « Model answer » (réponse modèle + explication) sur la page, et `correction.md` avec la réponse modèle, l'explication et le barème. **`content_style: 2`** : `correction.md` n'écrit plus la réponse modèle, il garde l'« Explanation » (la correction complète) et le barème ; la carte de résultat de la page n'a pas de tiroir « Model answer » et montre l'explication seule, sous « Correction ». La `model_answer` reste obligatoire en style 2 (`validate`) : l'étudiant ne la voit jamais, mais le correcteur IA la reçoit avec l'`explanation`, comme dans l'ancien format (voir « Appel »).
- **Variables** : `QUIZ_AUTOGRADE=0` (pas de correction à la soumission, le bouton reste), `QUIZ_GRADE_MODEL` (défaut `sonnet`), `QUIZ_GRADE_TIMEOUT` (défaut 300 s), `QUIZ_GRADE_MAX_PROCS` (corrections simultanées, défaut 2).

**Le mode manuel reste utile** pour une correction plus approfondie : feedback sur les questions automatiques fausses, clé erronée (`override_auto` + erratum), concepts faibles récurrents sur les autres tentatives du cours, bilan dans la conversation. `review-apply` remplace alors la couche `claude` de la correction automatique.

### 1. Trouver la tentative

```bash
$Q ls --course corpstrat [--week 2] --json
```

- **Emplacement du fichier** : `<racine>/<dir>/attempts/<horodatage>.json`, où l'`attempt_id` vaut `<quiz_id>@<horodatage>`.
- **Choix de la tentative** : sans id précis, prendre la dernière tentative soumise. En cas de doute, demander.
- **Périmètre** : une tentative peut ne couvrir qu'une partie (champ `parts`, ex. `["core"]` = Concept seul ; absent = les deux). `ls` l'affiche.

### 2. Lire le contexte

Lire `quiz.json` (clé comprise), la tentative, et la section de la note (`source.ranges`). Ne considérer que les questions du périmètre (`parts`).

- **Note modifiée** : si `ls` affiche `note changed`, le signaler.
- **Autres tentatives du cours** : les parcourir (`ls`) pour repérer les thématiques et les concepts faibles récurrents.

### 3. Noter

- **Périmètre** : ne noter que les questions des parties de la tentative. `review-apply` refuse une question hors périmètre.
- **Questions à barème** (`open`, et justification des `tf`) : pour chaque critère, trois niveaux : **rempli** (`criteria`), **à moitié rempli** (`partial`, crédit `0.5`) ou **absent**. On juge l'idée, pas les mots-clés : une paraphrase juste compte.
  - **Crédit partiel** : un critère à moitié rempli (idée juste mais incomplète, intuition sans le mécanisme demandé, moitié du raisonnement attendu) vaut **0.5 de ses points**, pas 0. Jamais d'autre fraction : un critère est rempli, à moitié rempli ou absent. Un id n'est jamais à la fois dans `criteria` et dans `partial`.
  - **Raisonnement implicite** : l'étudiant n'a pas à écrire les mots du critère. Si le raisonnement qu'il expose implique nécessairement l'idée attendue (ex. : il explique que les coûts de changement sont élevés, donc que le fournisseur impose ses prix → « le pouvoir du fournisseur est élevé » est rempli), le critère est rempli. Chercher d'abord la logique, ensuite les mots. En cas de doute entre 0 et 0.5 : 0.5.
  - **Rester exigeant sur le fond** : hors-sujet, terme juste plaqué sans lien avec le raisonnement, affirmation fausse ou contraire à la note = aucun crédit.
  - Une réponse juste que le barème n'avait pas prévue : la rattacher au critère le plus proche (rempli ou à moitié selon sa complétude), et le dire dans le feedback.
  - Le feedback dit explicitement quels critères n'ont reçu que la moitié et ce qui manque pour l'autre moitié, et signale un critère accordé sur une idée implicite.
  - `tf` au verdict faux : la justification vaut 0 d'office (plafond) ; il suffit de l'expliquer.
- **Questions automatiques fausses** : expliquer l'erreur de raisonnement qui mène à l'option choisie.
- **Clé erronée** (la réponse de l'étudiant était juste) :
  - dans la review, `override_auto` avec la raison ;
  - dans `quiz.json`, corriger la clé, faire `revision + 1` et ajouter un erratum `{"revision", "date", "note"}` ;
  - relancer `validate` et `render`, puis `$Q regrade "<quiz.json>"`.
- **Auto-correction** : si l'étudiant s'est auto-corrigé (couche `self`), comparer et signaler les écarts, qu'il ait été trop indulgent ou trop sévère.

### 4. Écrire `review.json` (scratchpad) et l'appliquer

```json
{
  "attempt_id": "ma1-corpstrat-w02@20260915-183012",
  "questions": {
    "A7": {"feedback": "You picked b: confuses supplier concentration with producer dispersion…"},
    "B3": {"criteria": ["r1"], "partial": {"r3": 0.5}, "feedback": "Correct industry definition (r1). The ranking of the forces is only half there (r3): you name them but don't say which matters most — …"},
    "B5": {"override_auto": {"score": 2, "reason": "Key was wrong: …"}, "feedback": "…"}
  },
  "summary": "2–4 phrases : niveau global, écart Concept / Approfondir (si les deux parties), principal problème de fond.",
  "strengths": ["…"],
  "weak_concepts": [{"concept": "<id de concept>", "why": "…", "reread": {"heading": "The Five Forces of Competition › (5/5) Competitive rivalry", "pages": "p18–19"}}],
  "next_steps": ["Refaire B3 sans regarder la correction", "…"]
}
```

**Règles de la review :**

- chaque question à barème **répondue** du périmètre doit recevoir `criteria` (liste des critères **pleinement** remplis, éventuellement vide), sauf un `tf` plafonné ;
- `partial` (facultatif) : `{id du barème: 0.5}` pour les critères à moitié remplis ; jamais un id déjà dans `criteria`, jamais sans `criteria`, jamais sur une question sans barème ;
- `questions` ne contient que des qid du périmètre ;
- le feedback est rédigé dans la langue du quiz, tutoie l'étudiant et reste concret (ce qui manque, l'erreur de fond, quoi relire).

```bash
$Q review-apply "<attempt.json>" <scratchpad>/review.json
```

La commande :

- valide la review ;
- remplace **uniquement** la couche `claude` et `claude_review` (la couche `self` et les réponses restent intactes) ;
- recalcule les totaux et passe le statut à `reviewed`.

Relancer la commande est sans danger.

### 5. Résumé dans le chat (en français)

- **Score** par partie de la tentative (Concept, Approfondir).
- **Concepts faibles** : les 3 plus faibles, avec quoi relire (section et pages).
- **Calibration** : écart entre l'auto-correction et la correction de Claude.
- **Prochaine étape** conseillée.
- **Lien** vers la page de résultats : `http://127.0.0.1:8765/a/<attempt_id>`.

## Serveur

```bash
curl -s http://127.0.0.1:8765/api/ping          # déjà lancé ? (api: 4 = version avec modules slides / cheat sheet et points d'accroche)
python3 $SKILL/scripts/serve.py                  # Bash avec run_in_background
```

**Fonctionnement :**

- **Accès** : écoute sur `127.0.0.1` seulement ; si le port est pris, le serveur essaie les ports suivants.
- **Quiz visibles** : tous les quiz de `~/Documents/EPFL/*/quizzes` et `~/Documents/EPFL/*/*/quizzes`. Chaque chargement de l'index relance le scan : pas besoin de redémarrer.
- **Pages** (interface en anglais ; la partie Approfondir s'y appelle « Deep dive ») :
  - `/` : accueil — quiz en cours, pas encore commencés, complétés ; barre latérale avec les cours par semestre (archivables) et leurs quiz ;
  - `/c/<cours>` : page du cours, quiz en billets 2 × 2 ; `/c/<cours>/themes[/<thématique>]` (ancien `/thematiques` accepté) : maîtrise par thématique, un clic ouvre la liste de ses questions avec un lien vers chacune ;
  - `/q/<id>/concept` et `/q/<id>/deep` (ancien `/approfondir` accepté) : les deux parties d'un même quiz. Partie faite → sa correction, sous chaque question ; partie à faire → le formulaire (brouillon sauvegardé dans le navigateur). `?retake` (ancien `?nouveau`) : repasser la partie. `/q/<id>` mène à la prochaine partie à faire ;
  - `/a/<attempt_id>` : une tentative précise, toutes parties : correction sous chaque question, notes de Claude au fil de la correction ;
  - `/dashboard…` : ancien tableau de bord, redirigé vers `/` ou `/c/<cours>`.
- **Temps passé** : le chrono du formulaire ne compte que le temps page ouverte (arrêt dès qu'on la quitte) et l'envoi transmet `active_s` ; chaque billet affiche « ⏱ … total » (tentatives envoyées + parties en cours ; rien sous 15 s, « < 1 min » sous la minute). Les anciennes durées mur-à-mur de plus de 3 h sont ignorées des totaux (`schema.md`, « Temps actif et corbeille »).
- **Navigateur de questions** : pendant le quiz comme dans la correction, une colonne de pastilles numérotées à droite (répondue / pas encore ; vert, ambre, rouge, en attente ; sans réponse = faux, en rouge), un clic défile jusqu'à la question ; dans la correction, « To review » liste (4 lignes visibles, le reste défile) les questions ouvertes corrigées qui n'ont pas les points pleins.
- **Slides cliquables** : la ligne « Reread » d'une question de la correction (et « To review ») ouvre, devant le quiz, les pages de slides citées : c'est un texte souligné comme le lien « Theme », du genre « Strategy development › Strategic tensions (p35) » (en tirets et inactif quand le deck manque). En thème sombre de l'OS, les pages s'affichent en sombre, en direct, sans bouton (le lecteur PDF du navigateur, lui, n'est pas assombri). Elles viennent de la bibliothèque `<cours>/quizzes/slides/` (`$Q slides add`, voir « Localiser ») ; sans bibliothèque rien ne change.
- **Cheat sheet** : sélectionner du texte (quiz, correction ou chat), clic droit → « Add to cheat sheet » ; une IA le range dans `<cours>/quizzes/cheatsheet.md` (instantanés dans `.cheatsheet-history/`). La feuille est la première note de la fenêtre « Notes » (voir ci-dessous) ; l'ancienne adresse `/c/<cours>/cheatsheet` ramène à la page du cours et ouvre cette fenêtre. `quizzes/slides`, `quizzes/notes`, `.trash` et `cheatsheet*` ne sont jamais des quiz.
- **Notes** : à droite des onglets de la page du cours, une pastille jointe « Notes ⑤ | Course material » (ou les deux lignes du même nom sous le cours, dans le menu de gauche). « Notes » ouvre, devant la page, une fenêtre avec les notes du cours : la cheat sheet (toujours épinglée en tête, ni renommée ni supprimée), puis les notes épinglées, puis les autres par date. Recherche « titre, texte ou #étiquette », étiquettes, épingler, renommer, dupliquer, supprimer (corbeille `quizzes/notes/.trash/`), édition avec détection de conflit. Sélectionner du texte (quiz, correction, chat, ou dans une note) → clic droit « Add to cheat sheet », « Add to new note… » ou « Add to note ▸ », ou la barre « Add to » sous la sélection ; le texte est ajouté tel quel aux notes ordinaires (puce + provenance) ; seule la cheat sheet passe par l'IA. Les notes vivent dans `<cours>/quizzes/notes/` (`index.json` + un `<id>.md` par note).
- **Course material** : la pastille (ou la ligne du menu) ouvre tous les decks de la bibliothèque `quizzes/slides/` du cours dans la fenêtre des slides, avec un menu des decks et un champ « Go to page ».
- **Supprimer un quiz** : clic droit sur son billet (page du cours, accueil) ou dans la barre latérale → « Delete quiz… » ; le dossier va dans `<cours>/quizzes/.trash/` (rien n'est effacé). Restauration : `$Q trash-ls` puis `$Q trash-restore <nom>`, ou déplacer le dossier à la main.
- **API et contrat** : voir `schema.md`.
- **Lancement par l'utilisateur** : il peut le démarrer lui-même avec `/launch-quizz` (arrêt : `/stop-quizz`).
- **Après une mise à jour du skill** : un serveur déjà lancé garde l'ancien code. L'arrêter (`pkill -f course-quiz/scripts/serve.py`) puis le relancer ; `/api/ping` doit répondre `api: 4` (avec `"autograde"` dans `features` pour la correction automatique, `"prefs"` pour l'archivage des cours, `"slides"`, `"cheatsheet"`, `"trash"` et `"notes"` pour les nouvelles fonctions ; sans `"notes"`, la fenêtre « Notes » de la page ne peut pas charger les notes : relancer le serveur).

## Chat avec Claude depuis la page

Les boutons 💡 Hint (pendant une partie) et 💬 Discuss (dans la correction) de chaque question ouvrent un tiroir de discussion. Le serveur appelle le **Claude Code installé sur la machine** (`claude -p`, modèle `sonnet`) : `scripts/claude_local.py` lance le processus, `scripts/chat_store.py` range les conversations.

- **Mémoire** : le premier message crée la session (`--session-id`), les suivants la reprennent (`--resume`) : Claude se souvient de toute la conversation.
- **Conversations** : rangées dans le projet Claude Code `~/Documents/EPFL/.course-quiz/` (index `chats.json` + `CLAUDE.md` du tuteur), transcripts dans `~/.claude/projects/-home-anas-Documents-EPFL--course-quiz/`. Elles se retrouvent avec `claude --resume` lancé depuis ce dossier ; leur titre est `course-quiz · <Cours> · <W01> · <partie> · <date>`.
- **Lecture seule** : outils limités à `Read`, `Glob`, `Grep`, `--strict-mcp-config` (aucun outil MCP), `--permission-mode=dontAsk` sans `--allowedTools`, donc lecture limitée aux dossiers ouverts.
- **Mode indice** (pendant un quiz, bouton 💡 sur chaque question) : conversation séparée, accès au vault seulement et refus techniques sur `quiz.json`, `correction.md` et `attempts/` — Claude ne peut pas lire la clé, même si on le lui demande. Les indices demandés sont comptés dans la tentative (`hints`).
- **Après correction** : bouton 💬 Discuss sur chaque question.

## Garde-fous

- **Écriture** : seulement sous `<dossier du cours>/quizzes/` et dans le scratchpad. **Jamais** dans le vault Obsidian.
- **Tentatives** : ne jamais supprimer ni réécrire à la main un fichier `attempts/*.json`. Passer par `review-apply` ou `regrade`. Un quiz entier ne se supprime pas non plus : la page le déplace dans `quizzes/.trash/` (`trash-restore` le remet).
- **Versions** : un quiz qui a des tentatives ne se régénère pas en place. On crée une nouvelle version (`-v2`) ; seules les corrections de clé passent par `revision` et `errata`.
- **Git** : aucun commit.
- **Tests du skill** : `python3 -m unittest discover $SKILL/tests`.
