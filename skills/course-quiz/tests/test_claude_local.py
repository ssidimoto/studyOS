"""Tests de l'exécution locale de Claude Code (claude_local) :
python3 -m unittest discover <skill>/tests -p 'test_claude_local.py'

Aucun test n'appelle la vraie CLI : $QUIZ_CLAUDE_BIN pointe sur tests/fake_claude.py.
"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
import quizlib as ql  # noqa: E402
import chat_store as cs  # noqa: E402
import claude_local as cl  # noqa: E402
import serve  # noqa: E402
import fake_claude  # noqa: E402  (le faux binaire, importé pour ses constantes)
import test_quiz as base  # noqa: E402  (module importé, pas ses classes : pas de double exécution)

FAKE = str(HERE / "fake_claude.py")
UID = "12345678-1234-1234-1234-123456789abc"
UID2 = "22345678-1234-1234-1234-123456789abc"
TEXT = fake_claude.TEXT
PROMPT = "<cq-context>\nDate : 2026-09-15\n</cq-context>\n\nExplique-moi les forces de Porter"


class Base(unittest.TestCase):
    """Racine, dossier de chat et binaire claude temporaires : jamais la vraie CLI ni ~/.claude/projects."""

    def setUp(self):
        self.assertTrue(os.access(FAKE, os.X_OK), "tests/fake_claude.py doit être exécutable (chmod +x)")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.work = self.tmp / "work"
        self.work.mkdir(parents=True)
        self.log = self.tmp / "calls.jsonl"
        env = mock.patch.dict(os.environ, {"QUIZ_CHAT_CWD": str(self.work), "QUIZ_QUIET": "1",
                                           "QUIZ_CLAUDE_PROJECTS": str(self.tmp / "projects"),
                                           "QUIZ_CLAUDE_BIN": FAKE, "FAKE_CLAUDE_LOG": str(self.log),
                                           "FAKE_CLAUDE_MODE": "ok", "FAKE_CLAUDE_SLEEP": "5"})
        env.start()
        self.addCleanup(env.stop)
        self.root = self.tmp / "root"
        quiz = base.fixture()
        ql.write_json_atomic(self.root / "Ma1" / "Test" / "quizzes" / "W01" / "quiz.json", quiz)
        self.addCleanup(self.cleanup_runner)

    def cleanup_runner(self):
        cl.RUNNER.shutdown()
        for chat_id in list(cl.RUNNER._slots):  # un test en échec ne doit pas laisser un créneau derrière lui
            cl.RUNNER.release(chat_id)

    def turn(self, **kw):
        t = {"chat_id": UID, "session_id": UID, "cwd": str(self.work), "prompt": PROMPT,
             "system_prompt": "Tu es le tuteur de révision.", "title": "Ma1 · Test · W01",
             "mode": "tutor", "first": True}
        t.update(kw)
        return t

    def calls(self):
        """Invocations du faux binaire, les plus anciennes d'abord."""
        if not self.log.is_file():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def run_turn(self, turn=None, **kw):
        return list(cl.RUNNER.run(turn or self.turn(), root=self.root, **kw))

    def transcript(self, session=UID):
        return cs.transcript_path(session, self.work)


# --------------------------------------------------------------------------- environnement et binaire

