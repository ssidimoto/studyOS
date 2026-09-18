# Conception des questions

Ce document est à lire en entier avant d'écrire un quiz. Le quiz doit dire, sans complaisance, si l'étudiant maîtrise la section. Un quiz facile qui rassure est un quiz raté.

## 1. Principes

- **Fidélité.** Toute réponse attendue doit se déduire de la note, plus un raisonnement. Aucune connaissance extérieure n'est requise.
  - En Approfondir, un cas peut être inventé, mais toutes les données nécessaires sont dans le `context`, et le cas est signalé *Fictional case* / *Cas fictif*.
  - Les éléments marqués *(not from the slides)* ou *(in class)* dans la note sont utilisables. Les `[!question]` (points non tranchés par la note) ne le sont **pas**.
- **Couverture.** Chaque section À COUVRIR est testée par au moins une question, ou écartée avec un motif dans `coverage.skipped`. Pondérer l'effort selon ce que la note met en valeur : surlignages `==…==`, gras, tableaux récapitulatifs, formules isolées, callouts `[!warning]`.
- **Une question, une cible.** Chaque question vise une thématique (`theme`), une notion identifiable (`concepts`) et une compétence (`skill`). Pas de question fourre-tout.
- **Parties autonomes.** Chaque partie se passe **seule** : l'étudiant peut faire Concept un jour et Approfondir un autre, ou seulement l'une des deux.
  - Approfondir ne suppose pas d'avoir vu les questions Concept : le `context` ou l'énoncé rappelle ce qui est nécessaire.
  - Aucune question ne donne la réponse d'une autre, dans la même partie ou dans l'autre.
- **Difficulté honnête.**
  - Concept : un étudiant qui a lu et compris la note réussit.
  - Approfondir : un étudiant qui a seulement *mémorisé* la note échoue ; celui qui l'a *comprise* réussit sans rien savoir de plus.
- **Pas de piège gratuit.** La difficulté vient du fond, pas de la formulation :
  - pas de double négation ;
  - pas de « laquelle n'est PAS » en série (au plus 1 ou 2 par quiz, avec NOT en gras) ;
  - jamais « toutes les réponses ci-dessus » ni « aucune ».
- **Langue.** Celle de la note, termes techniques compris. Formulations courtes et précises.

## 2. Partie 1 — Concept : définitions et notions (`part: "core"`, ids A1…)

**Ce qu'on teste :**

- **Définitions** : reconnaître ou formuler la définition exacte, avec ses conditions (`define`, `recognize`).
- **Composants d'un cadre** : les éléments d'un framework, leur rôle, leur ordre ; ce qui augmente ou diminue une force, un effet, une variable (`recognize`).
- **Distinctions** : deux notions voisines que la note sépare, par ex. corporate vs competitive strategy, ATE vs effet individuel, MSE vs MAE (`distinguish`).
- **Hypothèses et conditions de validité** d'un résultat (`recognize`, `boundary` en version simple).
- **Lecture du message** d'un tableau ou d'une figure de la note : ce que la donnée *montre*, pas la donnée elle-même (`recognize`).
- **Application directe** d'une formule ou d'une règle vue dans la note (`apply`, `numeric`).

**Formats** : `single`, `multi`, `tf` sans justification, `numeric`, `open` court (1–2 pt, ≤ 40–60 mots).

**À éviter :**

- **Mémoire de chiffres, de dates ou de sources** (« quel % du S&P 500… », « qui a écrit… »). Exception : la note présente elle-même le chiffre ou l'auteur comme central (surligné, cité comme définition de référence), et même alors, préférer « que montre ce chiffre ».
- **Reprise mot pour mot** d'une phrase de la note où il suffit de reconnaître la tournure : reformuler.
- **Questions de vocabulaire pur** quand la notion a une substance testable.

## 3. Partie 2 — Approfondir : intuition et maîtrise (`part: "deep"`, ids B1…)

Chaque question exige **au moins une étape de raisonnement absente du texte** : transfert, combinaison, contre-exemple, prédiction. Si la réponse se trouve telle quelle dans la note, ce n'est pas une question Approfondir.

La partie se passe sans la partie Concept : une question ne renvoie jamais à « la question A3 » ni à un cas posé seulement en Concept.

