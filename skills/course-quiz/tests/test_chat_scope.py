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
        got = self.run_js("""console.log(JSON.stringify([c.extractEdits('Here.\\n<cq-edit>{"op":"append","note":"cheat","new":"- x"}</cq-edit>'),
          c.extractEdits('Here. <cq-edit>{"op":'), c.extractEdits('Here. <cq-e'), c.extractEdits('<cq-edit>{"op":"delete","new":"x"}</cq-edit>')]))""")
        self.assertEqual(got[0]["text"], "Here.")
        self.assertEqual(got[0]["proposals"][0]["new"], "- x")
        self.assertEqual([g["text"] for g in got[1:3]], ["Here.", "Here."])
        self.assertEqual(got[3]["proposals"], [])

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
        self.assertIn('closest("#drawer")', ui)


if __name__ == "__main__":
    unittest.main()