class TestEnv(Base):
    def test_clean_env(self):
        src = {"PATH": "/bin", "HOME": "/home/x", "CLAUDECODE": "1", "AI_AGENT": "claude",
               "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_SSE_PORT": "1", "CLAUDE_API_KEY": "secret",
               "CLAUDE_CONFIG_DIR": "/home/x/.claude"}
        env = cl.clean_env(src)
        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(env["HOME"], "/home/x")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/home/x/.claude")
        self.assertEqual(env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")
        for gone in ("CLAUDECODE", "AI_AGENT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_API_KEY"):
            self.assertNotIn(gone, env, gone)
        self.assertEqual(src["CLAUDECODE"], "1")  # la source n'est pas modifiée

    def test_clean_env_default_base(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "QUIZ_CHAT_MODEL": "sonnet"}):
            env = cl.clean_env()
        self.assertNotIn("CLAUDECODE", env)
        self.assertEqual(env["QUIZ_CHAT_MODEL"], "sonnet")
        self.assertIn("CLAUDECODE", os.environ)  # os.environ n'est pas touché

    def test_env_for_prefixes_path(self):
        env = cl._env_for(FAKE)
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(Path(FAKE).resolve().parent))

    def test_find_claude(self):
        self.assertEqual(cl.find_claude(), FAKE)
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(self.tmp / "nulle-part")}):
            self.assertIsNone(cl.find_claude())
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(self.tmp)}):  # un dossier passe aussi X_OK
            self.assertIsNone(cl.find_claude())
        bare = dict(os.environ)
        bare.pop("QUIZ_CLAUDE_BIN")
        with mock.patch.dict(os.environ, bare, clear=True), \
                mock.patch.object(cl.shutil, "which", lambda name: "/usr/bin/claude"):
            self.assertEqual(cl.find_claude(), "/usr/bin/claude")
        with mock.patch.dict(os.environ, bare, clear=True), \
                mock.patch.object(cl.shutil, "which", lambda name: None), \
                mock.patch.object(cl.Path, "home", staticmethod(lambda: self.tmp)):
            self.assertIsNone(cl.find_claude())
            local = self.tmp / ".local" / "bin" / "claude"
            local.parent.mkdir(parents=True)
            local.write_text("#!/bin/sh\n", encoding="utf-8")
            local.chmod(0o755)
            self.assertEqual(cl.find_claude(), str(local))
            for version in ("v18.0.0", "v20.11.1", "v9.1.0"):
                nvm = self.tmp / ".nvm" / "versions" / "node" / version / "bin" / "claude"
                nvm.parent.mkdir(parents=True)
                nvm.write_text("#!/bin/sh\n", encoding="utf-8")
                nvm.chmod(0o755)
            self.assertEqual(cl.find_claude(), str(self.tmp / ".nvm/versions/node/v20.11.1/bin/claude"))


# --------------------------------------------------------------------------- ligne de commande

class TestBuildCommand(Base):
    def cmd(self, **kw):
        return cl.build_command(FAKE, self.turn(**kw), "sonnet", root=self.root)

    def test_first_turn(self):
        cmd = self.cmd()
        self.assertEqual(cmd[:2], [FAKE, "-p"])
        for flag in ("--output-format=stream-json", "--verbose", "--include-partial-messages", "--model=sonnet",
                     "--tools=Read,Glob,Grep", "--permission-mode=dontAsk", "--strict-mcp-config",
                     "--disable-slash-commands", f"--max-turns={cl.MAX_TURNS}"):
            self.assertIn(flag, cmd, flag)
        self.assertIn(f"--session-id={UID}", cmd)
        self.assertIn("--name=Ma1 · Test · W01", cmd)
        self.assertIn("--append-system-prompt=Tu es le tuteur de révision.", cmd)
        self.assertFalse([a for a in cmd if a.startswith("--resume")])

    def test_no_allowed_tools_and_no_prompt(self):
        """--allowedTools nu ouvrirait tout le disque ; le prompt part sur stdin, jamais en argument."""
        cmd = self.cmd()
        self.assertFalse([a for a in cmd if "allowedTools" in a and "disallowed" not in a])
        self.assertNotIn(PROMPT, cmd)
        self.assertFalse([a for a in cmd if PROMPT in a or "Explique-moi les forces" in a])
        self.assertIn("--strict-mcp-config", cmd)  # sinon : 40 outils MCP (Gmail, Drive) dans l'enfant

    def test_tutor_dirs(self):
        cmd = self.cmd()
        self.assertEqual([a for a in cmd if a.startswith("--add-dir=")],
                         [f"--add-dir={self.root.resolve()}", f"--add-dir={ql.VAULT.resolve()}"])
        self.assertFalse([a for a in cmd if a.startswith("--disallowedTools=")])

    def test_hint_dirs_and_denials(self):
        cmd = self.cmd(mode="hint")
        self.assertEqual([a for a in cmd if a.startswith("--add-dir=")], [f"--add-dir={ql.VAULT.resolve()}"])
        root = str(self.root.resolve()).lstrip("/")
        work = str(self.work.resolve()).lstrip("/")
        self.assertEqual([a for a in cmd if a.startswith("--disallowedTools=")],
                         [f"--disallowedTools=Read(//{root}/**/quiz.json)",
                          f"--disallowedTools=Read(//{root}/**/correction.md)",
                          f"--disallowedTools=Read(//{root}/**/attempts/**)",
                          f"--disallowedTools=Read(//{work}/chats.json)"])

    def test_resume(self):
        cmd = self.cmd(first=False)
        self.assertIn(f"--resume={UID}", cmd)
        for absent in ("--session-id", "--name", "--append-system-prompt"):
            self.assertFalse([a for a in cmd if a.startswith(absent)], absent)
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual([a for a in cmd if a.startswith("--add-dir=")],
                         [f"--add-dir={self.root.resolve()}", f"--add-dir={ql.VAULT.resolve()}"])

    def test_title_cleaned(self):
        cmd = self.cmd(title="Un titre\nsur deux lignes  " + "x" * 200)
        name = [a for a in cmd if a.startswith("--name=")][0][len("--name="):]
        self.assertNotIn("\n", name)
        self.assertLessEqual(len(name), cl.MAX_TITLE)
        self.assertTrue(name.startswith("Un titre sur deux lignes x"))
        self.assertFalse([a for a in cl.build_command(FAKE, self.turn(title=" "), "sonnet") if a.startswith("--name=")])

    def test_effort_and_model(self):
        with mock.patch.object(cl, "EFFORT", "high"), mock.patch.object(cl, "MAX_TURNS", 4):
            cmd = cl.build_command(FAKE, self.turn(), "opus", root=self.root)
        self.assertIn("--effort=high", cmd)
        self.assertIn("--max-turns=4", cmd)
        self.assertIn("--model=opus", cmd)
        self.assertIn(f"--model={cl.DEFAULT_MODEL}", cl.build_command(FAKE, self.turn(), None, root=self.root))