### Patrons

| `skill` | Patron | Forme typique |
|---|---|---|
| `transfer` | Appliquer le cadre à une situation nouvelle | *Fictional case* : une entreprise, un marché ou un jeu de données inédit → diagnostic argumenté |
| `counterfactual` | « Et si… » : un paramètre change | « Si les coûts de changement de fournisseur chutaient, quelles forces bougeraient, dans quel sens, et pourquoi ? » |
| `spot-flaw` | Trouver la faille d'un raisonnement plausible | Un manager, un analyste ou un étudiant fictif avance un argument presque juste → identifier l'erreur et la corriger |
| `boundary` | Limites de validité | « Dans quel cas ce cadre ou cet estimateur donne-t-il une conclusion fausse ? Construis un exemple. » |
| `distinguish` | Concepts voisins, cas limites | Un cas où deux notions proches mènent à des conclusions différentes : laquelle s'applique, pourquoi |
| `mechanism` | Le pourquoi | Expliquer le mécanisme causal derrière un résultat que la note énonce sans le justifier en détail |
| `predict` | Sens ou ordre de grandeur, sans calcul lourd | « Que devient le biais de l'estimateur naïf si les traités ont un meilleur résultat potentiel ? » |
| `synthesize` | Croiser plusieurs sections | Une question qui ne se résout qu'en combinant deux parties de la note ; au moins une par quiz |
| `apply` (quantitatif) | Calcul en plusieurs étapes, avec piège conceptuel | Données dans le `context`, étape intermédiaire nécessaire, erreur conceptuelle classique dans les distracteurs |

### Formats

- **`open`** : 3–6 pt, ≤ 80–150 mots, avec barème. Format principal.
- **`tf` justifié** : 2–3 pt dont 1 pour le verdict. L'affirmation repose sur une **idée reçue** plausible, et la justification porte l'essentiel des points.
- **`single` / `multi` difficiles** : chaque distracteur est une erreur de raisonnement typique, pas une absurdité.
- **`numeric`** : pour les cours quantitatifs, tolérance explicite, unité précisée dans l'énoncé.

**Répartition** : au moins 50 % des points de la partie Approfondir en `open` ou en `tf` justifié.

### Exemples de calibrage

- **Mauvais (Concept déguisé)** : « List the five forces. » C'est de la restitution → Concept.
- **Bon** : *Fictional case.* Une plateforme de livraison de repas fait face à 3 restaurants partenaires qui pèsent 60 % des commandes, et les clients installent 2–3 applications concurrentes. « Which two forces most constrain its profitability, and what would a sound strategy target first? Justify with the drivers from the notes. »
- **Bon (`spot-flaw`)** : « An analyst says: *"PC shipments grew 15 % a year, so the PC industry is attractive."* What is wrong with this reasoning, and what analysis would settle the question? »
- **Bon (`predict`, quantitatif)** : « The step size is doubled on an $L$-smooth convex cost where $\gamma = 1/L$ was used. What can happen to the iterates, and why? »

## 4. Distracteurs, clé et feedback

- **Construction.** Chaque distracteur vient d'une erreur plausible :
  - confusion avec une notion voisine ;
  - inversion d'un sens ou d'une causalité ;
  - condition oubliée ;
  - sur-généralisation ;
  - vérité partielle ;
  - erreur de calcul typique.

  Il faut pouvoir écrire son `option_feedback` : « Tempting because…, but… ». Obligatoire pour **chaque** distracteur.
- **Homogénéité.** Options de longueur et de structure grammaticale comparables. La bonne réponse n'est ni systématiquement la plus longue ni la plus nuancée. Pas de mots absolus (« always », « never ») présents seulement dans les distracteurs.
- **Clé.** Varier la position de la bonne réponse, et l'équilibre vrai/faux (le validateur contrôle les deux).
- **Nombre d'options.**
  - `single` : 4 options, une seule défendable.
  - `multi` : 4–5 options, entre 1 et n−1 bonnes. L'énoncé dit *select all that apply*. La notation pénalise les cases fausses, donc tout cocher rapporte 0.
