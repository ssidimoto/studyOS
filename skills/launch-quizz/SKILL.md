---
name: launch-quizz
description: Lance le serveur local course-quiz (tous les quiz EPFL) et ouvre le navigateur.
disable-model-invocation: true
---

Normalement, un hook du plugin studyOS (`hooks/launch-quizz-hook.sh`) intercepte `/launch-quizz` et lance le serveur sans appeler le modèle. Si tu lis ceci, le hook n'a pas fonctionné : lance `${CLAUDE_SKILL_DIR}/../../bin/launch-quizz` avec Bash et affiche uniquement sa sortie, sans rien ajouter.