# --------------------------------------------------------------------------- lecture du flux

class TestParse(unittest.TestCase):
    def test_deltas(self):
        seen = set()
        text = {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "a"}}}
        self.assertEqual(cl.parse_event(text, seen), [{"type": "delta", "text": "a"}])
        for ignored in ({"type": "stream_event", "event": {"type": "content_block_delta",
                                                           "delta": {"type": "thinking_delta", "thinking": "…"}}},
                        {"type": "stream_event", "event": {"type": "content_block_delta",
                                                           "delta": {"type": "input_json_delta", "partial_json": "{"}}},
                        {"type": "stream_event", "event": {"type": "message_stop"}},
                        {"type": "system", "subtype": "status"},
                        {"type": "system", "subtype": "permission_denied", "tool": "Read"},
                        {"type": "rate_limit_event"},
                        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
                        "pas un objet"):
            self.assertEqual(cl.parse_event(ignored, seen), [], ignored)

    def test_assistant_text_not_counted(self):
        """Le texte des événements assistant est déjà arrivé en deltas : il ne produit aucun événement."""
        msg = {"type": "assistant", "message": {"id": "msg_1", "content": [{"type": "text", "text": "déjà reçu"}]}}
        self.assertEqual(cl.parse_event(msg, set()), [])

    def test_tools_deduplicated(self):
        seen = set()
        block = {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/a/b.md", "limit": 3}}
        msg = {"type": "assistant", "message": {"id": "msg_1", "content": [block]}}
        self.assertEqual(cl.parse_event(msg, seen), [{"type": "tool", "name": "Read", "detail": "/a/b.md"}])
        self.assertEqual(cl.parse_event(msg, seen), [])
        grep = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "Grep",
                                                              "input": {"pattern": "porter", "path": "/v"}}]}}
        self.assertEqual(cl.parse_event(grep, seen), [{"type": "tool", "name": "Grep", "detail": "porter"}])
        bare = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t3", "input": {}}]}}
        self.assertEqual(cl.parse_event(bare, seen), [{"type": "tool", "name": "outil", "detail": ""}])

    def test_detail_matches_chat_store(self):
        """Direct et rechargement depuis le transcript doivent produire exactement la même ligne d'outil."""
        self.assertEqual(cl.TOOL_DETAIL_KEYS, cs.TOOL_DETAIL_KEYS)
        self.assertEqual(cl.MAX_TEXT, cs.MAX_TEXT)   # sinon 400 (Invalid) au lieu du 413 attendu par chat.js
        for inp in ({"pattern": "x" * 400}, {"file_path": "/a/" + "b" * 400 + ".md"}, {"query": "  deux   mots  "}):
            self.assertEqual(cl._detail(inp), cs._tool_detail(inp), inp)

    def test_fail_message(self):
        self.assertIn("trop d'étapes", cl._fail_message({"subtype": "error_max_turns", "errors": ["x"]}, 1, ""))
        self.assertIn("API Error", cl._fail_message({"subtype": "error_during_execution", "is_error": True,
                                                     "result": "API Error: 500"}, 1, ""))
        self.assertIn("code 1", cl._fail_message(None, 1, "boum"))
        self.assertIn("boum", cl._fail_message(None, 1, "boum"))
        self.assertIn("aucun résultat", cl._fail_message(None, 0, ""))


