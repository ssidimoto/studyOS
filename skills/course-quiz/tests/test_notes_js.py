"""notes.js et material.js : fonctions pures sous node (étiquettes, recherche, tri, dates, titre suggéré, decks) et câblage par le texte
des sources (fenêtre, menus, raccourcis). Ce qui ne se voit que dans un navigateur (mise en page, focus, glisser) n'est pas vérifié ici.

    python3 -m unittest discover -s tests -p 'test_notes_js.py'
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
ASSETS = SKILL / "assets"
NODE = shutil.which("node")
NOTES = (ASSETS / "notes.js").read_text(encoding="utf-8")
MATERIAL = (ASSETS / "material.js").read_text(encoding="utf-8")
NOTES_CSS = (ASSETS / "notes.css").read_text(encoding="utf-8")
UI = (ASSETS / "ui.js").read_text(encoding="utf-8")
UI_CSS = (ASSETS / "ui.css").read_text(encoding="utf-8")


def run(script):
    res = subprocess.run([NODE, "-e", script], cwd=SKILL, capture_output=True, text=True, timeout=60)
    if res.returncode:
        raise AssertionError(res.stderr[-1800:])
    return json.loads(res.stdout)


@unittest.skipUnless(NODE, "node absent")
class TestNotesPure(unittest.TestCase):
    def test_tags_are_normalised_like_the_server(self):
        got = run("""const m = require('./assets/notes.js');
          console.log(JSON.stringify(['#Exam', '  Key Ideas ', 'a_b!c', '##x', '', null, 'A'.repeat(40), '--a--b--', 'é ü'].map(m.normTag)))""")
        self.assertEqual(got, ["exam", "key-ideas", "abc", "x", "", "", "a" * 30, "a-b", ""])

    def test_snippet_skips_the_provenance_tag_and_markdown(self):
        got = run("""const m = require('./assets/notes.js');
          console.log(JSON.stringify([
            m.snippetOf({ markdown: '## Topic\\n- **VRIN** resources are *rare* *(W04 · B6)*\\n- second' }),
            m.snippetOf({ markdown: 'Plain first line\\nsecond' }), m.snippetOf({ markdown: '' }), m.snippetOf({}),
            m.snippetOf({ markdown: '- cost is \\\\$5 and $x^2$' })]))""")
        self.assertEqual(got, ["VRIN resources are rare", "Plain first line", "Empty note", "Empty note", "cost is $5 and x^2"])

    def test_search_words_and_hash_tags(self):
        got = run("""const m = require('./assets/notes.js');
          const notes = [{ title: 'Exam prep', tags: ['exam', 'wk4'], markdown: '- VRIN framework' }, { title: 'Ideas', tags: ['examples'], markdown: '- exam tips' },
                         { title: 'Other', tags: [], markdown: 'nothing' }];
          const f = (q) => notes.filter((n) => m.matchesQuery(n, m.parseQuery(q))).map((n) => n.title);
          console.log(JSON.stringify([m.parseQuery('#Exam vrin  #'), m.hasQuery(m.parseQuery('  ')), m.hasQuery(m.parseQuery('#a')),
            f('vrin'), f('#exam'), f('#exam vrin'), f('exam'), f('#nope'), f(''), f('#ex')]))""")
        self.assertEqual(got[0], {"tags": ["exam"], "words": ["vrin"]})
        self.assertEqual(got[1:3], [False, True])
        self.assertEqual(got[3], ["Exam prep"])
        self.assertEqual(got[4], ["Exam prep", "Ideas"])                      # #étiquette = préfixe : « exam » et « examples »
        self.assertEqual(got[5], ["Exam prep"])
        self.assertEqual(got[6], ["Exam prep", "Ideas"])                      # le mot cherche dans le titre ET dans le texte
        self.assertEqual(got[7], [])
        self.assertEqual(got[8], ["Exam prep", "Ideas", "Other"])
        self.assertEqual(got[9], ["Exam prep", "Ideas"])

    def test_order_cheat_first_then_pinned_then_recent(self):
        got = run("""const m = require('./assets/notes.js');
          const n = (id, o) => Object.assign({ id, updated_at: '2026-12-01T10:00:00', pinned: false }, o);
          const list = [n('old', { updated_at: '2026-11-01T10:00:00' }), n('p1', { pinned: true, pin_at: 1 }), n('new', { updated_at: '2026-12-20T10:00:00' }),
                        n('cheat', { cheat: true, pinned: true, pin_at: 0, updated_at: '2020-01-01T00:00:00' }), n('p2', { pinned: true, pin_at: 2 })];
          console.log(JSON.stringify([m.ordered(list).map((x) => x.id), list.map((x) => x.id)]))""")
        self.assertEqual(got[0], ["cheat", "p2", "p1", "new", "old"])        # la dernière épinglée d'abord
        self.assertEqual(got[1], ["old", "p1", "new", "cheat", "p2"])        # la liste d'origine n'est pas modifiée

    def test_tag_counts(self):
        got = run("""const m = require('./assets/notes.js');
          console.log(JSON.stringify(m.tagCounts([{ tags: ['a', 'b'] }, { tags: ['a'] }, {}])))""")
        self.assertEqual(got, {"a": 2, "b": 1})

    def test_dates_are_relative_and_in_english(self):
        got = run("""const m = require('./assets/notes.js');
          const now = new Date(2026, 11, 23, 15, 0);
          console.log(JSON.stringify([m.whenLabel(new Date(2026, 11, 23, 14, 12).toISOString(), now), m.whenLabel(new Date(2026, 11, 22, 23, 59).toISOString(), now),
            m.whenLabel(new Date(2026, 11, 14, 9, 0).toISOString(), now), m.whenLabel(new Date(2025, 5, 3, 9, 0).toISOString(), now), m.whenLabel('', now), m.whenLabel('nope', now),
            m.longDate(new Date(2026, 11, 14, 9, 12).toISOString()), m.longDate(null)]))""")
        self.assertEqual(got[:6], ["Today, 14:12", "Yesterday", "14 Dec", "3 Jun 2025", "", ""])
        self.assertRegex(got[6], r"^Monday,? 14 December 2026 · 09:12$")       # la virgule après le jour dépend de la version d'ICU
        self.assertEqual(got[7], "")

    def test_suggested_title(self):
        got = run("""const m = require('./assets/notes.js');
          console.log(JSON.stringify(['- **Resource-based view** says firms differ because of VRIN resources, always.', '', '1) First step: do it', '   ', 'A very long word '.repeat(10)].map(m.suggestTitle)))""")
        self.assertEqual(got[0], "Resource-based view says firms differ because")
        self.assertEqual(got[1], "Untitled note")
        self.assertEqual(got[2], "First step: do it")
        self.assertEqual(got[3], "Untitled note")
        self.assertLessEqual(len(got[4]), 48)

    def test_source_label_and_highlight(self):
        got = run("""const m = require('./assets/notes.js');
          const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
          console.log(JSON.stringify([m.sourceLabel('W04', 'B6', 'x'), m.sourceLabel('', 'B6'), m.sourceLabel('', '', 'Strategy'), m.sourceLabel(),
            m.highlight('R&D <b> amp', ['amp', 'r'], esc), m.highlight('a.b', ['a.b'], esc), m.highlight('plain', [], esc)]))""")
        self.assertEqual(got[:4], ["W04 · B6", "B6", "Strategy", ""])
        self.assertEqual(got[4], "<mark>R</mark>&amp;D &lt;b> <mark>amp</mark>")
        self.assertEqual(got[5], "<mark>a.b</mark>")
        self.assertEqual(got[6], "plain")

    def test_module_does_not_touch_the_page_under_node(self):
        got = run("const m = require('./assets/notes.js'); console.log(JSON.stringify([m.MAX_TEXT, m.TAG_MAX, typeof m.trunc('x', 3)]))")
        self.assertEqual(got, [8000, 30, "string"])


@unittest.skipUnless(NODE, "node absent")
class TestMaterialPure(unittest.TestCase):
    def test_week_labels(self):
        got = run("""const m = require('./assets/material.js');
          console.log(JSON.stringify([[7], [1, 2, 3], [1, 3, 5], [3, 1, 2], [2, 2], [], null, [0, 1.5, 'x', 4]].map(m.weekLabel)))""")
        self.assertEqual(got, ["W07", "W01–W03", "W01, W03, W05", "W01–W03", "W02", "", "", "W04"])

    def test_page_clamp_and_deck_pick(self):
        got = run("""const m = require('./assets/material.js');
          const decks = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
          console.log(JSON.stringify([[[0, 10], [11, 10], ['4', 10], ['x', 10], [3.9, 10], [5, 0]].map(([n, p]) => m.clampPage(n, p)),
            m.pickDeck(decks, 'b', 'c').id, m.pickDeck(decks, 'zz', 'a').id, m.pickDeck(decks, null, null).id, m.pickDeck([], 'a', 'a'), m.pickDeck(null)]))""")
        self.assertEqual(got[0], [1, 10, 4, 1, 3, 1])
        self.assertEqual(got[1:], ["b", "a", "c", None, None])

    def test_urls_and_messages(self):
        got = run("""const m = require('./assets/material.js');
          const d = { id: 'W 01', rev: 'ab/12' };
          console.log(JSON.stringify([m.pageUrl('ma1 x', d, 4, 150), m.pdfUrl('ma1 x', d, 9), m.pdfUrl('x', { id: 'w' }, 2),
            m.unavailableText({ message: 'No manifest' }), m.unavailableText(null)]))""")
        self.assertEqual(got[0], "/api/courses/ma1%20x/slides/W%2001/pages/4.png?dpi=150&v=ab%2F12")
        self.assertEqual(got[1], "/api/courses/ma1%20x/slides/W%2001.pdf?v=ab%2F12#page=9")
        self.assertEqual(got[2], "/api/courses/x/slides/w.pdf#page=2")
        self.assertEqual(got[3], "No manifest")
        self.assertIn("No slides", got[4])


class TestWiringInTheSources(unittest.TestCase):
    """Contrôles de texte : ce que les tests node ne voient pas."""

    def test_the_window_is_a_modal_with_close_guards(self):
        for needle in ("CQ.ui.modal({", "notes-modal", "canClose", "labelledby"):
            self.assertIn(needle, NOTES, needle)
        self.assertIn("canClose", UI)
        self.assertIn('veto("escape")', UI)
        self.assertIn('veto("overlay")', UI)

    def test_menus_open_above_the_window(self):
        self.assertIn(".cq-float { z-index: 71; }", UI_CSS)
        self.assertRegex(UI_CSS, r"\.cq-menu \{[^}]*z-index: 70")
        self.assertRegex(UI_CSS, r"\.cq-overlay \{[^}]*z-index: 60")

    def test_the_context_menu_group_is_owned_by_notes_js(self):
        cheat = (ASSETS / "cheatsheet.js").read_text(encoding="utf-8")
        self.assertEqual(NOTES.count("CQ.ui.contextMenu.register("), 1)
        self.assertEqual(cheat.count("contextMenu.register"), 0)
        self.assertIn("ctx.event.preventDefault();", NOTES)
        self.assertNotIn('addEventListener("mouseup", (e) => {\n  if (e.button !== 0 || !PRESS', NOTES)     # rien à la sélection seule
        for label in ("data-copy", 'data-add="cheat"', 'data-add="new"', "data-pickbtn", "Anything to tell Claude first? (optional)"):
            self.assertIn(label, NOTES, label)
        self.assertIn("if (e.defaultPrevented) { closeMenu(); return; }", UI)          # pas de menu gris par-dessus la barre
        self.assertIn("submenu", UI)

    def test_keyboard_shortcut_and_ui_text_is_english(self):
        self.assertIn('e.key !== "["', NOTES)
        for text in ("Close notes", "Search title, text or #tag", "Add tag", "Copy as Markdown", "Note actions"):
            self.assertIn(text, NOTES, text)
        self.assertNotIn("Print", NOTES)
        self.assertNotIn("Undo last change", NOTES)

    def test_material_has_no_dark_toggle_and_no_native_select(self):
        self.assertNotIn("<select", MATERIAL)
        self.assertNotIn("sl-dark-btn", MATERIAL)
        self.assertNotIn("aria-pressed", MATERIAL)
        self.assertIn("followDark", MATERIAL)
        self.assertIn("Go to page", MATERIAL)
        self.assertIn('"aria-haspopup": "listbox"', MATERIAL)

    def test_css_classes_used_by_the_scripts_exist(self):
        slides_css = (ASSETS / "slides.css").read_text(encoding="utf-8")
        for cls in ("nt-shell", "nt-list", "nt-item", "nt-doc", "nt-tools", "nt-tag", "nt-pill", "nt-entry", "nt-sep", "nt-tabnew", "notes-modal"):
            self.assertIn(f".{cls}", NOTES_CSS, cls)
        for cls in ("sl-deckbtn", "sl-decklist", "sl-goinput"):
            self.assertIn(f".{cls}", slides_css, cls)
        self.assertNotRegex(NOTES_CSS, r"\bmk-|--mk-|\bnv-[abc]\b")


if __name__ == "__main__":
    unittest.main()
