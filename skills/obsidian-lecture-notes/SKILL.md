---
name: obsidian-lecture-notes
description: Génère des notes Markdown Obsidian à partir d'un PDF de cours (slides ou polycopié) — une section "# Week N" dense, structurée, avec les figures qui portent vraiment de l'information et des blocs d'intuition (explications, exemples chiffrés, analogies) pour les notions difficiles. À utiliser pour toute demande de notes ou de résumé de cours, de conversion de slides PDF en note, de mise à jour du Notes.md d'un cours EPFL, ou pour ajouter de l'intuition / des explications / des exemples à des notes de cours existantes.
---

# Notes de cours Obsidian à partir d'un PDF

Objectif : produire des notes qui **remplacent le cours** pour réviser l'examen. Tout le contenu utile,
zéro blabla, aucune invention dans le contenu du cours — et, pour chaque notion difficile à saisir,
un bloc `> [!example] Intuition` (explication en mots simples, exemple chiffré, analogie…) pour
**comprendre** les définitions et les formules, pas seulement les retenir. Les règles rédactionnelles
détaillées sont dans `writing-rules.md` — **les lire avant d'écrire la moindre ligne de note**.

## Entrées

| Entrée | Obligatoire | Défaut |
|---|---|---|
| Chemin du PDF | oui | — |
| Numéro de semaine | non | `max(# Week N)` du `Notes.md` existant `+ 1`, à confirmer avec l'utilisateur |
| Plage de pages | non | tout le PDF |
| URL Moodle des slides | non | omise |

## Chemins (dérivés du chemin du PDF)

Pour un PDF `~/Documents/EPFL/<Année>/<Cours>/*.pdf` (ex. `EPFL/Ma1/Micro/Micro_Ch1_Intro.pdf`) :

- vault : `~/Documents/obsidian-repo`
- note : `<vault>/My very Big Second Brain/EPFL/<Année>/<Cours>/Notes.md`
- figures : `<vault>/attachments/<Cours>/`
- MOC : `<vault>/Index & MOCs/NNNN <Cours> MOC.md`

Si le PDF est hors de `EPFL/<Année>/<Cours>/`, demander l'année et le nom du cours avant de continuer.
Si plusieurs notes existent déjà dans le dossier du cours (`First Part.md`, `Second part.md`…),
demander laquelle compléter plutôt que d'en créer une nouvelle.

## Workflow

### 1. Préparation

```bash
SKILL="${CLAUDE_SKILL_DIR}"
bash $SKILL/scripts/prep.sh <pdf.pdf> <dossier_scratchpad>
```

Produit `text/page-NNN.txt` (une page par fichier), `info.txt`, et imprime un **outline**
`page | chars | première ligne` — la carte du deck, qui sert à repérer d'un coup d'œil les pages
administratives (peu de texte, titres « Outline », « Questions ? »). Moins d'une seconde pour 100
pages. `--render [dpi]` ajoute des PNG de toutes les pages : inutile en temps normal (~1 s/page),
la lecture visuelle passe par l'outil Read et les figures par `figure.py`.

### 2. Lecture

1. Lire l'outline + les fichiers `text/page-*.txt` (rapide) : structure du deck, repérage des pages
   administratives ou vides.
2. Lire ensuite le PDF **visuellement** avec l'outil Read (paramètre `pages`, lots de 20 max :
   `"1-20"`, `"21-40"`, …). Obligatoire : l'extraction texte casse les formules, perd les indices
   et exposants, et ignore totalement les figures. Ne sauter que les pages que l'outline montre
   comme vides ou purement administratives.

### 3. Plan de la note (avant d'écrire)

Établir, dans le scratchpad ou en tête de réponse :

- mapping `## section` → plage de pages ;
- liste des figures retenues, avec en une ligne *pourquoi* l'image est nécessaire ;
- liste des pages écartées, avec le motif (agenda, transition, contact, redite…) ;
- liste des notions qui recevront un bloc Intuition (critères : `writing-rules.md` §4), avec pour
  chacune le moyen choisi (en mots, exemple chiffré, analogie, lecture de graphe…).

