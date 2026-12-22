# Règles de rédaction

Cible : des notes qui **remplacent le cours** en révision. Quelqu'un qui n'a pas assisté au cours doit
pouvoir passer l'examen avec la note seule, sans rouvrir les slides — et **comprendre** ce qu'il
révise, pas seulement le retenir : les notions difficiles reçoivent un bloc d'intuition (§4).

## 1. Contrat de fidélité

**Autorisé** (et attendu — les slides sont souvent trop elliptiques telles quelles) :

- reformuler, réordonner, regrouper, restructurer ;
- expliciter une notation qui est définie ailleurs dans le même deck ;
- dérouler une étape de calcul que les slides sautent, quand elle découle **mécaniquement** de ce qui
  est écrit (passage à la ligne suivante d'une dérivation, simplification, substitution) ;
- énoncer l'intuition ou le « pourquoi » **quand le deck le donne**, même en une demi-phrase ;
- nommer une propriété qui est utilisée sans être nommée, si elle est écrite sur la slide ;
- **définir en une ligne un terme technique du cours que le deck utilise sans jamais l'expliciter**
  (jargon, acronyme, mot du domaine) — objectif : que quelqu'un qui ne connaît pas le terme comprenne
  la note sans rouvrir le cours ni chercher ailleurs. Sens standard du terme, pas une théorie ou un
  exemple construit autour ; marquer l'ajout comme extérieur au deck (ex. *« (not from the slides) »*
  ou un préfixe similaire), pour rester traçable en relecture d'examen ;
- **expliquer une notion difficile dans un callout `> [!example] Intuition`** (§4) : c'est le seul
  endroit de la note où entrent explications, exemples et analogies qui ne viennent pas du deck.

**Interdit** :

- hors des callouts Intuition et de la glose d'un terme non défini prévue ci-dessus, toute définition,
  théorème, exemple, chiffre, date, cas d'usage ou heuristique venant de connaissances externes au PDF ;
- les « en pratique… », « on utilise souvent… », « à retenir que dans l'industrie… » absents du deck ;
- étendre un résultat au-delà de ses hypothèses, généraliser un exemple en règle ;
- inventer une légende de figure, une unité, un axe non étiqueté.

**Slide trop elliptique pour être reconstruite sans inventer** → ne pas combler, signaler :

```markdown
> [!question] Slide p. 23 elliptique : la condition d'application de la formule n'est pas donnée.
```

## 2. Contrat de compression

**Écarter systématiquement** : contacts et emails, modalités de notation, planning, slides « agenda »
et « outline », pages de titre et de transition, remerciements, anecdotes, digressions, redites d'une
slide précédente, illustrations purement décoratives, exemples qui ne montrent aucun mécanisme nouveau.

**Exception unique** : les infos d'examen (date, format, closed book, pondération) → **une seule**
ligne, en tête de la première section du cours :

```markdown
> [!info] Examen : midterm 30 %, 1h30, QCM, closed book, 6 novembre.
```

**Garder intégralement** : définitions, énoncés et hypothèses, formules, conditions de validité,
dérivations, démonstrations (au moins le squelette), critères de décision, tableaux comparatifs,
exemples numériques travaillés, résultats de complexité, contre-exemples, pièges signalés en cours.

Une slide de contenu donne typiquement 1 à 3 lignes de note. Une slide de dérivation peut en donner
davantage : la densité suit le contenu, pas un quota.

## 3. Style

- Télégraphique et dense. Pas de phrases de liaison vides, pas de méta-commentaire
  (« cette slide montre… », « nous allons voir… », « en conclusion de ce chapitre… »).
- Ne jamais reformuler le titre juste en dessous du titre.
- Patron par concept : **énoncé / définition** → formule → intuition (celle du deck, dans le corps ;
  la nôtre, dans un callout Intuition si la notion est difficile — §4) → exemple (si le deck en donne un).
- **Faire ressortir l'essentiel, par tous les moyens de mise en page.** Une note relue la veille de
  l'examen doit livrer en diagonale ce qui compte : le lecteur doit voir où sont la définition, le
  résultat et le piège avant même de lire le paragraphe. Tout l'outillage est permis et attendu —
  `==surlignage==` (rendu nativement par Obsidian) sur ce que l'œil doit accrocher en premier,
  **gras** sur les termes-clés à leur première apparition et sur les résultats à retenir, *italique*
  pour une nuance ou une hypothèse, tableau dès qu'il y a comparaison ou classification, puce pour une
  énumération (pas pour du raisonnement continu), formule centrale isolée en `$$` plutôt que noyée
  inline, callout pour un piège ou l'idée-clé, `---` pour trancher entre deux blocs sans rapport.
- Hiérarchie d'emphase : `==surlignage==` > **gras** > *italique*. Le surlignage est le signal le plus
  fort, donc le plus rare — réservé à ce qu'on veut retrouver en trois secondes la veille de l'examen
  (définition centrale, formule à connaître, résultat-clé, piège), à raison d'un ou deux par section
  au plus. Il se pose sur l'énoncé lui-même, jamais sur une phrase entière ni sur un titre.
