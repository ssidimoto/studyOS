#!/usr/bin/env bash
# Intercepte /stop-quizz : arrête le serveur course-quiz et bloque le prompt (aucun appel au modèle).
# Branché sur UserPromptSubmit (texte brut) et UserPromptExpansion (commande slash) ; n'agit que sur
# /stop-quizz ou /studyOS:stop-quizz.
input=$(cat)
cmd=$(jq -r '.command_name // empty' <<<"$input")
cmd=${cmd#/}
prompt=$(jq -r '.prompt // empty' <<<"$input")
if [[ "${cmd#studyOS:}" != "stop-quizz" && ! "$prompt" =~ ^[[:space:]]*/(studyOS:)?stop-quizz[[:space:]]*$ ]]; then
  exit 0
fi
out=$("$(dirname "${BASH_SOURCE[0]}")/../bin/stop-quizz" 2>&1)
jq -n --arg r "$out" '{decision: "block", reason: $r}'