### 4. Figures

Pour chaque figure retenue :

```bash
python3 $SKILL/scripts/figure.py <pdf.pdf> --page 17 --trim \
  --out "<vault>/attachments/<Cours>/<Cours>-W<n>-p17.png"
# cadrage optionnel : --crop top|bottom|left|right|tl|tr|bl|br|center  ou  --crop 0.05,0.3,0.95,0.8
# --trim détoure les marges, --dpi 200 par défaut, largeur plafonnée à 1600 px
```

Nommage : `<Cours>-W<semaine>-p<page>.png` (suffixe `-b`, `-c`… si plusieurs figures sur une page).
Embed : `![[<nom>.png|550]]` suivi d'une ligne de légende. Vérifier le PNG produit avec l'outil Read
avant de l'intégrer — un cadrage raté se voit immédiatement.

### 5. Écriture

- `Notes.md` absent → le créer avec l'en-tête du vault :

  ```markdown
  tags:
  links [[NNNN <Cours> MOC]]

  ---
  ```

  puis créer le MOC `Index & MOCs/NNNN <Cours> MOC.md` (prendre le **prochain numéro libre** de la
  série `02xx`) avec l'en-tête `tags:` / `links [[0200 Studies MOC|Studies]]` / `---` / `# Part 1` /
  `- [[<chemin complet>/Notes|Notes]]`.
- `Notes.md` présent → **append** de la section en fin de fichier. Ne jamais réécrire ni réordonner
  les semaines existantes. Si `# Week N` existe déjà, demander : compléter, remplacer, ou changer de
  numéro.

Les blocs Intuition s'écrivent en même temps que le reste, juste après la définition ou la formule
qu'ils éclairent (`writing-rules.md` §4).

Forme de la section :

```markdown
# Week N — <Titre du chapitre>
[slides](<url si fournie>)

## <Thème> <sub>p3–9</sub>

### <Sous-point> <sub>p5</sub>
…

![[Micro-W1-p17.png|550]]
*Fig. — <légende reprise des slides> (p. 17)*
```

### 6. Vérification automatique

```bash
python3 $SKILL/scripts/check.py "<chemin de Notes.md>"
```

Vérifie que chaque `![[figure]]` existe dans le vault, que les `$$` sont appariés, qu'il ne reste ni
placeholder ni `\(`/`\[`, que la hiérarchie des titres tient, qu'aucun callout n'en suit directement
un autre et qu'aucun callout Intuition ne contient de surlignage ; il compte aussi les blocs Intuition.
Code de sortie ≠ 0 s'il reste une erreur. Corriger ce qui est signalé et relancer jusqu'à 0 erreur, 0 avertissement.

### 7. Relecture — obligatoire, avant le rapport

`check.py` ne juge que la syntaxe. Relire ensuite **la note telle qu'elle a été écrite**, avec
l'outil Read — pas de mémoire de ce qu'on croit avoir écrit — et passer les cinq contrôles
ci-dessous. Toute anomalie se corrige immédiatement, puis on relance `check.py`.

**Couverture** — reparcourir l'outline du deck page par page : chaque page doit être soit tracée
dans la note, soit dans la liste des pages écartées avec son motif ; aucune page ne reste dans un
entre-deux. Vérifier nommément qu'aucune définition, formule, hypothèse, condition de validité,
dérivation, exemple chiffré, contre-exemple ni piège signalé en cours n'est passé à la trappe.

**Clarté** — la note doit se lire sans rouvrir le PDF : chaque symbole est défini à sa première
apparition, chaque énoncé porte ses hypothèses, aucun renvoi flou (« comme vu plus haut »,
« cf. slide ») sans ancre de page. Une phrase qui n'est compréhensible que parce qu'on vient de
lire la slide est à réécrire. Traquer aussi le jargon du cours utilisé mais jamais défini par le
deck (acronyme, terme technique) : lui donner sa définition standard en une ligne, marquée comme
extérieure au deck (voir `writing-rules.md` §1) — sans quoi la note ne se suffit pas à elle-même.

