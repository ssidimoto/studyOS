"""Génération de quiz en content_style 2 : plus d'image des slides, explication complète.

Couvre : champ `content_style` (skeleton, validate), lint « slides » et « explication » (erreurs seulement avec
lint=True ET content_style 2, avertissements sinon, jamais d'erreur sur le chemin serveur), rendu sans « Model answer »,
CLI `quiz.py validate`, durcissement de `check_label`, non-régression sur les quiz réels (copie, lecture seule).

    python3 -m unittest discover -s tests -p 'test_content_style.py'
"""
import copy
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import quizlib as ql  # noqa: E402
import render as rd  # noqa: E402
import serve  # noqa: E402
import test_quiz as base  # noqa: E402

SCRIPTS = HERE.parent / "scripts"
QUIZ_PY = SCRIPTS / "quiz.py"
SLIDE_PROMPT = ("A bar chart on the slides compares a cost leader with potential competitors that all sell at the same price, "
                "showing the costs and the margin per unit. What does the chart show about the cost leader?")


def q_by_id(quiz, qid):
    return next(q for q in quiz["questions"] if q["id"] == qid)


def rubric_holder(q):
    return q["answer"]["justify"] if q["type"] == "tf" else q["answer"]


def style2_quiz():
    """Fixture propre en content_style 2 : l'explication des questions à barème reprend la réponse modèle (donc plus longue)."""
    quiz = base.fixture()
    quiz["content_style"] = 2
    for q in quiz["questions"]:
        if q["type"] in ("open", "tf") and ql.rubric_max(q) > 0:
            q["explanation"] = q["explanation"] + " " + rubric_holder(q)["model_answer"]
    return quiz


def lint_messages(quiz, **kw):
    errors, warnings, _ = ql.validate(quiz, None, check_note=False, **kw)
    return errors, warnings


def only_lint(msgs, tag="lint "):
    return [m for m in msgs if tag in m]


def run_cli(*args):
    return subprocess.run([sys.executable, str(QUIZ_PY), *args], capture_output=True, text=True, timeout=60)