# --------------------------------------------------------------------------- exécution d'un tour

class TestRun(Base):
    def test_success(self):
        events = self.run_turn()
        self.assertEqual([e["type"] for e in events], ["start", "delta", "delta", "delta", "tool", "tool", "done"])
        start, done = events[0], events[-1]
        self.assertEqual((start["chat_id"], start["session_id"], start["model"]), (UID, UID, cl.DEFAULT_MODEL))
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "delta"), TEXT)
        self.assertEqual([(e["name"], Path(e["detail"]).name if e["name"] == "Read" else e["detail"])
                          for e in events if e["type"] == "tool"], [("Read", "CLAUDE.md"), ("Grep", "forces de Porter")])
        self.assertEqual(done["text"], TEXT)
        self.assertEqual((done["cost_usd"], done["duration_ms"], done["turns"]),
                         (fake_claude.COST, fake_claude.DURATION, fake_claude.TURNS))
        self.assertTrue(done["persisted"])
        self.assertIsNotNone(self.transcript())
        self.assertFalse(cl.RUNNER.busy(UID))

    def test_command_and_stdin(self):
        self.run_turn()
        call = self.calls()[0]
        self.assertEqual(call["stdin"], PROMPT)                       # le prompt passe par stdin
        self.assertNotIn(PROMPT, call["argv"])
        self.assertEqual(call["cwd"], os.path.realpath(self.work))
        self.assertIn(f"--session-id={UID}", call["argv"])
        self.assertIn("--strict-mcp-config", call["argv"])
        self.assertNotIn("CLAUDECODE", call["env"])
        self.assertEqual(call["env"]["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")
        self.assertEqual(call["env"]["PATH"].split(os.pathsep)[0], str(Path(FAKE).resolve().parent))

    def test_transcript_and_resume(self):
        self.run_turn()
        path = self.transcript()
        self.assertIsNotNone(path)
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(records[0]["type"], "custom-title")
        self.assertEqual(records[0]["customTitle"], "Ma1 · Test · W01")
        events = self.run_turn(self.turn(first=False))
        self.assertEqual(events[-1]["type"], "done")
        self.assertTrue(events[-1]["persisted"])
        self.assertIn(f"--resume={UID}", self.calls()[1]["argv"])
        self.assertFalse([a for a in self.calls()[1]["argv"] if a.startswith("--session-id")])

    def test_resume_without_transcript_fails(self):
        events = self.run_turn(self.turn(first=False))
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(events[-1]["code"], "claude_failed")
        self.assertIn("code 1", events[-1]["message"])

    def test_failure_modes(self):
        for mode, needle in (("fail", "code 1"), ("error_result", "API Error"),
                             ("no_result", "aucun résultat"), ("max_turns", "trop d'étapes")):
            with self.subTest(mode=mode), mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": mode}):
                events = self.run_turn()
                self.assertEqual(events[0]["type"], "start")
                self.assertEqual(events[-1]["type"], "error", events)
                self.assertEqual(events[-1]["code"], "claude_failed")
                self.assertIn(needle, events[-1]["message"])
                self.assertFalse(cl.RUNNER.busy(UID))

    def test_missing_binary(self):
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(self.tmp / "nulle-part")}):
            events = self.run_turn()
        self.assertEqual([e["type"] for e in events], ["start", "error"])
        self.assertEqual(events[-1]["code"], "claude_failed")

    def test_stop(self):
        events = []
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "slow"}):
            for event in cl.RUNNER.run(self.turn(), root=self.root):
                events.append(event)
                if event["type"] == "delta":
                    self.assertTrue(cl.RUNNER.busy(UID))
                    self.assertTrue(cl.RUNNER.stop(UID))
        self.assertEqual([e["type"] for e in events], ["start", "delta", "error"])
        self.assertEqual(events[-1]["code"], "stopped")
        self.assertEqual(events[1]["text"], fake_claude.CHUNKS[0])   # le début reçu est conservé par l'appelant
        self.assertFalse(cl.RUNNER.busy(UID))
        self.assertFalse(cl.RUNNER.stop(UID))
        self.assertEqual(self.run_turn()[-1]["type"], "done")        # le verrou est libéré : on peut relancer

    def test_stop_before_start(self):
        cl.RUNNER.acquire(UID)
        self.assertTrue(cl.RUNNER.stop(UID))
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "slow"}):
            events = self.run_turn()
        self.assertEqual(events[-1]["code"], "stopped")
        self.assertFalse(cl.RUNNER.busy(UID))

    def test_timeout(self):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "slow"}), mock.patch.object(cl, "TIMEOUT", 0.6):
            events = self.run_turn()
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(events[-1]["code"], "timeout")
        self.assertIn("Claude n'a pas répondu", events[-1]["message"])
        self.assertFalse(cl.RUNNER.busy(UID))

    def test_generator_closed_kills_process(self):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "slow"}):
            gen = cl.RUNNER.run(self.turn(), root=self.root)
            self.assertEqual(next(gen)["type"], "start")
            self.assertEqual(next(gen)["type"], "delta")
            self.assertTrue(cl.RUNNER.busy(UID))
            gen.close()
        self.assertFalse(cl.RUNNER.busy(UID))
        self.assertEqual(cl.RUNNER.active(), 0)

    def test_shutdown_hard_kills_stubborn_child(self):
        """atexit : SIGTERM ignoré → SIGKILL synchrone (les threads daemon ne tournent plus pendant atexit)."""
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "stubborn"}):
            gen = cl.RUNNER.run(self.turn(), root=self.root)
            try:
                self.assertEqual(next(gen)["type"], "start")
                self.assertEqual(next(gen)["type"], "delta")
                with cl.RUNNER._lock:
                    proc = cl.RUNNER._slots[UID]["proc"]
                cl.RUNNER.shutdown()
                self.assertIsNotNone(proc.poll(), "le processus doit être mort quand shutdown() rend la main")
            finally:
                gen.close()
        self.assertEqual(cl.RUNNER.active(), 0)

    def test_busy_and_capacity(self):
        cl.RUNNER.acquire(UID)
        self.assertTrue(cl.RUNNER.busy(UID))
        with self.assertRaises(cl.Busy):
            cl.RUNNER.acquire(UID)
        with mock.patch.object(cl, "MAX_PROCS", 1), self.assertRaises(cl.Capacity):
            cl.RUNNER.acquire(UID2)
        cl.RUNNER.acquire(UID2)
        self.assertEqual(cl.RUNNER.active(), 2)
        cl.RUNNER.release(UID2)
        cl.RUNNER.release(UID)
        self.assertEqual(cl.RUNNER.active(), 0)
        self.assertFalse(cl.RUNNER.busy(UID))

    def test_run_adopts_then_refuses(self):
        """run adopte le créneau posé par acquire, et refuse un second tour simultané."""
        cl.RUNNER.acquire(UID)
        gen = cl.RUNNER.run(self.turn(), root=self.root)
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "slow"}):
            self.assertEqual(next(gen)["type"], "start")
            with self.assertRaises(cl.Busy):
                next(cl.RUNNER.run(self.turn(), root=self.root))
            gen.close()
        self.assertEqual(cl.RUNNER.active(), 0)

    def test_parallel_turns(self):
        """Deux chats en parallèle : chacun son processus, chacun son créneau."""
        out = {}

        def go(chat_id):
            out[chat_id] = list(cl.RUNNER.run(self.turn(chat_id=chat_id, session_id=chat_id), root=self.root))

        threads = [threading.Thread(target=go, args=(cid,)) for cid in (UID, UID2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual({cid: out[cid][-1]["type"] for cid in (UID, UID2)}, {UID: "done", UID2: "done"})
        self.assertEqual(cl.RUNNER.active(), 0)
        self.assertEqual(len(self.calls()), 2)


# --------------------------------------------------------------------------- statut

class TestStatus(Base):
    def test_available(self):
        st = cl.status()
        self.assertEqual((st["available"], st["bin"], st["model"]), (True, FAKE, cl.DEFAULT_MODEL))
        self.assertEqual(st["version"], fake_claude.VERSION.split()[0])
        self.assertEqual(st["max_procs"], cl.MAX_PROCS)

    def test_unavailable(self):
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(self.tmp / "nulle-part")}):
            st = cl.status()
        self.assertEqual((st["available"], st["bin"], st["version"]), (False, None, None))

    def test_version_uses_the_run_environment(self):
        """`claude` n'est souvent qu'un lanceur qui appelle un voisin par le PATH : --version doit voir
        le même environnement que Runner.run, sinon un chat qui marche est annoncé indisponible."""
        folder = self.tmp / "launcher"
        folder.mkdir()
        helper = folder / "fake-node-claude"
        helper.write_text(f"#!/bin/sh\necho '{fake_claude.VERSION}'\n", encoding="utf-8")
        helper.chmod(0o755)
        launcher = folder / "claude"
        launcher.write_text('#!/bin/sh\nexec fake-node-claude "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(launcher), "PATH": "/usr/bin:/bin"}):
            st = cl.status()
        self.assertEqual((st["available"], st["version"]), (True, fake_claude.VERSION.split()[0]))

    def test_version_failure(self):
        """Binaire présent mais muet ou en échec : indisponible, sans exception."""
        with mock.patch.object(cl.subprocess, "run", mock.Mock(side_effect=OSError("boom"))):
            self.assertIsNone(cl._version(FAKE))
            st = cl.status()
        self.assertEqual((st["available"], st["bin"], st["version"]), (False, FAKE, None))
        broken = self.tmp / "broken-claude"
        broken.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
        broken.chmod(0o755)
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(broken)}):
            self.assertFalse(cl.status()["available"])


