"use strict";
/* course-quiz — navigator.js (STUB posé par la fondation, à remplacer par l'agent « navigateur », demande 8) :
   petite vue à droite de la page d'un quiz et de sa correction — grille de pastilles numérotées, une par question
   (répondue / non répondue pendant le quiz ; vert, ambre, rouge, violet selon les points dans la correction), clic =
   défilement jusqu'à la question. Branchements prévus, déjà posés par app.js :
     - conteneur vide  aside#qnav.qnav  à droite de  div.qmain  (dans div.qlayout) ;
     - événements  CQ.on("take:update", {quiz, part, questions, answered, draft})  et
                   CQ.on("results:update", {attempt, quiz, questions, job}) ;
     - CQ.nav (cours, quiz, URL) pour les liens. Style : navigator.css. */