**Rédaction** — repasser `writing-rules.md` : densité télégraphique, zéro phrase de liaison vide ni
méta-commentaire, gras sur les termes-clés à leur première apparition, pas de titre reformulé juste
en dessous de lui-même, aucune connaissance extérieure au PDF hors des callouts Intuition et des
gloses marquées. Contrôler aussi la **saillance** :
section par section, l'information essentielle — définition, résultat, condition, piège — doit se
repérer en diagonale grâce à la mise en page (`==surlignage==`, gras, tableau, formule isolée,
callout) ; vérifier que chaque section porte bien son ou ses deux surlignages, et pas davantage ; à
l'inverse, traquer la mise en valeur inflationniste qui aplatit tout.

**Mise en page** — d'abord le piège le plus visible dans Obsidian : **aucun retour à la ligne au
milieu d'un paragraphe, d'une puce ou d'un corps de callout** (règle détaillée dans
`writing-rules.md` §3 — un retour simple y est rendu comme un saut de ligne). `grep -n '^[[:space:]]'`
sur la note ne doit sortir que des sous-puces volontaires. Ensuite : hiérarchie `#` / `##` / `###`
cohérente et sans `####` ; ancres `<sub>pX–Y</sub>` sur tous les `##` et `###` ; `$$` seuls sur leur
ligne, ligne vide avant et après ; tableaux bien formés et alignés avec leur en-tête ; chaque figure
suivie de sa légende `*Fig. — … (p. X)*` ; jamais deux callouts consécutifs. Revoir aussi chaque PNG
produit avec Read : cadrage correct, rien de tronqué, légende fidèle à la slide.

**Intuition** — chaque notion du plan a son bloc, et aucune notion difficile n'en manque (relire la
note en se demandant à chaque définition ou formule : « pourrait-on la réciter sans la
comprendre ? »). Pour chaque bloc : il apporte quelque chose que la définition ne dit pas (pas une
paraphrase) ; chaque chiffre est **recalculé** ; notation, signes et hypothèses sont ceux du deck ;
rien de nouveau à apprendre n'y est introduit ; il ne fait pas doublon avec une intuition que le deck
donne déjà ; 1 à 4 puces, une ligne chacune.

### 8. Rapport

Rapporter en quelques lignes : fichier écrit, sections ajoutées, figures créées, pages écartées et
pourquoi, notions dotées d'un bloc Intuition, doutes `[!question]` levés, et ce que la relecture a
corrigé au passage.

## Ajouter l'intuition à des semaines déjà écrites

Quand l'utilisateur demande d'enrichir une note existante (« ajoute de l'intuition / des exemples à
mon cours de… »), sans nouveau PDF à traiter :

1. Lire avec Read **toutes** les semaines visées (par défaut, toute la note) ; ouvrir le PDF d'une
   semaine en cas de doute sur une notation ou une convention du deck.
2. Dresser la liste des notions à éclairer et le moyen choisi pour chacune (`writing-rules.md` §4).
3. **Insérer uniquement des callouts Intuition**, sans modifier une seule ligne existante — c'est la
   seule exception à « ne jamais réécrire les semaines existantes ». Garder une copie de la note
   dans le scratchpad avant d'écrire, puis vérifier que le diff ne contient que des ajouts.
4. Étapes 6 à 8 : `check.py`, relecture (contrôles **Intuition** et **Mise en page**), rapport
   (notions couvertes, semaine par semaine).

## Garde-fous

- Ne rien écrire hors de : la fin de `Notes.md`, le MOC du cours, `attachments/<Cours>/` — plus, sur
  demande explicite, des callouts Intuition insérés dans les semaines existantes.
- Aucune connaissance externe dans la note hors des callouts Intuition et des gloses marquées : voir
  le contrat de fidélité de `writing-rules.md`.
- Le vault est un dépôt git — ne jamais faire de commit sans demande explicite.
