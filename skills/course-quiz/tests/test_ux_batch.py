"""Corrections de la passe « ux-batch » (défauts relevés par des essais de bout en bout) : contrôles de texte sur les feuilles de style et
scripts de l'interface. Le comportement réel (largeur de page, contraste affiché, défilement) a été vérifié dans Chrome headless ; ces gardes
empêchent seulement de retirer une correction par inadvertance. Les tests de logique sont dans test_navigator.py, test_slides.py,
test_timer_ui.py, test_cheatsheet*.py et test_trash.py :
python3 -m unittest discover <skill>/tests -p 'test_ux_batch.py'
"""
import re
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def read(name):
    return (ASSETS / name).read_text(encoding="utf-8")


class TestChatKeepsTheReadingPlace(unittest.TestCase):
    """Ouvrir ou fermer le tiroir de chat change la largeur de la page (body.chat-open .main { margin-right }) : le texte se
    reflue et la carte qu'on lisait sautait de plusieurs centaines de pixels."""
    JS = read("chat.js")

    def test_open_and_close_go_through_keep_anchor(self):
        self.assertIn('keepAnchor(() => document.body.classList.add("chat-open"));', self.JS)
        self.assertIn('keepAnchor(() => document.body.classList.remove("chat-open"));', self.JS)
        body = self.JS[self.JS.index("function keepAnchor("):]
        body = body[:body.index("\n  }\n")]
        self.assertIn("window.scrollBy(0,", body)
        self.assertIn(".qq, .ann", body)                              # la carte qui a le focus d'abord, puis celle du milieu de l'écran
        self.assertIn("innerHeight / 2", body)

    def test_course_pages_give_the_chat_their_course_context(self):
        self.assertIn('page.name === "course" || page.name === "themes" || page.name === "cheatsheet"', self.JS)
        self.assertIn("ctx.course_slug || ctx.slug", self.JS)


class TestResponsiveCardsAndContrast(unittest.TestCase):
    CSS = read("style.css")

    def test_part_line_wraps_instead_of_truncating(self):
        """« .pl .st » avait une ellipse et un min-width : « to do · 35 min » devenait « to do · 3… » sur un billet de 390 px."""
        self.assertRegex(self.CSS, r"\.pl \{[^}]*flex-wrap: wrap")
        st = re.search(r"\.pl \.st \{([^}]*)\}", self.CSS).group(1)
        self.assertNotIn("ellipsis", st)
        self.assertNotIn("overflow: hidden", st)
        self.assertNotIn("min-width", st)
        self.assertRegex(self.CSS, r"@media \(max-width: 640px\) \{[^@]*\.pl \.nm \{ flex-basis: 72px; \}")

    def test_grading_marks_and_captions_use_the_readable_secondary_colour(self):
        self.assertRegex(self.CSS, r"\.cp \{[^}]*color: var\(--mut\)")
        # « partiel » (ambre) et « faux » (rouge) en texte : mélangés à l'encre pour tenir 4,5:1 sur la carte
        self.assertRegex(self.CSS, r"\.mark\.mid \{ color: color-mix\(in srgb, var\(--mid\) \d+%, var\(--ink\)\); \}")
        self.assertRegex(self.CSS, r"\.mark\.ko, \.tick\.ko \{ color: color-mix\(in srgb, var\(--bad\) \d+%, var\(--ink\)\); \}")

    def test_informative_text_is_never_set_in_the_decorative_faint_grey(self):
        """--faint (2,3:1 sur le papier en clair, 3,6:1 en sombre) est réservé aux filets, puces et éléments désactivés. Un audit WCAG
        (calcul du contraste de chaque texte affiché, clair et sombre, sur l'accueil, le cours, les thématiques, la feuille, un
        formulaire et deux corrections) a trouvé ces textes en --faint : numéro et type de question, compteur de mots, « Your answer »,
        « 8 q. », « week », « n/a »…"""
        for selector in (r"\.th \.tq", r"\.q-head \.qid", r"\.q-head \.qtype", r"\.counter", r"\.ann \.a \.l", r"\.tk-num span",
                         r"\.p-cols", r"\.c-n", r"\.wait\.idle", r"\.score > b\.na", r"\.lede b\.na"):
            m = re.search(rf"(?:^|\n|\}} ){selector} \{{([^}}]*)\}}", self.CSS)
            self.assertIsNotNone(m, selector)
            self.assertNotIn("var(--faint)", m.group(1), selector)
        self.assertIn(".na { color: var(--mut); }", self.CSS)
        # ambre, rouge et vert en TEXTE : mélangés à l'encre (ou assez foncés d'origine) pour tenir 4,5:1
        self.assertIn(".mid { color: color-mix(in srgb, var(--amber) 72%, var(--ink)); }", self.CSS)
        self.assertIn(".ko { color: color-mix(in srgb, var(--red) 88%, var(--ink)); }", self.CSS)
        self.assertRegex(self.CSS, r"\.c-a \{ background: var\(--amber-soft\); color: color-mix")
        self.assertRegex(self.CSS, r"\.c-r \{ background: var\(--red-soft\); color: color-mix")

    def test_dark_theme_error_backgrounds_keep_white_text_readable(self):
        dark = self.CSS[self.CSS.index("@media (prefers-color-scheme: dark)"):]
        self.assertRegex(dark, r"\.toast\.error \{ background: color-mix\(in srgb, var\(--red\) \d+%, #000\); \}")
        self.assertRegex(read("cheatsheet.css"), r"@media \(prefers-color-scheme: dark\) \{ \.cs-note\.err \{ background: color-mix")


class TestCheatSheetPageText(unittest.TestCase):
    def test_long_unbreakable_strings_wrap_in_the_document_and_the_contents(self):
        css = read("cheatsheet.css")
        self.assertRegex(css, r"\.cs-doc \{[^}]*overflow-wrap: anywhere")
        self.assertRegex(css, r"\.cs-toc a \{[^}]*overflow-wrap: anywhere")

    def test_the_notes_count_follows_the_window_and_the_navigation_reload(self):
        """Le nombre de notes (pastille de la page du cours et ligne du menu) suit la fenêtre des notes sans recharger l'index :
        notes.js annonce le nombre, app.js retouche les deux pastilles sur place ; un « nav:reload » les redessine depuis l'index."""
        notes, app = read("notes.js"), read("app.js")
        self.assertIn("CQ.nav.setNotesCount(slug, hit.notes.length)", notes)
        body = app[app.index("function setNotesCount("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("document.querySelectorAll(\"[data-notes-count]\")", body)
        self.assertIn("c.notes_count = n", body)
        self.assertIn("e.textContent = String(n)", body)
        self.assertIn('CQ.emit("nav:reload", NAV)', app)
        self.assertNotIn("refreshHeader", read("cheatsheet.js"))

if __name__ == "__main__":
    unittest.main()
