#!/usr/bin/env bash
# Intercepte /launch-quizz : lance le serveur course-quiz et bloque le prompt (aucun appel au modèle).
# Branché sur UserPromptSubmit (texte brut) et UserPromptExpansion (commande slash) ; n'agit que sur
# /launch-quizz ou /studyOS:launch-quizz.
input=$(cat)
cmd=$(jq -r '.command_name // empty' <<<"$input")
cmd=${cmd#/}
prompt=$(jq -r '.prompt // empty' <<<"$input")
if [[ "${cmd#studyOS:}" != "launch-quizz" && ! "$prompt" =~ ^[[:space:]]*/(studyOS:)?launch-quizz[[:space:]]*$ ]]; then
  exit 0
fi
out=$("$(dirname "${BASH_SOURCE[0]}")/../bin/launch-quizz" 2>&1)
jq -n --arg r "$out" '{decision: "block", reason: $r}'
