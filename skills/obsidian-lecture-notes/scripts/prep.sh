#!/usr/bin/env bash
# Prépare un PDF de cours : texte page par page + outline.
# Usage: prep.sh <fichier.pdf> [dossier_de_travail] [--render [dpi]]
#   --render : rend aussi chaque page en PNG (lent : ~1 s/page). Inutile en temps normal,
#              la lecture visuelle se fait avec l'outil Read sur le PDF, et les figures
#              avec figure.py page par page.
set -euo pipefail

pdf=${1:?usage: prep.sh <fichier.pdf> [dossier_de_travail] [--render [dpi]]}
[[ -f $pdf ]] || { echo "PDF introuvable: $pdf" >&2; exit 1; }
shift

base=${CLAUDE_SCRATCHPAD_DIR:-${TMPDIR:-/tmp}}
render=0
dpi=150
while [[ $# -gt 0 ]]; do
  case $1 in
    --render) render=1; [[ ${2:-} =~ ^[0-9]+$ ]] && { dpi=$2; shift; } ;;
    *) base=$1 ;;
  esac
  shift
done

for tool in pdfinfo pdftotext; do
  command -v "$tool" >/dev/null || { echo "Outil manquant: $tool (paquet poppler-utils)" >&2; exit 1; }
done

stem=$(basename "${pdf%.*}" | tr ' ' '_')
out="$base/lecture-notes/$stem"

rm -rf "$out"
mkdir -p "$out/text"

pdfinfo "$pdf" > "$out/info.txt"
pages=$(awk '/^Pages:/ {print $2}' "$out/info.txt")

pdftotext -layout "$pdf" - | awk -v dir="$out/text" '
  BEGIN { RS = "\f"; n = 0 }
  { n++; printf "%s", $0 > sprintf("%s/page-%03d.txt", dir, n) }
'
# pdftotext ajoute un saut de page final : supprimer la page vide en trop
last=$(printf '%s/text/page-%03d.txt' "$out" $((pages + 1)))
[[ -f $last ]] && rm -f "$last"

if [[ $render -eq 1 ]]; then
  mkdir -p "$out/pages"
  pdftoppm -png -r "$dpi" "$pdf" "$out/pages/p"
  # pdftoppm ne pade pas toujours sur 3 chiffres : uniformiser en page-NNN.png
  for f in "$out"/pages/p-*.png; do
    n=${f##*/p-}; n=${n%.png}
    mv "$f" "$(printf '%s/pages/page-%03d.png' "$out" "$((10#$n))")"
  done
fi

echo "PDF      : $pdf"
echo "Pages    : $pages"
echo "Travail  : $out"
echo "Texte    : $out/text/page-NNN.txt"
[[ $render -eq 1 ]] && echo "Rendus   : $out/pages/page-NNN.png ($dpi dpi)"
echo
echo "page | chars | première ligne"
echo "-----+-------+---------------"
for f in "$out"/text/page-*.txt; do
  n=${f##*page-}; n=${n%.txt}
  chars=$(wc -c < "$f" | tr -d ' ')
  head=$(grep -m1 -v '^[[:space:]]*$' "$f" 2>/dev/null | sed 's/^[[:space:]]*//' | cut -c1-70 || true)
  printf '%4s | %5s | %s\n' "$n" "$chars" "$head"
done
