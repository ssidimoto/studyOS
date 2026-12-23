"""Périmètre d'un chat de cours, exercice retiré, propositions de modification de note, boutons d'ouverture. Que la CLI respecte
vraiment les dossiers et refus passés ici a été vérifié à la main avec la vraie commande claude (la suite n'utilise qu'un faux)."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import sys
SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
import chat_store as cs  # noqa: E402
import claude_local as cl  # noqa: E402
import quizlib as ql  # noqa: E402

ASSETS = SKILL / "assets"
NODE = shutil.which("node")


class TestScope(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, self.vault = self.tmp / "EPFL", self.tmp / "vault"
        for course in ("Alpha", "Beta"):
            (self.root / "Ma1" / course / "quizzes" / "notes").mkdir(parents=True)
            (self.vault / "Ma1" / course).mkdir(parents=True)
        patch = mock.patch.object(ql, "VAULT", self.vault)
        patch.start()
        self.addCleanup(patch.stop)

    def command(self, mode="tutor", kind="course"):
        context = {"kind": kind} if kind == "general" else {"kind": kind, "course_key": "Ma1/Alpha"}
        scope = cs.course_scope(self.root, {"context": context})
        turn = {"mode": mode, "scope": scope, "first": False, "session_id": "s", "cwd": str(self.root / ".course-quiz")}
        return cl.build_command("claude", turn, "sonnet", root=self.root)

    def dirs(self, cmd):
        return [a.split("=", 1)[1] for a in cmd if a.startswith("--add-dir=")]

    def test_course_chat_opens_only_its_course(self):
        cmd = self.command()
        self.assertEqual(self.dirs(cmd), [str(self.root / "Ma1/Alpha"), str(self.vault / "Ma1/Alpha")])
        self.assertIn("--setting-sources=project", cmd)
        self.assertTrue(any("chats.json" in a for a in cmd if a.startswith("--disallowedTools=")))

    def test_general_chat_opens_everything(self):
        self.assertEqual(self.dirs(self.command(kind="general")), [str(self.root), str(self.vault)])

    def test_hint_mode_never_opens_the_course_folder(self):
        cmd = self.command(mode="hint")
        self.assertEqual(self.dirs(cmd), [str(self.root / "Ma1/Alpha/quizzes/notes"), str(self.vault / "Ma1/Alpha")])
        self.assertTrue(any("quiz.json" in a for a in cmd))

    def test_unknown_course_opens_nothing(self):
        scope = cs.course_scope(self.root, {"context": {"kind": "course", "course_key": "../../etc"}})
        turn = {"mode": "tutor", "scope": scope, "first": False, "session_id": "s", "cwd": str(self.tmp)}
        self.assertEqual(self.dirs(cl.build_command("claude", turn, "sonnet", root=self.root)), [])

    def test_removed_exercise_is_not_taken_back(self):
        quiz = {"questions": [{"id": "A1", "part": "core"}]}
        ctx, meta = {"quiz_id": "q", "part": "core"}, {"last_question_id": "A1"}
        self.assertEqual(cs._hint_question(quiz, ctx, "why?", {"ctx": {}}, meta), "A1")
        self.assertIsNone(cs._hint_question(quiz, ctx, "why?", {"ctx": {"question_id": None}}, meta))
        self.assertEqual(cs._hint_question(quiz, ctx, "and a1?", {"ctx": {"question_id": None}}, meta), "A1")

    def test_preview_hides_the_edit_block(self):
        self.assertEqual(cs.EDIT_BLOCK.sub("", 'Done. <cq-edit>{"a":1}</cq-edit>').strip(), "Done.")


@unittest.skipUnless(NODE, "node absent")
class TestEditProposals(unittest.TestCase):
    def run_js(self, script):
        res = subprocess.run([NODE, "-e", "const c = require('./assets/chat.js');" + script], cwd=SKILL, capture_output=True, text=True, timeout=60)
        if res.returncode:
            raise AssertionError(res.stderr[-1500:])
        return json.loads(res.stdout)

    def test_blocks_are_extracted_and_hidden(self):
        got = self.run_js("""const E = (body) => c.extractEdits(`Here. <cq-edit>${body}`);
          console.log(JSON.stringify([E('{"op":"append","note":"cheat"}\\n<new>- x</new></cq-edit>'), E('{"op":'), c.extractEdits('Here. <cq-e'),
            E('{"op":"delete"}<new>x</new></cq-edit>'), E('{"op":"append"}\\n<new>\\n  - $\\\\frac{\\\\beta}{\\\\theta} \\\\sigma$\\n  - two\\n</new></cq-edit>'),
            E('{"op":"replace","note":"cheat"}\\n<old>- a</old>\\n<new></new></cq-edit>')]))""")
        self.assertEqual((got[0]["text"], got[0]["proposals"][0]["new"]), ("Here.", "- x"))
        self.assertEqual([g["text"] for g in got[1:3]], ["Here.", "Here."])
        self.assertEqual((got[3]["proposals"], got[3]["unreadable"]), ([], 1))
        self.assertEqual(got[4]["proposals"][0]["new"], "  - $\\frac{\\beta}{\\theta} \\sigma$\n  - two")
        self.assertEqual(got[5]["proposals"][0]["new"], "")

    def test_deleting_a_line(self):
        got = self.run_js("""const d = { op: 'replace', old: '- a', new: '' };
          console.log(JSON.stringify([c.applyEdit('- a\\n- b\\n', d), c.applyEdit('- b\\n', d)]))""")
        self.assertEqual(got, [{"state": "ready", "markdown": "- b\n"}, {"state": "applied"}])

    def test_apply_is_exact_and_never_twice(self):
        got = self.run_js("""const r = { op: 'replace', old: '- cost', new: '- cost and price' }, a = { op: 'append', new: '- z' };
          console.log(JSON.stringify([c.applyEdit('- cost\\n', r), c.applyEdit('- cost and price\\n', r), c.applyEdit('- cost\\n- cost', r),
            c.applyEdit('other', r), c.applyEdit('- y\\n', a), c.applyEdit('- y\\n- z\\n', a)]))""")
        self.assertEqual(got[0], {"state": "ready", "markdown": "- cost and price\n"})
        self.assertEqual([g["state"] for g in got[1:]], ["applied", "stale", "stale", "ready", "applied"])
        self.assertEqual(got[4]["markdown"], "- y\n- z\n")


class TestWiring(unittest.TestCase):
    def test_buttons_and_no_prefilled_text(self):
        app, chat, notes, ui = ((ASSETS / f).read_text(encoding="utf-8") for f in ("app.js", "chat.js", "notes.js", "ui.js"))
        self.assertIn('class: "nav-row"', app)
        self.assertNotIn("Chat with Claude\"),", app)
        self.assertIn('class: "course-chat"', app)
        self.assertIn('data-act="chat"', notes)
        self.assertNotIn("HINT_PROMPT", chat)
        self.assertNotIn("DISCUSS_PROMPT", chat)
        code = "\n".join(line.split("//")[0] for line in chat.splitlines())       # hors commentaires
        self.assertNotRegex(code, "[\U0001F300-\U0001FAFF]")                   # aucune emoji dans le chat
        self.assertIn('closest("#drawer")', ui)
        self.assertIn("if (S.started && S.open && S.page && inQuiz(S.page.name) && !inQuiz(p && p.name)) close();", chat)
        self.assertIn('askRow("Anything to specify first? (optional)"', chat)
        self.assertIn("askBeforeSaving", chat)
        self.assertIn("if (info) revise(info); else apply();", chat)
        self.assertIn("D.drawer.replaceChildren(widthGrip(), ", chat)
        self.assertIn(".tabbar .pills-front { margin-left: auto; }", (ASSETS / "chat.css").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