- **Explication.** `explanation` justifie la bonne réponse avec le raisonnement, pas seulement « see p. 12 ».
- **Pas de devinette par la forme.** Une option ne doit pas s'éliminer à partir de l'énoncé seul (elle contredit la question, ou décrit l'inverse de ce qui est demandé), ni se repérer par la structure :
  - dans un classement (SWOT, niveaux…), chaque option remplit toutes les cases ;
  - la bonne réponse n'est pas l'attribution majoritaire case par case ;
  - pas d'italique ou de gras qui signale le piège dans un vrai/faux.

## 5. Barèmes (`open` et justification des `tf`)

- **Critères.** De 2 à 5 critères **atomiques et observables** dans un texte, 1–2 pt chacun. Chaque critère porte sur une **idée** : « Identifies that high switching costs raise supplier power », pas « uses the word *switching* ».
- **Pas de points négatifs.** Pour une erreur de fond typique, rédiger le critère positivement : « Does not confuse X with Y; states that… ».
- **Réponse modèle.** `model_answer` coche **tous** les critères, respecte `max_words`, et reste rédigée comme une vraie bonne copie d'examen.
- **Limite de mots.** `max_words` réaliste : ~40–60 pour un `open` Concept, ~80–150 en Approfondir, ~40–60 pour une justification de `tf`.
- **Somme.** Les points des critères valent exactement `points`, ou `points − verdict_points` pour un `tf`.

## 6. Dimensionnement

Les suggestions viennent de `quiz.py extract`. Elles se calculent sur les **feuilles** : `###`, ou `##` sans `###`, non minces et non hors-examen.

- **Concept, par feuille** : `1 + ⌊mots/300⌋ + ⌊surlignages/2⌋ + ⌊blocs math/2⌋` questions, plafonné à 3.
  - Une feuille qui n'est qu'une liste de faits illustratifs sur un même thème peut fusionner avec ses voisines en une question `multi`.
  - Une feuille riche en formules ou en conditions mérite le plafond.
- **Approfondir** : `max(4, ⌈feuilles/2.5⌉, ⌈0.8 × ## substantiels⌉ + 1)` questions, dont au moins une `synthesize`.
- **Points.**
  - Concept : `single` ou `tf` = 1, `multi` = 2, `open` court = 2, `numeric` = 2.
  - Approfondir : `open` = 3–6, `tf` justifié = 2–3, `numeric` = 2–3, QCM difficile = 2.
  - Approfondir pèse **55–60 %** du total.
- **Durée.** Viser 45–75 min par semaine de cours (estimation affichée par `validate`). Au-delà, pour plusieurs semaines :
  - fusionner des questions Concept ;
  - garder au moins une question Approfondir par thématique ;
  - **ne jamais** abandonner une section sans la déclarer dans `coverage.skipped`.
- **Ordre.** Au sein de chaque partie, suivre l'ordre de la note, sauf la synthèse, placée en dernier.

## 7. Thématiques et mots-clés

Le tableau de bord suit la maîtrise par **thématique**, puis par **concept** (sous-thématique), d'un quiz à l'autre.

- **Thématiques (`themes`)** : environ une par section `##` de la note.
  - `id` en kebab-case anglais, `label` dans la langue de la note.
  - Ids **stables dans un même cours** : lancer `quiz.py themes "<dossier du cours>"` et réutiliser un id existant quand la thématique revient.
  - `concepts` : les sous-thématiques du thème. **Chaque concept est dans exactement un thème.**
  - `keywords` (optionnel) : quelques mots-clés propres au thème.
- **Chaque question a un `theme`.** Ses `concepts` appartiennent à ce thème ; seule une question `synthesize` peut en mobiliser d'autres (on lui donne le thème principal).
- **Mots-clés (`keywords`)** : 5–20 termes techniques centraux de la section.
  - Dans la langue de la note, tels qu'elle les écrit (`switching costs`, `estimateur naïf`).
  - Pas de mots vides ni de termes génériques (« analyse », « important », « modèle »).
  - Sans doublon, même à la casse près ; ≤ 60 caractères.

```json
"keywords": ["five forces", "buyer power", "switching costs", "industry attractiveness", "SWOT"],
"themes": [
  {"id": "five-forces", "label": "The Five Forces", "concepts": ["five-forces-buyer-power", "five-forces-rivalry"]},
  {"id": "swot-analysis", "label": "SWOT analysis", "concepts": ["swot-internal-external"]}
]
```

## 8. Format technique

**Markdown autorisé** dans `prompt`, `context`, `options[].text`, `explanation`, `option_feedback`, `model_answer` et `criterion` :

- paragraphes (un saut de ligne simple = retour à la ligne) ;
- `**gras**`, `*italique*`, `==surlignage==`, `` `code` `` ;
- listes `-` ou `1.` (un seul niveau) ;
- tableaux `| a | b |` avec ligne `|---|---|` ;
- math : `$…$` inline, `$$…$$` en bloc ;
- `\$` pour un signe dollar littéral.

**Interdit** (refusé par le validateur) :

- `![[…]]`, `[[…]]`, callouts `> [!…]` ;
- HTML ;
- images ;
- `\(` `\)` `\[` `\]` ;
- titres `#`.

**Échappement JSON** (erreur la plus fréquente) : dans `quiz.json`, **chaque backslash est doublé**.

| Voulu | À écrire dans le JSON |
|---|---|
| `$\frac{1}{N}$` | `"$\\frac{1}{N}$"` |
| `$\nabla f$`, `$\theta$`, `$\beta$`, `$\rho$` | `"$\\nabla f$"`, `"$\\theta$"`, `"$\\beta$"`, `"$\\rho$"` |
| `\$375 bn` | `"\\$375 bn"` |
| retour à la ligne | `"\n"` |

Un `\t`, `\b`, `\f`, `\r` ou `\n` non doublé devient silencieusement un caractère de contrôle. Le validateur le détecte.

**Identifiants :**

- **Questions** : `A1…` (core) puis `B1…` (deep), numérotés sans trou.
- **Options** : `a`, `b`, `c`…
- **Critères** : `r1`, `r2`…
- **Thématiques** : en kebab-case anglais, stables à travers les quiz d'un même cours (`five-forces`, `potential-outcomes`). Granularité : environ une par `##`. Réutiliser les ids de `quiz.py themes`.
- **Concepts** : en kebab-case anglais, stables à travers les quiz d'un même cours (`five-forces-buyer-power`, `naive-estimator-bias`). Granularité : environ une notion par `###`. Réutiliser les ids de `quiz.py concepts`.

**`source_ref`** : `{"heading": "Parent › Titre", "pages": "p12–14"}`.

- Le titre est tel qu'il apparaît dans la note, sans l'ancre `<sub>`.
- Un titre seul suffit s'il est unique dans la section.
- `heading` peut être une liste pour une question de synthèse.
- `pages` reprend l'ancre de la note.

## 9. Checklist finale (avant `render`)

- [ ] Chaque section À COUVRIR est couverte ou écartée avec motif ; les notions surlignées sont toutes testées.
- [ ] Concept : pas de question de pure mémoire de chiffres ou de sources ; aucune reprise mot pour mot.
- [ ] Approfondir : chaque question demande au moins une étape de raisonnement absente de la note ; au moins une `synthesize` ; au moins 50 % des points en `open` ou `tf` justifié ; 55–60 % du total.
- [ ] Chaque distracteur a son `option_feedback` ; pas de biais de position, de longueur ou vrai/faux ; aucune option éliminable par l'énoncé ou la structure.
- [ ] **Chaque partie se passe seule** : Approfondir ne suppose pas d'avoir vu les questions Concept.
- [ ] **Aucune question ne donne la réponse d'une autre** : le quiz complet est visible d'un coup. Une donnée recopiée dans le `context` ou l'énoncé d'Approfondir ne doit pas résoudre une question Concept.
- [ ] 5–20 `keywords` ; une thématique par section `##` environ, ids réutilisés via `quiz.py themes` ; chaque concept dans exactement un thème ; chaque question a son `theme`.
- [ ] Les paraphrases de la note restent exactes : ne pas transformer « de plus en plus d'entreprises reçoivent… » en « chaque entreprise reçoit de plus en plus… ».
- [ ] Chaque barème est fait de critères atomiques ; la réponse modèle les coche tous et respecte `max_words`.
- [ ] Aucune connaissance extérieure requise ; les cas fictifs sont signalés et contiennent toutes les données.
- [ ] Backslashs LaTeX doublés ; `validate` à 0 erreur.