- Le critère est le **contraste**, pas la quantité : si tout est mis en valeur, plus rien ne ressort.
  Viser un point saillant par idée, pas un par ligne ; un paragraphe entier en gras ne met rien en
  valeur, il rend juste le paragraphe illisible.
- Callouts avec parcimonie : `> [!tip] Idée clé`, `> [!warning] Piège`, `> [!info]`,
  `> [!question]` pour un doute, `> [!example] Intuition` pour l'intuition ajoutée (§4). Jamais deux
  callouts qui se suivent.
- **Un paragraphe = une seule ligne physique.** Ne jamais couper une phrase par un retour à la ligne
  « de confort » à 80 ou 100 colonnes : Obsidian, avec son réglage par défaut (*Strict line breaks*
  désactivé), rend **chaque retour simple comme un vrai saut de ligne**, et la note s'affiche hachée
  en plein milieu des phrases. Même règle pour une puce (jamais de continuation indentée à la ligne
  suivante) et pour le corps d'un callout (une seule ligne `>` sous la ligne de titre, ou une puce
  `> - …` par idée quand il en porte plusieurs, comme le callout Intuition). Les seuls
  retours à la ligne du fichier séparent des blocs : paragraphes, puces, titres, lignes de tableau,
  `$$`, embeds et légendes. C'est l'éditeur qui gère le retour à la ligne visuel, pas le fichier.
- Titres : `#` pour la semaine, `##` par thème, `###` par sous-point. Pas de `####`.
- Ancres de page : `<sub>p12–14</sub>` en fin de titre `##` et `###` — volontairement discrètes, en
  indice et sans le « p. » en toutes lettres, pour ne pas concurrencer le titre. `(p. X)` reste en clair
  dans les légendes de figure, qui sont déjà une ligne à part en italique.

## 4. Intuition

Les slides donnent surtout des définitions et des formules ; la note doit aussi faire **comprendre**.
Chaque notion difficile à saisir reçoit donc un bloc d'intuition : explication en mots simples,
exemple chiffré, analogie… le moyen qui fait le mieux « tilt ».

**Quelles notions** — celles qu'on peut réciter sans les comprendre :

- formule dont la forme ne s'explique pas d'elle-même : rapport de pourcentages (élasticité), dérivée,
  signe ou valeur absolue, rapport de deux grandeurs marginales ;
- définition abstraite ou formelle : marginal vs moyen, utilité ordinale, coût d'opportunité ;
- condition d'optimalité : *pourquoi* la tangence, *pourquoi* l'égalisation à la marge ;
- résultat contre-intuitif : bien Giffen, produire à perte, profit économique < profit comptable ;
- paire facile à confondre : déplacement *le long de* vs *de* la courbe, rendements d'un facteur vs
  d'échelle, court terme vs long terme ;
- dérivation dont l'idée se perd dans l'algèbre : dire ce que le calcul établit et pourquoi il marche.

**Pas de bloc** pour une définition évidente, une énumération, une taxonomie, ni quand le deck donne
déjà l'intuition (elle reste alors dans le corps, sans doublon). La densité suit la difficulté, pas un
quota : pas un bloc par `###`, souvent un seul par notion difficile.

**Moyens** — en choisir un à trois, ceux qui servent le mieux la notion :

| Moyen | Exemple |
|---|---|
| **En mots** : la notion comme une question ou une phrase de tous les jours | élasticité = « si le prix monte de 1 %, de combien de % bouge la quantité ? » |
| **Exemple chiffré** : nombres ronds, calcul déroulé | prix +10 %, quantité −20 % → $\varepsilon = -2$ |
| **Exemple concret / analogie** | moyenne des notes vs note du prochain examen (marginal vs moyen) |
| **Pourquoi la formule a cette forme** | les % rendent l'élasticité sans unité, comparable entre biens |
| **Cas limites** | $\lvert \varepsilon \rvert = 0$ : on achète la même quantité quel que soit le prix |
| **Lecture du graphe** | ce que mesure la pente, ce qui se passe quand on se déplace |
| **Ce que ce n'est pas** | la confusion classique, et pourquoi elle est fausse |

**Forme** — un callout dédié, une puce par moyen, chaque puce sur une seule ligne :

```markdown
> [!example] Intuition
> - **In words** : …
> - **Example** : …
```

- Titre `Intuition`, éventuellement `Intuition — <notion>` si le callout couvre une notion précise
  parmi plusieurs ; libellés des puces dans la langue de la note.
- Callout non repliable : il doit se lire en diagonale avec le reste.
- Placé **juste après** la définition ou la formule qu'il éclaire (après l'exemple du deck s'il y en
  a un). Si un autre callout le touche déjà, le décaler d'un paragraphe, d'un tableau ou d'une figure :
  jamais deux callouts qui se suivent.
- Pas de `==surlignage==` dedans : le budget de surlignage reste au contenu du cours.

**Fiabilité** — le callout Intuition est la seule zone de la note hors contrat de fidélité ; il y
obéit à ses propres règles :

