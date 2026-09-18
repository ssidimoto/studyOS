---
name: stop-quizz
description: Arrête le serveur local course-quiz lancé par /launch-quizz.
disable-model-invocation: true
---

Normalement, un hook du plugin studyOS (`hooks/stop-quizz-hook.sh`) intercepte `/stop-quizz` et arrête le serveur sans appeler le modèle. Si tu lis ceci, le hook n'a pas fonctionné : lance `${CLAUDE_SKILL_DIR}/../../bin/stop-quizz` avec Bash et affiche uniquement sa sortie, sans rien ajouter.