# --------------------------------------------------------------------------- HTTP

class TestHTTP(Base):
    def setUp(self):
        super().setUp()
        self.recorded = []
        prep = mock.patch.object(cs, "prepare_turn", self.prepare)
        prep.start()
        self.addCleanup(prep.stop)
        rec = mock.patch.object(cs, "record_turn", self.record)
        rec.start()
        self.addCleanup(rec.stop)
        self.server = serve.make_server(self.root, 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def prepare(self, root, chat_id, text, page=None):
        self.assertEqual(Path(root), self.root)
        return self.turn(chat_id=chat_id, session_id=chat_id, prompt=f"<cq-context>\np={page}\n</cq-context>\n\n{text}")

    def record(self, root, chat_id, **kw):
        self.recorded.append((chat_id, kw))
        return None

    def req(self, method, path, body=None, headers=None, raw=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        head = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json"
        head.update(headers or {})
        conn.request(method, path, body=data, headers=head)
        resp = conn.getresponse()
        content = resp.read()
        status, ctype = resp.status, resp.getheader("Content-Type")
        conn.close()
        if raw:
            return status, ctype, content
        try:
            return status, json.loads(content)
        except ValueError:
            return status, content

    def stream(self, text="Explique-moi", chat_id=UID):
        status, ctype, content = self.req("POST", f"/api/chats/{chat_id}/messages", {"text": text}, raw=True)
        lines = [json.loads(line) for line in content.decode("utf-8").splitlines() if line.strip()]
        return status, ctype, lines

    def test_stream(self):
        status, ctype, lines = self.stream()
        self.assertEqual((status, ctype), (200, "application/x-ndjson; charset=utf-8"))
        self.assertEqual([e["type"] for e in lines], ["start", "delta", "delta", "delta", "tool", "tool", "done"])
        self.assertEqual(lines[0]["chat_id"], UID)
        self.assertEqual(lines[-1]["text"], TEXT)
        self.assertTrue(lines[-1]["persisted"])
        chat_id, kw = self.recorded[0]
        self.assertEqual(chat_id, UID)
        self.assertEqual((kw["reply_text"], kw["persisted"], kw["cost_usd"], kw["error"]),
                         (TEXT, True, fake_claude.COST, None))
        self.assertIn("Explique-moi", kw["user_text"])
        self.assertFalse(cl.RUNNER.busy(UID))
        argv = self.calls()[0]["argv"]                                # h.root arrive bien jusqu'à build_command
        self.assertEqual([a for a in argv if a.startswith("--add-dir=")],
                         [f"--add-dir={self.root.resolve()}", f"--add-dir={ql.VAULT.resolve()}"])
        self.assertIn("--strict-mcp-config", argv)
        self.assertFalse([a for a in argv if "allowedTools" in a and "disallowed" not in a])

    def test_hint_mode_confinement(self):
        """Mode indice de bout en bout : pas d'accès à la racine EPFL, refus construits sur la racine servie."""
        def prepare(root, chat_id, text, page=None):
            return self.turn(chat_id=chat_id, session_id=chat_id, mode="hint")

        with mock.patch.object(cs, "prepare_turn", prepare):
            self.assertEqual(self.stream()[2][-1]["type"], "done")
        argv = self.calls()[0]["argv"]
        self.assertEqual([a for a in argv if a.startswith("--add-dir=")], [f"--add-dir={ql.VAULT.resolve()}"])
        root = str(self.root.resolve()).lstrip("/")
        work = str(self.work.resolve()).lstrip("/")
        self.assertEqual([a for a in argv if a.startswith("--disallowedTools=")],
                         [f"--disallowedTools=Read(//{root}/**/quiz.json)",
                          f"--disallowedTools=Read(//{root}/**/correction.md)",
                          f"--disallowedTools=Read(//{root}/**/attempts/**)",
                          f"--disallowedTools=Read(//{work}/chats.json)"])

    def test_slot_released_when_stream_cannot_open(self):
        """Client coupé avant les en-têtes : start_stream lève, le créneau doit être rendu (sinon 409 à vie)."""
        with mock.patch.object(serve.Handler, "start_stream", mock.Mock(side_effect=ConnectionResetError("RST"))):
            status, body = self.req("POST", f"/api/chats/{UID}/messages", {"text": "x"})
        self.assertEqual(status, 500)
        self.assertIn("error", body)
        self.assertEqual(cl.RUNNER.active(), 0)
        self.assertFalse(cl.RUNNER.busy(UID))
        self.assertEqual(self.calls(), [])                            # claude n'a jamais été lancé
        self.assertEqual(self.stream()[2][-1]["type"], "done")        # la conversation reste utilisable

    def test_failed_turn_cost_recorded(self):
        """Un tour en échec a quand même été facturé : le coût doit arriver jusqu'à record_turn."""
        for mode in ("max_turns", "error_result"):
            with self.subTest(mode=mode), mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": mode}):
                self.recorded.clear()
                lines = self.stream()[2]
                self.assertEqual(lines[-1]["code"], "claude_failed")
                self.assertNotIn("cost_usd", lines[-1])               # champs de l'événement error figés
                self.assertEqual(self.recorded[0][1]["cost_usd"], fake_claude.COST)

    def test_page_forwarded(self):
        self.req("POST", f"/api/chats/{UID}/messages", {"text": "salut", "page": {"name": "take", "ctx": {}}})
        self.assertIn("p={'name': 'take', 'ctx': {}}", self.recorded[0][1]["user_text"])

    def test_partial_text_recorded_on_error(self):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "no_result"}):
            status, _, lines = self.stream()
        self.assertEqual(status, 200)
        self.assertEqual(lines[-1]["type"], "error")
        self.assertEqual(lines[-1]["code"], "claude_failed")
        self.assertEqual(self.recorded[0][1]["reply_text"], TEXT)     # le texte déjà reçu est conservé
        self.assertEqual(self.recorded[0][1]["error"], "claude_failed")

    def test_bad_requests(self):
        self.assertEqual(self.req("POST", "/api/chats/pas-un-uuid/messages", {"text": "x"})[0], 404)
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/messages", {"text": "   "})[0], 400)
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/messages", {})[0], 400)
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/messages", {"text": "x" * (cl.MAX_TEXT + 1)})[0], 413)
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/messages", None,
                                  {"Content-Type": "text/plain", "Content-Length": "0"})[0], 415)
        self.assertEqual(self.req("GET", f"/api/chats/{UID}/messages")[0], 405)
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/inconnu", {"text": "x"})[0], 404)
        self.assertEqual(self.recorded, [])
        self.assertEqual(cl.RUNNER.active(), 0)

    def test_chat_unknown_and_invalid(self):
        with mock.patch.object(cs, "prepare_turn", mock.Mock(side_effect=cs.NotFound("chat introuvable"))):
            status, body = self.req("POST", f"/api/chats/{UID}/messages", {"text": "x"})
        self.assertEqual((status, body["error"]), (404, "chat introuvable"))
        self.assertEqual(cl.RUNNER.active(), 0)                      # créneau libéré
        with mock.patch.object(cs, "prepare_turn", mock.Mock(side_effect=cs.Invalid("message vide"))):
            status, body = self.req("POST", f"/api/chats/{UID}/messages", {"text": "x"})
        self.assertEqual((status, body["error"]), (400, "message vide"))
        self.assertEqual(cl.RUNNER.active(), 0)

    def test_unavailable(self):
        with mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(self.tmp / "nulle-part")}):
            status, body = self.req("POST", f"/api/chats/{UID}/messages", {"text": "x"})
            self.assertEqual(status, 503)
            self.assertIn("error", body)
            self.assertEqual(self.req("GET", "/api/claude/status")[1]["available"], False)
        self.assertEqual(cl.RUNNER.active(), 0)

    def test_busy_and_capacity(self):
        cl.RUNNER.acquire(UID)
        self.addCleanup(cl.RUNNER.release, UID)
        status, body = self.req("POST", f"/api/chats/{UID}/messages", {"text": "x"})
        self.assertEqual(status, 409)
        self.assertIn("error", body)
        with mock.patch.object(cl, "MAX_PROCS", 1):
            self.assertEqual(self.req("POST", f"/api/chats/{UID2}/messages", {"text": "x"})[0], 429)
        self.assertEqual(self.recorded, [])

    def test_stop_route(self):
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/stop", {}), (200, {"stopped": False}))
        cl.RUNNER.acquire(UID)
        self.addCleanup(cl.RUNNER.release, UID)
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/stop", {}), (200, {"stopped": True}))
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/stop", None,
                                  {"Content-Type": "text/plain", "Content-Length": "0"})[0], 415)
        self.assertEqual(self.req("POST", "/api/chats/pas-un-uuid/stop", {})[0], 404)

    def test_stop_during_stream(self):
        done = threading.Event()
        out = {}
        mark = self.tmp / "premier-delta"

        def send():
            with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "slow", "FAKE_CLAUDE_MARK": str(mark)}):
                out["lines"] = self.stream()[2]
            done.set()

        thread = threading.Thread(target=send, daemon=True)
        thread.start()
        for _ in range(200):          # attend le 1er delta émis (busy seul arrive trop tôt : course)
            if cl.RUNNER.busy(UID) and mark.exists():
                break
            threading.Event().wait(0.05)
        self.assertTrue(cl.RUNNER.busy(UID))
        self.assertTrue(mark.exists())
        self.assertEqual(self.req("POST", f"/api/chats/{UID}/stop", {}), (200, {"stopped": True}))
        self.assertTrue(done.wait(30))
        thread.join(5)
        self.assertEqual(out["lines"][-1]["code"], "stopped")
        self.assertEqual(self.recorded[0][1]["error"], "stopped")
        self.assertEqual(self.recorded[0][1]["reply_text"], fake_claude.CHUNKS[0])

    def test_status_route(self):
        status, body = self.req("GET", "/api/claude/status")
        self.assertEqual(status, 200)
        self.assertEqual((body["available"], body["bin"], body["model"]), (True, FAKE, cl.DEFAULT_MODEL))
        self.assertEqual(body["version"], fake_claude.VERSION.split()[0])
        self.assertEqual(body["max_procs"], cl.MAX_PROCS)
        self.assertEqual(self.req("POST", "/api/claude/status", {})[0], 404)   # serve.py ne route pas ce POST

    def test_client_gone(self):
        """Le client raccroche pendant le flux : le tour va à son terme et est journalisé."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", f"/api/chats/{UID}/messages", body=json.dumps({"text": "x"}).encode(),
                     headers={"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
        conn.getresponse().read(1)
        conn.close()
        for _ in range(300):
            if self.recorded:
                break
            threading.Event().wait(0.05)
        self.assertEqual(len(self.recorded), 1)
        self.assertEqual(self.recorded[0][1]["reply_text"], TEXT)
        self.assertFalse(cl.RUNNER.busy(UID))


if __name__ == "__main__":
    unittest.main()