- **expliquer, ne pas étendre** : aucune définition, aucun théorème, aucune formule nouvelle que le
  lecteur devrait apprendre en plus du deck ; on éclaire ce qui y est, sans rien y ajouter à réviser ;
- **cohérent avec le deck** : mêmes notations, mêmes conventions de signe, mêmes hypothèses ; si
  l'intuition usuelle contredit le deck, suivre le deck ou lever un `[!question]` ;
- **réutiliser l'exemple du deck** quand il en a un (prolonger ses chiffres plutôt qu'en inventer) ;
- **chiffres inventés = illustratifs** : nombres ronds, jamais présentés comme des données réelles
  (pas de statistique, date, entreprise ou fait historique donnés comme vrais) ; **refaire chaque
  calcul** avant de l'écrire ;
- **court** : 1 à 4 puces ; s'il en faut plus, la notion mérite d'être découpée.

## 5. Math (rendu Obsidian)

- Inline `$…$`, display `$$…$$` **seuls sur leur ligne**, avec une ligne vide avant et après.
- Jamais `\(`, `\[`, ni `\begin{equation}`.
- Définir chaque symbole à sa première apparition si le deck le définit.
- Recopier les formules telles qu'elles sont au tableau/slide : mêmes notations, mêmes indices. Ne pas
  « améliorer » la notation du prof.
- Matrices et systèmes : `\begin{pmatrix}…\end{pmatrix}`, `\begin{cases}…\end{cases}` dans `$$`.

## 6. Langue

Langue des notes = langue du PDF. Les termes techniques restent dans leur forme d'usage
(*balanced*, *hedge*, *sunk cost*, *entangled*…), même dans une note en français.

## 7. Figures

Critère : **une image n'est incluse que si elle porte une information que le texte ne peut pas rendre.**

Inclure : circuits et diagrammes, graphes avec axes étiquetés, constructions géométriques, arbres de
décision, schémas de flux, tableaux de résultats denses, exemple numérique mis en page visuellement.

Exclure : photos, logos, pages de titre, illustrations décoratives, captures de listes à puces
(les retranscrire en texte), tout ce qu'une formule ou un tableau rend déjà.

Chaque figure porte une légende d'une ligne, reprise ou résumée des slides, avec l'ancre de page :

```markdown
![[QuantComp-W6-p12.png|550]]
*Fig. — Circuit de l'oracle $U_f$ : multiplications contrôlées $U_{a^{2^k}}$ (p. 12)*
```

## 8. Extrait modèle (ton et densité visés)

```markdown
# Week 4 — Simon's Algorithm

## Problème <sub>p2–4</sub>

Soit $f : \{0,1\}^n \to \{0,1\}^n$ telle que

$$
f(x) = f(y) \iff x = y \ \text{ou} \ x \oplus s = y
$$

pour un $s \in \{0,1\}^n$ inconnu, $s \neq 0$. **But** : déterminer $s$ avec le moins d'appels
possible à l'oracle.

- Classique : ==$O(2^n)$==
- Quantique : ==$O(n \cdot |\log \varepsilon|)$== pour une probabilité de succès $\ge 1 - \varepsilon$

### Algorithme classique <sub>p5</sub>

Tirer $q$ paires $(x^{(j)}, y^{(j)})$ ; si $f(x^{(j)}) = f(y^{(j)})$ alors $s = x^{(j)} \oplus y^{(j)}$.

$$
\mathbb{P}(\text{succès}) \le \frac{q}{2^n - 1}
$$

> [!tip] Idée clé
> L'oracle encode $f$ dans les **phases**, pas dans les probabilités ; c'est le second Hadamard qui
> transforme ces phases en amplitudes mesurables.
```

Ce qui fait la qualité de cet extrait : chaque ligne est de la charge utile, les formules sont dans la
notation du cours, l'intuition tient en une phrase, le surlignage ne tombe que sur le gain de
complexité — le résultat qu'on vient chercher dans cette section — et rien n'y figure qui ne vienne
des slides.

Bloc d'intuition visé (note en anglais, après la définition de l'élasticité-prix et sa formule) :

```markdown
> [!example] Intuition
> - **In words** : elasticity answers "if the price rises by 1 %, by how many % does the quantity demanded change ?" — $\varepsilon = -2$ means price +1 % → quantity −2 %.
> - **Example** : coffee from 2 to 2.20 CHF (+10 %), cups sold from 100 to 80 (−20 %) → $\varepsilon = -20\,\% / 10\,\% = -2$ : elastic demand.
> - **Why percentages** : the raw slope (−20 cups / 0.20 CHF = −100 cups per CHF) changes with the units (cups or litres, CHF or cents) and can't be compared across goods ; in % the units cancel, so the elasticities of coffee and of cars compare directly.
```

Chaque puce apporte ce que la définition seule ne donne pas : le sens en une phrase, un calcul qu'on
peut refaire, la raison d'être de la forme de la formule. Les chiffres sont ronds et vérifiés, la
notation est celle du deck.