class TestCheckLabel(unittest.TestCase):
    VALID = ("W01", "W01-W02", "W01-W07-terms", "W01-W11-weak", "W08-W11-terms", "W01-W03-W05", "W01-v2", "W02-v10",
             "mon-quiz", "Week 3 draft", "Révision", "slides2", "my-slides", "x" * ql.MAX_LABEL)
    INVALID = ("a/slides", "x/../y", "..", ".", "../../etc", "/abs", "slides/../W01", "a\\b", "a\x00b", "a\nb", "a\tb", "",
               "   ", "W01 ", " W01", "W01.", "x" * (ql.MAX_LABEL + 1), "!!!", "…", None, 3, ["W01"], b"W01",
               "slides\u200b", "W01\u200b", "\u202eW01", "W\u00a001", "W01\u2028", "W01\ufeff", "a\u200db")
    RESERVED = ("slides", "SLIDES", "Slides", ".trash", ".hidden", ".cheatsheet-history", "cheatsheet", "Cheatsheet-W01")

    def test_valid_labels_pass(self):
        for label in self.VALID:
            self.assertEqual(ql.check_label(label), label)

    def test_path_tricks_refused_as_invalid(self):
        for label in self.INVALID:
            with self.assertRaises(ValueError, msg=repr(label)) as cm:
                ql.check_label(label)
            self.assertIn("invalide", str(cm.exception), repr(label))

    def test_reserved_names_still_reported_as_reserved(self):
        for label in self.RESERVED:
            with self.assertRaises(ValueError, msg=label) as cm:
                ql.check_label(label)
            self.assertIn("réservé", str(cm.exception))

    def test_reservation_cannot_be_bypassed_with_a_separator(self):
        """« a/slides », « x/../slides », « slides/ » : refusés (un seul composant exigé), jamais acceptés comme quiz."""
        for label in ("a/slides", "x/../slides", "slides/", "./slides", "a/.trash", "a/../.trash", "cheatsheet/x"):
            with self.assertRaises(ValueError, msg=label):
                ql.check_label(label)

    def test_is_reserved_label_unchanged(self):
        """is_reserved_label reste le test d'un NOM de dossier (scan, index) : « », None et les entiers ne sont pas réservés."""
        for label in ("", None, 3, "W01"):
            self.assertFalse(ql.is_reserved_label(label), repr(label))
        self.assertTrue(ql.is_reserved_label("Slides"))

    def test_slot_and_skeleton_refuse_invalid_labels_without_writing(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        course = tmp / "Ma1" / "X"
        before = sorted(p.relative_to(tmp) for p in tmp.rglob("*"))
        for label in ("a/slides", "x/../y", "../../out", "a\x00b", ".."):
            with self.assertRaises(ValueError, msg=repr(label)):
                ql.slot(course, [1], label, tmp)
            with self.assertRaises(ValueError, msg=repr(label)):
                ql.skeleton(course, base.NOTE, [1], label=label, root=tmp, vault=HERE)
        self.assertEqual(sorted(p.relative_to(tmp) for p in tmp.rglob("*")), before)       # rien n'a été créé
        self.assertEqual(ql.slot(course, [1], "Week 3 draft", tmp)["label"], "Week 3 draft")
        for w, expected in (([1], "W01"), ([1, 2], "W01-W02"), ([1, 3, 5], "W01-W03-W05")):
            self.assertEqual(ql.slot(course, w, None, tmp)["label"], expected)

    def test_cli_refuses_invalid_label(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        course = tmp / "Ma1" / "X"
        for label in ("a/slides", "x/../y"):
            res = run_cli("slot", str(course), "--week", "1", "--label", label, "--root", str(tmp))
            self.assertNotEqual(res.returncode, 0, label)
            self.assertIn("invalide", res.stderr + res.stdout)
        self.assertEqual(list(tmp.rglob("*")), [])


class TestContentStyleField(unittest.TestCase):
    def test_skeleton_writes_content_style_2(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        quiz, _ = ql.skeleton(tmp / "Ma1" / "Test", base.NOTE, [1], language="en", root=tmp, vault=HERE)
        self.assertEqual(quiz["content_style"], 2)
        self.assertIs(type(quiz["content_style"]), int)
        keys = list(quiz)
        self.assertLess(keys.index("language"), keys.index("content_style"))
        self.assertLess(keys.index("keywords"), keys.index("themes"))
        self.assertLess(keys.index("themes"), keys.index("concepts"))
        errors, _, _ = ql.validate(quiz, None, check_note=False, lint=True)
        self.assertFalse([e for e in errors if "content_style" in e], errors)
        self.assertTrue(ql.is_style2(quiz))

    def test_valid_values(self):
        for value in (None, 1, 2):
            quiz = base.fixture()
            if value is not None:
                quiz["content_style"] = value
            errors, _ = lint_messages(quiz)
            self.assertEqual(errors, [], value)
        quiz = base.fixture()
        quiz["content_style"] = None                       # null JSON = absent
        self.assertEqual(lint_messages(quiz)[0], [])

    def test_invalid_values_are_errors_only_with_lint(self):
        """Valeur inconnue : erreur dans `quiz.py validate` (lint=True), simple avertissement ailleurs, pour qu'un « 2 » en
        chaîne ou un futur 3 ne rende jamais un quiz injouable (422) ; le quiz est alors traité comme un ancien quiz."""
        for value in ("2", 2.0, 3, 0, -1, True, False, [2], {"v": 2}):
            quiz = base.fixture()
            quiz["content_style"] = value
            errors, warnings = lint_messages(quiz, lint=True)
            self.assertTrue(any("content_style" in e for e in errors), (value, errors))
            errors, warnings = lint_messages(quiz)
            self.assertEqual(errors, [], value)
            self.assertTrue(any("content_style" in w for w in warnings), (value, warnings))
            self.assertFalse(ql.is_style2(quiz))

    def test_is_style2(self):
        self.assertTrue(ql.is_style2({"content_style": 2}))
        for quiz in ({}, {"content_style": 1}, {"content_style": "2"}, {"content_style": True}, {"content_style": 2.0}, None, [], "x"):
            self.assertFalse(ql.is_style2(quiz), quiz)

    def test_student_view_keeps_the_flag(self):
        self.assertEqual(ql.student_view(style2_quiz())["content_style"], 2)
        self.assertNotIn("content_style", ql.student_view(base.fixture()))


class TestLintSlides(unittest.TestCase):
    POSITIVES = (
        SLIDE_PROMPT,                                                             # w04 A5, la question à l'origine de la demande
        "Which statements about the slides' examples of cost-advantage sources are correct? Select all that apply.",
        "Which force is positive on the lecture slide?",
        "According to the lecture slides, what is a core competence?",
        "Slide 12 shows a cost curve. What does it imply?",
        "As shown on the slides, the leader keeps a margin.",
        "As shown in the figure, costs fall with volume.",
        "as shown in the lecture, the market is a duopoly",
        "How does the cost leader's position appear in the course chart?",          # w01-w07-terms A40
        "In the course's figure, what are these two initiatives?",                  # w01-w11-weak A22
        "In the course’s figure, what are these two initiatives?",                  # apostrophe typographique
        "Statement: in Porter's generic value chain (the figure of the course), each support activity is attached to one primary one.",
        "Based on the R output and figure in the course (life expectancy in years on GDP per capita), which intercept is right?",
        "Which statements match the notes' picture of machine learning among neighbouring fields?",     # ml A3
        "The note reproduces a chart of the average return on equity by industry. Which sector leads?",  # w02 A1
        "The note plots US business bankruptcy filings from 2002 to 2011.",
        "Four losses of the residual e, plotted in the notes: least squares, absolute…",
        "In the SWOT figure, internal analysis and environmental assessment converge. On what?",        # w01-w07-terms A6
        "Answer the CEO using the performance-curve figure (types of change) and Lewin's stages.",       # w11 B6
        "On the figure, which firm has the lowest unit cost?",
        "In the lecture figure, which curve is steeper?",
        "The chart above shows three firms.",
        "Based on the figure below, which firm is the cost leader?",
        "La figure du cours montre la chaîne de valeur : quelle activité est de soutien ?",
        "Sur la diapo 12, quelle force est positive ?",
        "Dans les slides, quel exemple illustre la différenciation ?",
        "Quelle courbe est tracée dans le graphique du cours ?",
        "Que montre la figure ci-dessous ?",
        "La figure du cours de la semaine 3 montre la chaîne de valeur : quelle activité est de soutien ?",
        "Le schéma du cours de stratégie représente cinq forces : laquelle est ajoutée par Internet ?",
        # « slides » nom suivi d'un mot de direction : ce n'est pas le verbe « to slide »
        "Use the slides to answer: which force is strongest?",
        "Compare the lecture slides to the notes.",
        "According to the slides up to week 4, which force is positive?",
        "On the slides to the left, the leader has a lower cost.",
        "See the slides over the break, then answer.",
        # figures et pages numérotées, position sur la page
        "Which curve is shown on p. 12 of the lecture?",
        "As shown on page 12, the leader keeps a margin.",
        "Look at Figure 3 in the notes and say which model fits better.",
        "In Figure 2, which firm has the largest margin?",
        "In Fig. 2, which firm leads?",
        "Which of the following does the graph on the left show?",
        "Dans le graphique de droite, quelle entreprise gagne ?",
        "Use the following figure to find the leader.",
        "Using the performance figure and the cost curve, decide.",
        "Prepare the slides for the exam.",
        # renvois en minuscules, sans article, ou sans les mots « slide » / « Figure »
        "As shown in figure 3, which firm leads?",
        "See figure 3 for the data.",
        "Which firm leads in figure 3?",
        "Refer to figures 3 and 4 and say which firm leads.",
        "The figure shown in lecture 3 displays a Lorenz curve. Which household is richest?",
        "The graph presented in class shows the demand of a monopolist. What is the elasticity at the midpoint?",
        "As seen in class, the firm sets its price above marginal cost.",
        "As shown in notes, the firm sets its price above marginal cost.",
        "As in the lecture, the firm sets its price above marginal cost.",
        "Sur le schéma, quel acteur domine ?",
        "Dans le diagramme, quelle force est la plus forte ?",
        "Sur la figure, que représente l'axe horizontal ?",
        "Dans le graphique, que représente l'axe horizontal ?",
        # « slide » nom suivi d'un relatif, d'un numéro ou d'un sujet : jamais le verbe « to slide »
        "Which conclusion does the summary slide that compares the two firms support?",
        "Slide one shows a cost curve. What does it imply?",
        "On the last slide the professor shows a cost curve. Which firm leads?",
        "Each slide the professor shows is a figure of the course. Which one covers the Five Forces?",
    )
    NEGATIVES = (
        "The iterates slide into the saddle point, so only the second weight moves.",       # verbe « to slide » (ml B9)
        "As the price falls, the demand curve slides to the left. Why?",
        "The firm's position slides down the learning curve.",
        "FIAT's net profit returned to positive figures after 2013.",                       # « figures » = des chiffres
        "The phase table is rounded; for 2017 the detailed figures are Lenovo 15.2 % and Apple 14.8 %.",
        "Course figures, airlines 2013. Unit cost = total cost ÷ ASK.",
        "Dell's curve is drawn against the dominant desktop players.",                      # « curve » nu : concept du cours
        "Which description of that value curve is correct?",
        "Step 2 draws the value curve of the new offer, to compare it with the industry's.",
        "On the graph of f, which point is a minimum?",                                      # théorie des graphes / maths
        "In the graph G, find the shortest path from u to v.",
        "Draw a class diagram for the library system.",                                      # diagramme de classes UML
        "The course describes five forces. Which one is added by the Internet?",
        "The notes mention Porter's article. Which two forces does it rank first?",
        "Which of these is an image benefit of helping patients?",
        "A manager says the chart shows growth, so the market is attractive. What is wrong?",  # figure racontée, pas renvoi
        "The table below shows three firms.",
        "Using the notes, define a core competence.",
        "Lecture notes are not the exam.",
        "What conclusion does the note draw from it?",                                      # « draw a conclusion », pas un dessin
        "The notes describe three generic strategies.",
        # le VERBE « to figure (out) », après « use the … » (faux positif de la règle « use the 0-3 mots figure »)
        "Use the data given to figure out which firm has the highest margin.",
        "Use the formula to figure out the break-even quantity when fixed costs are 100 and the margin is 4.",
        "Use the margin and then figure out the price.",
        "Using the table to figure whether the firm should enter, compute the margin.",
        "Use the three numbers below to chart out a plan.",
        "Based on the numbers, you can figure it out.",
        # produit ou scénario, pas un renvoi au cours
        "Google Slides lets a team co-edit decks; which collaboration risk does this illustrate?",
        "The consultant presents slides at the board meeting. Which bias is at work?",
        "The consultant presents slides to the board.",
        "The consultant prepared new slides for the client; which bias is at work?",
        # « cours » de bourse ou de change, pas le cours magistral
        "Le graphique du cours de l'action Tesla montre une baisse de 20 %. Quelle est la conséquence pour le coût du capital ?",
        "La courbe du cours de change EUR/CHF a baissé : que devient le prix des importations ?",
        "Le graphique du cours de bourse d'Apple, le graphique du cours des actions et la courbe du cours de l'or sont-ils liés ?",
        "Le graphique du cours du dollar montre une hausse : quel effet sur les exportateurs ?",
        # « p. », « page », « Fig » qui n'ont rien d'une référence
        "A landing page 3 clicks from the homepage converts less. Why?",
        "Round the figure 3.5 to the nearest integer.",
        "Which fig is ripe? The fig 3 is.",
        "Round the figure 3.5 to the nearest integer; in figure 3.5 the 5 is the last digit.",
        "In the course of the project, the firm lost its main client. Which risk materialised?",
        "In agency theory as presented in the lecture, between which parties does the conflict arise?",    # ma1-corpstrat-w09 A3
        # « class » = classe de classification (cours de ML), pas la salle de cours
        "As seen in class imbalance problems, accuracy is misleading. Which metric is better?",
        "Solve it as in the class of convex functions: which loss has a unique minimum?",
        "As in class-conditional densities, each class has its own mean. What does LDA assume?",
        "The plot shown in class-conditional densities has two peaks.",
        # le verbe « to slide » à l'impératif, à l'infinitif ou après un sujet pluriel
        "To answer, slide the threshold left and watch the recall.",
        "Then slide the threshold up and say what happens to the precision.",
        "The filters slide the window across the image. How many positions are there?",
        # le français « sur / dans la courbe / le schéma de … » : un concept ou un objet de la question, pas un renvoi
        "Sur la courbe de demande, que se passe-t-il quand le prix baisse ?",
        "Sur la courbe de Phillips, que se passe-t-il quand le chômage baisse ?",
        "Dans le schéma de financement proposé par le CFO, quel risque domine ?",
        "Dans l'illustration d'un jeu à deux joueurs que l'on construit, quel est l'équilibre de Nash ?",
        # le VERBE « to slide » avec un complément d'objet, ou un manque de déterminant : pas un renvoi au support
        "The convolution filter slides the window across the image. What is the output size?",
        "Slide the threshold up: what happens to precision and recall?",
        "The kernel slides the window by one pixel at each step. How many positions are there?",
        "Slide a window of width 3 over the series and compute each average.",
        "The curve slides smoothly to the left as costs fall. Why?",
        # scénario : quelqu'un publie, partage ou envoie ses propres slides
        "A professor uploads her lecture slides to Moodle. Which information asymmetry is reduced?",
        "A consultant shares his slides with the client before the meeting. Which bias is at work?",
        "The team sent our course slides to the printer.",
        "The probability is approx. 5 times larger. Stop. 5 minutes later it is smaller.",
    )

    @staticmethod
    def hits(prompt, context=None, options=None):
        q = {"id": "A1", "prompt": prompt}
        if context:
            q["context"] = context
        if options:
            q["options"] = [{"id": "abcdefgh"[i], "text": t} for i, t in enumerate(options)]
        return ql.lint_slides(q)

    def test_positives(self):
        for text in self.POSITIVES:
            self.assertTrue(self.hits(text), text)

    def test_negatives(self):
        for text in self.NEGATIVES:
            self.assertEqual(self.hits(text), [], text)

    def test_fields_scanned_are_prompt_context_and_option_texts(self):
        self.assertEqual([f for f, _ in self.hits("Q?", context="The slides give the data.")], ["context"])
        self.assertEqual([f for f, _ in self.hits("Q?", options=["fine", "as on the slides", "fine"])], ["option b"])
        self.assertEqual([f for f, _ in self.hits(SLIDE_PROMPT, context="slide data")], ["prompt", "context"])
        (field, excerpts), = self.hits(SLIDE_PROMPT)
        self.assertIn("on the slides", excerpts[0])                 # extrait avec son contexte, pas le mot seul

    def test_other_fields_never_scanned(self):
        """explication, retours d'option, réponse modèle, critères, coverage.skipped peuvent citer une slide."""
        quiz = style2_quiz()
        q = q_by_id(quiz, "A1")
        q["explanation"] += " The slide prints 80.8, which is a typo."
        q["option_feedback"] = {"a": "Tempting because of the slides, but wrong.", "c": "x", "d": "y"}
        q_by_id(quiz, "A4")["answer"]["model_answer"] += " (see the slides)"
        q_by_id(quiz, "A4")["answer"]["rubric"][0]["criterion"] += " as on the slide"
        quiz["coverage"]["skipped"].append({"heading": "Additional notes", "reason": "The notes mention slides only."})
        self.assertEqual(ql.lint_issues(quiz), [])

    def test_figure_below_needs_data(self):
        table = "| Firm | Unit cost |\n|---|---|\n| A | 4 |\n| B | 6 |"
        self.assertTrue(self.hits("Which firm leads on the chart below?"))
        self.assertEqual(self.hits("Which firm leads on the chart below?", context=table), [])
        self.assertEqual(self.hits("Which firm leads on the chart below?\n\n" + table), [])
        # un bloc de code multiligne n'est PAS une donnée (§9 : la page ne l'affiche pas), même avec une flèche à l'intérieur
        self.assertTrue(self.hits("Which firm leads in the diagram below?", context="```\nA -> B\n```"))
        self.assertTrue(self.hits("Which firm leads in the diagram below?", context="```\nA B\n```"))
        self.assertEqual(self.hits("Which firm leads in the diagram below?", context="```\nx\n```\n`A → B → C`"), [])
        # un renvoi à un support DU COURS reste une faute même avec des données : on ne pointe pas la figure d'origine
        self.assertTrue(self.hits("In the course chart (data below), which firm leads?", context=table))
        # le tableau doit être dans prompt ou context, pas dans une option
        self.assertTrue(self.hits("Which firm leads on the chart below?", options=["| a | b |", "x"]))

    def test_relation_lists_count_as_data(self):
        """§9 autorise un schéma décrit en liste de relations ou en ASCII d'une ligne : « the diagram below » y est légitime."""
        prompt = "In the diagram below, which node is the bottleneck?"
        self.assertTrue(self.hits(prompt))
        self.assertEqual(self.hits(prompt, context="- Supplier → Producer\n- Producer → Retailer"), [])
        self.assertEqual(self.hits(prompt, context="`Supplier → Producer → Retailer`"), [])
        self.assertEqual(self.hits(prompt, context="A -> B -> C"), [])
        self.assertEqual(self.hits(prompt + "\nSupplier ⇒ Producer"), [])
        self.assertTrue(self.hits(prompt, context="Three firms sell the same product."))        # du texte seul ne suffit pas
        self.assertTrue(self.hits("In the course diagram, which node is the bottleneck?", context="A → B"))   # support du cours : toujours faute

    def test_numbered_figures_and_pages_are_faults_even_with_data(self):
        """« Figure 2 » et « p. 12 » nomment l'image d'origine, que l'énoncé doive se suffire ou non (§9 : « slide data »)."""
        table = "| Firm | Unit cost |\n|---|---|\n| A | 4 |\n| B | 6 |"
        for text in ("In Figure 2, which firm has the largest margin?", "Which curve is shown on p. 12 of the lecture?"):
            self.assertTrue(self.hits(text), text)
            self.assertTrue(self.hits(text, context=table), text)

    def test_position_on_the_page_needs_data(self):
        table = "| Firm | Unit cost |\n|---|---|\n| A | 4 |\n| B | 6 |"
        self.assertTrue(self.hits("Which of the following does the graph on the left show?"))
        self.assertEqual(self.hits("Which of the following does the graph on the left show?", context=table), [])

    def test_plural_slides_noun_is_a_hit_but_the_verb_is_not(self):
        """« slides » + to/up/over… : nom si un déterminant, une préposition ou un mot-source le précède, verbe sinon."""
        self.assertTrue(self.hits("Use the slides to answer."))
        self.assertTrue(self.hits("The firm's slides to the board are wrong."))
        self.assertEqual(self.hits("The demand curve slides to the left."), [])
        self.assertEqual(self.hits("Net income slides up to 4 % when costs rise."), [])
        self.assertEqual(self.hits("Prices slide down to the floor price."), [])
        self.assertTrue(self.hits("Slide 12 shows a cost curve."))                    # « Slide 12 » : nom, sans mot de direction

    def test_slide_noun_before_an_object_is_still_a_hit(self):
        """« the slides the leader… » : le déterminant qui précède fait de « slides » un nom, pas un verbe suivi d'un complément."""
        self.assertTrue(self.hits("On the slides the leader has a lower cost than every follower. Why?"))
        self.assertTrue(self.hits("In the lecture slides the leader keeps a margin. Which firm leads?"))
        self.assertTrue(self.hits("Which statement matches this slide the professor drew?"))

    def test_not_course_mentions_are_masked_without_hiding_real_hits(self):
        (field, excerpts), = self.hits("Google Slides is popular. As shown on the slides, the leader keeps a margin.")
        self.assertEqual(field, "prompt")
        self.assertEqual(len(excerpts), 1)
        self.assertIn("on the slides", excerpts[0])
        self.assertEqual(self.hits("Google Slides is popular, and the consultant presents slides at the board meeting."), [])
        self.assertTrue(self.hits("The consultant presents the slides of the course."))      # « the slides » reste un renvoi

    def test_pathological_texts_stay_linear(self):
        """Avant correction : « slides to the » x5000 ≈ 48 s (le déterminant était cherché dans tout le préfixe à chaque
        occurrence), 50 000 sauts de ligne ≈ 4 s (`^\\s*\\|` traversait les \\n). lint_issues tourne aussi dans index() et
        dans GET /api/quizzes/<id>, donc sur du texte de quiz que le serveur ne maîtrise pas. Bornes très larges (marge x20 à x100)."""
        import time
        for text in ("slides to the " * 5000, "\n" * 100000 + "x", "->" * 40000, "| a\n" * 20000, "on the figure " * 5000,
                     ("slides" + " " * 50) * 1300, "in figure 3. " * 5000):
            t0 = time.monotonic()
            ql.lint_slides({"id": "A1", "prompt": text, "context": text})
            self.assertLess(time.monotonic() - t0, 5.0, text[:20])

    def test_lint_slides_is_memoised_and_returns_fresh_lists(self):
        q = {"id": "A1", "prompt": "Memo test: as shown on the slides, which firm leads? (unique text 5c1f)"}
        before = ql._lint_texts.cache_info()
        first = ql.lint_slides(q)
        first[0][1].append("mutated")                                    # le cache ne doit pas être modifiable par l'appelant
        second = ql.lint_slides(dict(q))
        self.assertEqual(len(second[0][1]), 1)
        after = ql._lint_texts.cache_info()
        self.assertEqual(after.misses - before.misses, 1)
        self.assertGreaterEqual(after.hits - before.hits, 1)

    def test_messages_are_tagged_and_documented(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        (rule, message), = ql.lint_issues(quiz)
        self.assertEqual(rule, "slides")
        for needle in ("question A1 › prompt", "lint slides", "on the slides", "context", "Fictional case", "question-design.md"):
            self.assertIn(needle, message)

    def test_robust_on_malformed_questions(self):
        junk = {"questions": [None, 3, "x", {"prompt": 5, "context": ["a"], "options": "abc"}, {"options": [None, 4, {"text": 7}]},
                              {"id": 9, "prompt": "On the slides", "answer": "no"}, {"type": "open", "answer": {"justify": 1}}]}
        issues = ql.lint_issues(junk)
        self.assertEqual([r for r, _ in issues], ["slides"])           # seule la question lisible est signalée, sans exception
        for bad in (None, [], "x", {"questions": "nope"}, {}):
            self.assertEqual(ql.lint_issues(bad), [])
        self.assertEqual(ql.lint_slides("not a dict"), [])
        self.assertIsNone(ql.lint_explanation(None))


class TestDocsMatchCode(unittest.TestCase):
    def test_schema_documents_the_word_regex_of_the_explanation_lint(self):
        """schema.md décrit les « mots » du lint d'explication avec la vraie expression (accents sans × ni ÷)."""
        schema = (HERE.parent / "schema.md").read_text(encoding="utf-8")
        self.assertIn(f"`{ql.WORD.pattern}`", schema)
        self.assertNotIn("À-ÿ]+`", schema)

    def test_docs_do_not_claim_quiz_grade_reads_the_model_answer(self):
        """Seul le correcteur IA lit model_answer : `quiz.py grade` (cmd_grade) ne la lit jamais."""
        self.assertNotIn("model_answer", re.search(r"def cmd_grade.*?\ndef ", QUIZ_PY.read_text(encoding="utf-8"), re.S).group())
        for name in ("schema.md", "question-design.md"):
            doc = (HERE.parent / name).read_text(encoding="utf-8")
            self.assertNotRegex(doc, r"model_answer[^\n]{0,60}`(?:quiz\.py )?grade`|correcteur IA, `(?:quiz\.py )?grade`", name)


class TestLintExplanation(unittest.TestCase):
    @staticmethod
    def open_q(n_model, n_expl, qtype="open"):
        model, expl = " ".join(["word"] * n_model), " ".join(["term"] * n_expl)
        if qtype == "open":
            return {"type": "open", "answer": {"model_answer": model, "rubric": []}, "explanation": expl}
        return {"type": "tf", "answer": {"value": True, "verdict_points": 1, "justify": {"model_answer": model, "rubric": []}},
                "explanation": expl}

    def test_ratio_threshold_is_70_percent(self):
        self.assertIsNone(ql.lint_explanation(self.open_q(20, 14)))        # 14 = 70 % : accepté
        self.assertEqual(ql.lint_explanation(self.open_q(20, 13)), (13, 20))
        self.assertIsNone(ql.lint_explanation(self.open_q(20, 40)))
        self.assertEqual(ql.EXPLANATION_RATIO, 0.7)

    def test_tf_uses_justify_model_answer(self):
        self.assertEqual(ql.lint_explanation(self.open_q(30, 10, "tf")), (10, 30))
        self.assertIsNone(ql.lint_explanation(self.open_q(30, 30, "tf")))

    def test_short_model_answers_are_exempt(self):
        self.assertIsNone(ql.lint_explanation(self.open_q(ql.EXPLANATION_MIN_WORDS - 1, 1)))
        self.assertIsNotNone(ql.lint_explanation(self.open_q(ql.EXPLANATION_MIN_WORDS, 1)))

    def test_not_applicable_to_other_types(self):
        quiz = base.fixture()
        for qid in ("A1", "A2", "B2"):
            self.assertIsNone(ql.lint_explanation(q_by_id(quiz, qid)))
        tf_no_justify = {"type": "tf", "answer": {"value": True, "verdict_points": 1}, "explanation": "x"}
        self.assertIsNone(ql.lint_explanation(tf_no_justify))
        self.assertIsNone(ql.lint_explanation({"type": "open", "answer": {"model_answer": "a " * 30}}))     # pas d'explication

    def test_only_the_length_ratio_counts(self):
        """Pas de recherche de termes clés par critère (trop fragile) : une explication assez longue passe, quel que soit son contenu."""
        q = self.open_q(20, 20)
        q["explanation"] = "completely unrelated words " * 7
        self.assertIsNone(ql.lint_explanation(q))


class TestValidateModes(unittest.TestCase):
    def test_clean_style2_fixture(self):
        errors, warnings, _ = ql.validate(style2_quiz(), None, check_note=True, lint=True)
        self.assertEqual((errors, warnings), ([], []))

    def test_slide_question_style2_lint_is_an_error(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        errors, warnings = lint_messages(quiz, lint=True)
        self.assertEqual(len(only_lint(errors, "lint slides")), 1, errors)
        self.assertIn("question A1 › prompt", errors[0])
        self.assertEqual(only_lint(warnings), [])

    def test_slide_question_without_lint_is_a_warning(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        for kw in ({}, {"lint": False}):
            errors, warnings = lint_messages(quiz, **kw)
            self.assertEqual(errors, [], kw)
            self.assertEqual(len(only_lint(warnings, "lint slides")), 1, kw)

    def test_old_quiz_only_warns_even_with_lint(self):
        for style in (None, 1):
            quiz = base.fixture()
            if style:
                quiz["content_style"] = style
            q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
            for lint in (False, True):
                errors, warnings = lint_messages(quiz, lint=lint)
                self.assertEqual(errors, [], (style, lint))
                self.assertEqual(len(only_lint(warnings, "lint slides")), 1, (style, lint))

    def test_explanation_rule_only_in_style2(self):
        quiz = base.fixture()                           # explications plus courtes que les réponses modèles (ancien format normal)
        quiz["content_style"] = 2
        errors, warnings = lint_messages(quiz, lint=True)
        flagged = {re.search(r"question (\w+)", e).group(1) for e in only_lint(errors, "lint explication")}
        self.assertEqual(flagged, {"B1", "B3"})              # A4 : 12 mots (math compris) pour 16, soit 75 % : accepté
        errors, warnings = lint_messages(quiz)          # lint=False : avertissements, pas d'erreur
        self.assertEqual(errors, [])
        self.assertEqual(len(only_lint(warnings, "lint explication")), 2)
        old = base.fixture()
        for lint in (False, True):
            errors, warnings = lint_messages(old, lint=lint)
            self.assertEqual((errors, warnings), ([], []), "ancien format : aucune règle d'explication")

    def test_explanation_message_documents_the_rule(self):
        quiz = base.fixture()
        quiz["content_style"] = 2
        errors, _ = lint_messages(quiz, lint=True)
        msg = next(e for e in errors if "question B3" in e)
        for needle in ("lint explication", "9 mots pour 22", "model_answer", "70 %", "question-design.md"):
            self.assertIn(needle, msg)

    def test_both_rules_together(self):
        quiz = base.fixture()
        quiz["content_style"] = 2
        q_by_id(quiz, "A2")["prompt"] = "Select all that apply on the slides."
        errors, _ = lint_messages(quiz, lint=True)
        self.assertEqual(len(only_lint(errors, "lint slides")), 1)
        self.assertEqual(len(only_lint(errors, "lint explication")), 2)

    def test_lint_never_changes_the_other_diagnostics(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        q_by_id(quiz, "A2")["answer"]["correct"] = ["a", "b", "c", "d"]       # une vraie erreur de schéma
        e0, w0 = lint_messages(quiz)
        e1, w1 = lint_messages(quiz, lint=True)
        self.assertEqual([e for e in e1 if "lint" not in e], e0)
        self.assertEqual([w for w in w0 if "lint" not in w], [w for w in w1 if "lint" not in w])

    def test_check_note_path_still_works(self):
        errors, warnings, info = ql.validate(style2_quiz(), None, check_note=True, lint=True)
        self.assertEqual(info["coverage"], {"leaves": 3, "covered": 3, "skipped": 0})


class TestDesignDocExamples(unittest.TestCase):
    """Les exemples de question-design.md (§9 et §10) obéissent aux règles qu'ils illustrent."""

    TABLE = ("*Fictional case.* Four firms sell the same product at the same price, €100 per unit.\n\n"
             "| Firm | Price | Unit cost | Margin per unit |\n|---|---|---|---|\n| Leader | €100 | €60 | €40 |\n"
             "| Rival 1 | €100 | €80 | €20 |\n| Rival 2 | €100 | €90 | €10 |\n| Rival 3 | €100 | €98 | €2 |")
    PROMPT = ("What does this table say about the position of the cost leader? Explain why this is a durable advantage "
              "and not just a better margin today.")
    MODEL = ("At the same price the leader earns €40 per unit against €2 to €20 for its rivals, because its unit cost is the "
             "lowest, not because it charges more. It can cut its price below the rivals' costs and stay profitable while they "
             "lose money, so it can win a price war. A structural cost advantage is hard to copy, so it lasts and deters entrants.")

    def question(self, explanation):
        return {"id": "B1", "type": "open", "context": self.TABLE, "prompt": self.PROMPT,
                "answer": {"model_answer": self.MODEL, "rubric": []}, "explanation": explanation}

    def test_doc_example_is_clean(self):
        doc = (HERE.parent / "question-design.md").read_text(encoding="utf-8")
        self.assertIn(self.PROMPT, doc)
        self.assertIn("| Leader | €100 | €60 | €40 |", doc)
        self.assertIn("A bar chart on the slides compares a cost leader", doc)
        match = re.search(r"`explanation` \(une puce par critère[^\n]*\n\n((?:> - [^\n]*\n)+)", doc)
        explanation = "\n".join(line[2:] for line in match.group(1).splitlines())
        q = self.question(explanation)
        self.assertEqual(ql.lint_slides(q), [])
        self.assertIsNone(ql.lint_explanation(q))
        self.assertGreater(len(ql.WORD.findall(explanation)), len(ql.WORD.findall(self.MODEL)))

    def test_bad_example_is_flagged_and_short_explanation_too(self):
        self.assertTrue(ql.lint_slides({"id": "A5", "prompt": SLIDE_PROMPT}))
        self.assertEqual(ql.lint_explanation(self.question("The leader has the lowest unit cost, so a durable edge.")),
                         (11, len(ql.WORD.findall(self.MODEL))))


class TestServerPathNeverLints(unittest.TestCase):
    """Un faux positif du lint ne doit jamais rendre un quiz injouable : GET /api/quizzes/<id> répond 422 à toute erreur et
    index() marque le quiz en erreur. Seule la CLI `quiz.py validate` passe lint."""

    def test_no_server_side_caller_lints(self):
        """Aucun appel à validate(…) ne passe lint, sauf celui de cmd_validate (quiz.py validate)."""
        for path in SCRIPTS.glob("*.py"):
            for call in re.findall(r"(?<!def )\bvalidate\(\s*[\w.\[\]\"']+\s*,[^)]*\)", path.read_text(encoding="utf-8")):
                if path.name == "quiz.py" and "args.no_lint" in call:
                    continue
                self.assertNotIn("lint", call, path.name)
        self.assertIn("lint=not args.no_lint", (SCRIPTS / "quiz.py").read_text(encoding="utf-8"))

    def test_style2_quiz_with_slide_prompt_stays_playable(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        quiz = base.fixture()
        quiz["content_style"] = 2
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT                      # lint + explications courtes : erreurs en CLI seulement
        qdir = tmp / "Ma1" / "Test" / "quizzes" / "W01"
        qdir.mkdir(parents=True)
        ql.write_json_atomic(qdir / "quiz.json", quiz)
        self.assertGreater(len(lint_messages(quiz, lint=True)[0]), 0)

        entry = ql.index(tmp)["courses"][0]["quizzes"][0]
        self.assertIsNone(entry["error"])
        for value in ("2", 3):                                  # valeur inconnue : avertissement, jamais un 422
            quiz["content_style"] = value
            ql.write_json_atomic(qdir / "quiz.json", quiz)
            self.assertIsNone(ql.index(tmp)["courses"][0]["quizzes"][0]["error"], value)
        quiz["content_style"] = 2
        ql.write_json_atomic(qdir / "quiz.json", quiz)

        os.environ["QUIZ_QUIET"] = "1"
        server = serve.make_server(tmp, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]

        def call(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            headers = {"Host": f"127.0.0.1:{port}"}
            data = None
            if body is not None:
                data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
            c.request(method, path, body=data, headers=headers)
            r = c.getresponse()
            raw = r.read()
            c.close()
            return r.status, json.loads(raw)

        status, view = call("GET", "/api/quizzes/ma1-test-w01")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["content_style"], 2)
        status, res = call("POST", "/api/quizzes/ma1-test-w01/attempts", {"answers": {"A1": {"choice": "b"}}})
        self.assertEqual(status, 201, res)


class TestRenderStyle(unittest.TestCase):
    MODEL_A4 = "Squaring the error gives large errors a disproportionate weight"
    MODEL_B1 = "step size"

    def test_style2_has_no_model_answer(self):
        quiz = base.fixture()
        quiz["content_style"] = 2
        cmd = rd.correction_md(quiz)
        self.assertNotIn("**Model answer**", cmd)
        self.assertNotIn(self.MODEL_A4, cmd)                              # open
        self.assertNotIn(rubric_holder(q_by_id(quiz, "B1"))["model_answer"], cmd)       # tf justifié
        self.assertNotIn(rubric_holder(q_by_id(quiz, "B3"))["model_answer"], cmd)
        self.assertEqual(cmd.count("**Grading rubric**"), 3)              # le barème reste
        self.assertIn("Mentions that errors are squared", cmd)
        self.assertEqual(cmd.count("**Explanation**"), 7)                 # l'explication reste, pour les 7 questions
        self.assertIn("A \\$100 error counts", cmd)

    def test_absent_or_1_keeps_the_model_answer(self):
        for style in (None, 1):
            quiz = base.fixture()
            if style:
                quiz["content_style"] = style
            cmd = rd.correction_md(quiz)
            self.assertEqual(cmd.count("**Model answer**"), 3, style)
            self.assertIn(self.MODEL_A4, cmd)

    def test_multiline_explanation_is_a_block_in_style2(self):
        quiz = base.fixture()
        quiz["content_style"] = 2
        bullets = "- **Source.** The margin comes from cost.\n- **Power.** The leader can cut its price."
        q_by_id(quiz, "A4")["explanation"] = bullets
        cmd = rd.correction_md(quiz)
        self.assertIn("**Explanation**:\n\n" + bullets + "\n", cmd)
        self.assertNotIn("**Explanation** — - **Source.**", cmd)
        self.assertIn("**Explanation** — Squaring gives large errors", cmd)  # une explication d'une ligne reste en ligne
        quiz["language"] = "fr"
        self.assertIn("**Explication** :\n\n" + bullets, rd.correction_md(quiz))
        old = base.fixture()                                                 # ancien format : rendu inchangé
        q_by_id(old, "A4")["explanation"] = bullets
        self.assertIn("**Explanation** — - **Source.**", rd.correction_md(old))

    def test_french_label(self):
        quiz = base.fixture()
        quiz["language"] = "fr"
        self.assertIn("**Réponse modèle**", rd.correction_md(quiz))
        quiz["content_style"] = 2
        self.assertNotIn("Réponse modèle", rd.correction_md(quiz))
        self.assertIn("**Barème**", rd.correction_md(quiz))

    def test_quiz_md_is_unchanged(self):
        old, new = base.fixture(), base.fixture()
        new["content_style"] = 2
        self.assertEqual(rd.quiz_md(old), rd.quiz_md(new))
        self.assertNotIn("Squaring the error", rd.quiz_md(new))

    def test_other_parts_of_correction_are_unchanged(self):
        old, new = base.fixture(), base.fixture()
        new["content_style"] = 2
        strip = lambda md: re.sub(r"\*\*Model answer\*\*:\n\n[^\n]*\n\n", "", md)       # noqa: E731
        self.assertEqual(strip(rd.correction_md(old)), rd.correction_md(new))


class TestCliValidate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, quiz):
        path = self.tmp / "quiz.json"
        ql.write_json_atomic(path, quiz)
        return str(path)

    def test_clean_style2_exit_0(self):
        res = run_cli("validate", self.write(style2_quiz()), "--no-note")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("règles « slides » et « explication » en erreurs", res.stdout)

    def test_style2_slide_question_exit_1(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        res = run_cli("validate", self.write(quiz), "--no-note")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("ERREUR: question A1 › prompt: lint slides", res.stdout)
        self.assertIn("1 erreur(s)", res.stdout)

    def test_style2_verb_figure_out_is_not_a_slide_reference(self):
        """Faux positif signalé en revue : « Use the formula to figure out… » donnait une erreur et exit 1 sans --no-lint."""
        quiz = style2_quiz()
        q_by_id(quiz, "B2")["prompt"] = ("Use the formula to figure out the break-even quantity when fixed costs are 100 "
                                         "and the margin is 4.")
        res = run_cli("validate", self.write(quiz), "--no-note")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("lint slides", res.stdout)

    def test_missing_content_style_is_announced(self):
        """Un quiz qui a perdu content_style repasse en ancien format : la CLI le dit (exit 0, avertissements seulement)."""
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        del quiz["content_style"]
        res = run_cli("validate", self.write(quiz), "--no-note")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("Format de contenu : content_style absent = ancien format", res.stdout)
        self.assertIn('"content_style": 2', res.stdout)
        self.assertNotIn("Lint content_style 2", res.stdout)
        quiz["content_style"] = 1
        self.assertIn("content_style 1 = ancien format", run_cli("validate", self.write(quiz), "--no-note").stdout)

    def test_style2_quiz_never_prints_the_old_format_notice(self):
        res = run_cli("validate", self.write(style2_quiz()), "--no-note")
        self.assertNotIn("Format de contenu", res.stdout)
        self.assertIn("règles « slides » et « explication » en erreurs", res.stdout)

    def test_style2_short_explanation_exit_1(self):
        quiz = base.fixture()
        quiz["content_style"] = 2
        res = run_cli("validate", self.write(quiz), "--no-note")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertEqual(res.stdout.count("lint explication"), 2)

    def test_no_lint_downgrades_to_warnings(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        res = run_cli("validate", self.write(quiz), "--no-note", "--no-lint")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("ATTENTION: question A1 › prompt: lint slides", res.stdout)
        self.assertIn("désactivé (--no-lint)", res.stdout)

    def test_old_quiz_exit_0_with_warning(self):
        quiz = base.fixture()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        res = run_cli("validate", self.write(quiz), "--no-note")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("ATTENTION: question A1 › prompt: lint slides", res.stdout)
        self.assertNotIn("Lint content_style 2", res.stdout)

    def test_render_and_regrade_do_not_lint(self):
        quiz = style2_quiz()
        q_by_id(quiz, "A1")["prompt"] = SLIDE_PROMPT
        path = self.write(quiz)
        res = run_cli("render", path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        correction = (self.tmp / "correction.md").read_text(encoding="utf-8")
        self.assertNotIn("**Model answer**", correction)
        self.assertEqual(run_cli("regrade", path).returncode, 0)


class TestRealQuizzes(unittest.TestCase):
    """Non-régression sur les quiz réels : les quiz.json de `ql.EPFL_ROOT` (QUIZ_ROOT, par défaut ~/Documents/EPFL) sont
    LUS puis COPIÉS dans une racine temporaire ; la source n'est jamais modifiée. Seul test de ce fichier qui dépend des
    données vivantes de l'utilisateur, donc NON hermétique : ignoré sauf si QUIZ_TEST_REAL_QUIZZES=1 (et s'il n'y a aucun
    quiz sous la racine). Les autres tests utilisent tests/fixture-quiz.json.

        QUIZ_TEST_REAL_QUIZZES=1 python3 -m unittest tests.test_content_style.TestRealQuizzes"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.entries = []
        if os.environ.get("QUIZ_TEST_REAL_QUIZZES") != "1":
            return
        for entry in ql.scan(ql.EPFL_ROOT):
            if entry["quiz"] is None:
                continue
            target = cls.tmp / entry["path"].relative_to(ql.EPFL_ROOT)
            target.parent.mkdir(parents=True)
            shutil.copy2(entry["path"], target)
            cls.entries.append(ql.load_json(target))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def setUp(self):
        if os.environ.get("QUIZ_TEST_REAL_QUIZZES") != "1":
            self.skipTest("non hermétique : lit les quiz réels de ql.EPFL_ROOT ; QUIZ_TEST_REAL_QUIZZES=1 pour l'exécuter")
        if not self.entries:
            self.skipTest("aucun quiz réel sous ql.EPFL_ROOT")

    def test_existing_labels_stay_valid(self):
        labels = {p.parent.name for pattern in ("*/quizzes/*/quiz.json", "*/*/quizzes/*/quiz.json") for p in self.tmp.glob(pattern)}
        self.assertTrue(labels)
        for label in labels:
            self.assertEqual(ql.check_label(label), label)
        for quiz in self.entries:
            self.assertEqual(ql.check_label(quiz["scope"]["label"]), quiz["scope"]["label"])

    def test_lint_adds_no_error_to_unflagged_quizzes(self):
        """Sans content_style 2, lint=True et lint=False donnent les mêmes erreurs (donc aucune nouvelle erreur), et la règle
        d'explication ne produit aucun avertissement."""
        for quiz in self.entries:
            if ql.is_style2(quiz):
                continue
            e0, w0, _ = ql.validate(quiz, None, check_note=False)
            e1, w1, _ = ql.validate(quiz, None, check_note=False, lint=True)
            self.assertEqual(e0, e1, quiz["id"])
            self.assertEqual(w0, w1, quiz["id"])
            self.assertEqual(only_lint(w0, "lint explication"), [], quiz["id"])
            for w in only_lint(w0, "lint slides"):
                self.assertRegex(w, r"^question [AB]\d+ › (prompt|context|option [a-h]): lint slides", quiz["id"])


if __name__ == "__main__":
    unittest.main()
