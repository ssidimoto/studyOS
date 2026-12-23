"""Notes d'un cours (scripts/notes.py) : stockage, révisions, tags, épingles, corbeille, ajout d'une puce, limites, garde-fous
(liens symboliques, index illisible), cheat sheet intégrée, isolation des modules, compte de /api/index, provenance `where: "note"`.

Serveur sur un port éphémère, racine temporaire (cours Ma1/Test, quiz de la fixture), faux `claude` pour la provenance : aucun
appel à la vraie CLI, jamais ~/Documents/EPFL.

    python3 -m unittest discover -s tests -p 'test_notes.py'
"""
import ast
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import quizlib as ql  # noqa: E402
import serve  # noqa: E402

FAKE = HERE / "fake_claude.py"
SLUG = "ma1-test"
BASE = f"/api/courses/{SLUG}/notes"
CHEAT = f"/api/courses/{SLUG}/cheatsheet"
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
ID = re.compile(r"^[a-z0-9]{10}$")


def rev(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class NotesCase(unittest.TestCase):
    """Un serveur et une racine temporaire par classe ; les notes et la cheat sheet sont remises à zéro avant chaque test."""

    @classmethod
    def setUpClass(cls):
        os.environ["QUIZ_QUIET"] = "1"
        cls.tmp = Path(tempfile.mkdtemp())
        cls.root = cls.tmp / "root"
        cls.quizzes = cls.root / "Ma1" / "Test" / "quizzes"
        (cls.quizzes / "W01").mkdir(parents=True)
        shutil.copy(HERE / "fixture-quiz.json", cls.quizzes / "W01" / "quiz.json")
        cls.server = serve.make_server(cls.root, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.mod = serve.load_api_module("notes")
        cls.cs = serve.load_api_module("cheatsheet")
        cls.notes = cls.quizzes / "notes"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        if self.notes.is_symlink():
            self.notes.unlink()
        else:
            shutil.rmtree(self.notes, ignore_errors=True)
        for name in ("cheatsheet.md", "cheatsheet.meta.json"):
            (self.quizzes / name).unlink(missing_ok=True)
        shutil.rmtree(self.quizzes / ".cheatsheet-history", ignore_errors=True)
        self.log = self.tmp / "claude.log"
        self.log.unlink(missing_ok=True)
        patch = mock.patch.dict(os.environ, {"QUIZ_CLAUDE_BIN": str(FAKE), "FAKE_CLAUDE_LOG": str(self.log), "QUIZ_CHEAT_TIMEOUT": "20"})
        patch.start()
        self.addCleanup(patch.stop)
        for var in ("FAKE_CLAUDE_CHEAT", "FAKE_CLAUDE_SLEEP", "FAKE_CLAUDE_MARK", "QUIZ_CHEAT_MODEL"):
            os.environ.pop(var, None)

    def tearDown(self):
        end = time.time() + 15
        course = ql.find_course(self.root, SLUG)
        while time.time() < end and self.cs.JOBS.active(course):
            time.sleep(0.05)

    # -- aides
    def req(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        content = r.read()
        c.close()
        try:
            return r.status, json.loads(content), r
        except ValueError:
            return r.status, content, r

    def create(self, expect=201, **body):
        st, data, _ = self.req("POST", BASE, body)
        self.assertEqual(st, expect, data)
        return data

    def get(self, note_id, expect=200):
        st, data, _ = self.req("GET", f"{BASE}/{note_id}")
        self.assertEqual(st, expect, data)
        return data

    def listing(self):
        st, data, _ = self.req("GET", BASE)
        self.assertEqual(st, 200, data)
        return data

    def ids(self):
        return [n["id"] for n in self.listing()["notes"]]

    def put(self, note, markdown, expect=200, revision=None):
        st, data, _ = self.req("PUT", f"{BASE}/{note['id']}", {"markdown": markdown, "revision": note["revision"] if revision is None else revision})
        self.assertEqual(st, expect, data)
        return data

    def patch(self, note_id, body, expect=200):
        st, data, _ = self.req("PATCH", f"{BASE}/{note_id}", body)
        self.assertEqual(st, expect, data)
        return data

    def append(self, note_id, text, label=None, expect=200):
        body = {"text": text} if label is None else {"text": text, "label": label}
        st, data, _ = self.req("POST", f"{BASE}/{note_id}/append", body)
        self.assertEqual(st, expect, data)
        return data

    def file(self, note_id):
        return self.notes / f"{note_id}.md"

    def index_json(self):
        return json.loads((self.notes / "index.json").read_text(encoding="utf-8"))

    def seed(self, n, prefix="n"):
        """n notes écrites à la main (fichiers + index), sans passer par l'API : ids `n000000000`…"""
        self.notes.mkdir(parents=True, exist_ok=True)
        entries = {}
        for i in range(n):
            nid = f"{prefix}{i:09d}"
            (self.notes / f"{nid}.md").write_text(f"note {i}\n", encoding="utf-8")
            entries[nid] = {"title": f"Note {i}", "tags": [], "pinned": False, "pin_at": None, "created_at": "2026-01-01T00:00:00+01:00"}
        (self.notes / "index.json").write_text(json.dumps({"version": 1, "pin_seq": 0, "cheat": {"tags": []}, "notes": entries}), encoding="utf-8")
        return list(entries)


class TestRoutes(NotesCase):
    def test_empty_course_lists_only_the_cheat_sheet(self):
        data = self.listing()
        self.assertEqual(data["count"], 1)
        (cheat,) = data["notes"]
        self.assertEqual(cheat, {"id": "cheat", "cheat": True, "title": "Cheat sheet", "tags": [], "pinned": True, "pin_at": 0,
                                 "markdown": "", "revision": "0", "created_at": None, "updated_at": None})
        self.assertFalse(self.notes.exists())                                     # lire n'écrit rien
        self.assertFalse((self.quizzes / "cheatsheet.md").exists())

    def test_unknown_course_note_and_route_shapes(self):
        for method, path, body in (("GET", "/api/courses/nope/notes", None), ("POST", "/api/courses/nope/notes", {}),
                                   ("GET", "/api/courses/nope/notes/cheat", None), ("PUT", "/api/courses/nope/notes/cheat", {"markdown": "", "revision": "0"}),
                                   ("PATCH", "/api/courses/nope/notes/cheat", {"tags": []}), ("DELETE", "/api/courses/nope/notes/abcdefghij", None),
                                   ("POST", "/api/courses/nope/notes/abcdefghij/append", {"text": "x"})):
            st, err, _ = self.req(method, path, body)
            self.assertEqual((st, err["error"]), (404, "course not found"), (method, path))
        for bad in ("abcdefghi", "abcdefghijk", "ABCDEFGHIJ", "abcdefghi-", "cheat2", "..", "a%20b"):
            self.assertEqual(self.req("GET", f"{BASE}/{bad}")[0], 404, bad)
        self.assertEqual(self.get("abcdefghij", expect=404), {"error": "note not found"})
        self.assertEqual(self.req("GET", f"{BASE}/abcdefghij/other")[0], 404)
        self.assertEqual(self.req("GET", f"{BASE}/abcdefghij/append/x")[0], 404)
        self.assertEqual(self.req("GET", f"{BASE}/abcdefghij/append")[0], 405)
        self.assertEqual(self.req("PUT", BASE, {"markdown": "", "revision": ""})[0], 405)
        self.assertEqual(self.req("DELETE", BASE)[0], 405)
        self.assertEqual(self.req("POST", f"{BASE}/abcdefghij", {})[0], 405)
        note = self.create(title="T")
        self.assertEqual(self.req("PATCH", f"{BASE}/{note['id']}/append", {})[0], 405)

    def test_matches_claims_only_course_notes_routes(self):
        self.assertTrue(self.mod.matches("GET", ["courses", "x", "notes"]))
        self.assertTrue(self.mod.matches("POST", ["courses", "x", "notes", "abcdefghij", "append"]))
        for parts in (["courses", "x"], ["courses", "x", "cheatsheet"], ["quizzes", "x", "notes"], ["notes"], []):
            self.assertFalse(self.mod.matches("GET", parts), parts)
        self.assertEqual(serve.API_MODULE_ROUTES["notes"], ("courses", "*", "notes"))
        self.assertTrue(serve.route_claimed("notes", ["courses", "ma1-x", "notes", "abcdefghij", "append"]))
        self.assertFalse(serve.route_claimed("notes", ["courses", "ma1-x", "cheatsheet"]))
        self.assertIn("notes", serve.API_MODULES)
        self.assertIn("notes", serve.FEATURES)

    def test_host_origin_and_content_type(self):
        note = self.create(title="T")
        nid = note["id"]
        self.assertEqual(self.req("GET", BASE, headers={"Host": "evil.example"})[0], 403)
        foreign = {"Origin": "http://evil.example"}
        for method, path, body in (("POST", BASE, {}), ("PUT", f"{BASE}/{nid}", {"markdown": "x", "revision": note["revision"]}),
                                   ("PATCH", f"{BASE}/{nid}", {"title": "x"}), ("DELETE", f"{BASE}/{nid}", None),
                                   ("POST", f"{BASE}/{nid}/append", {"text": "x"})):
            self.assertEqual(self.req(method, path, body, headers=foreign)[0], 403, (method, path))
        self.assertEqual(self.get(nid)["markdown"], "")                                   # rien n'a bougé
        own = {"Origin": f"http://127.0.0.1:{self.port}"}
        self.assertEqual(self.req("GET", BASE, headers=own)[0], 200)
        for method, path in (("POST", BASE), ("PUT", f"{BASE}/{nid}"), ("PATCH", f"{BASE}/{nid}"), ("POST", f"{BASE}/{nid}/append")):
            self.assertEqual(self.req(method, path, raw=b"x=1", headers={"Content-Type": "text/plain"})[0], 415, (method, path))
            self.assertEqual(self.req(method, path)[0], 415, (method, path, "sans corps"))      # un corps JSON est exigé
        self.assertEqual(self.req("DELETE", f"{BASE}/{nid}")[0], 200)                         # DELETE : aucun corps

    def test_unreadable_bodies_are_400_not_500(self):
        note = self.create(title="T")
        deep = b"[" * 100_000 + b"]" * 100_000
        huge = b'{"markdown":' + b"9" * 5000 + b"}"
        json_type = {"Content-Type": "application/json"}
        for raw in (deep, huge, b"[1]", b"{nope"):
            for method, path in (("POST", BASE), ("PUT", f"{BASE}/{note['id']}"), ("PATCH", f"{BASE}/{note['id']}"),
                                 ("POST", f"{BASE}/{note['id']}/append")):
                self.assertEqual(self.req(method, path, raw=raw, headers=json_type)[0], 400, (method, path, raw[:12]))
        self.assertEqual(self.get(note["id"])["title"], "T")

    def test_a_disk_error_gives_a_fixed_500_without_the_path_and_goes_to_the_log(self):
        """quizzes/notes remplacé par un fichier : l'OSError (« [Errno 17] File exists: '<racine>/…' ») ne part pas au client."""
        self.notes.write_text("not a folder", encoding="utf-8")
        self.addCleanup(self.notes.unlink)
        logged = []
        with mock.patch.object(serve.Handler, "log_message", lambda h, fmt, *args: logged.append(fmt % args)):
            st, err, _ = self.req("POST", BASE, {"title": "x"})
        self.assertEqual((st, err), (500, {"error": "notes unavailable: disk error"}))
        for leak in (str(self.tmp), "Errno", str(self.quizzes)):
            self.assertNotIn(leak, json.dumps(err))
        self.assertTrue(any(str(self.notes) in line for line in logged), logged)         # le détail reste au journal
        self.assertEqual(self.listing()["count"], 1)                                      # lire reste possible : liste vide

    def test_ping_does_not_report_the_module_as_broken(self):
        st, ping, _ = self.req("GET", "/api/ping")
        self.assertNotIn("broken_modules", ping)
        self.assertIn("notes", ping["features"])


class TestCreateReadUpdate(NotesCase):
    def test_create_defaults_and_shape(self):
        note = self.create()
        self.assertTrue(ID.match(note["id"]), note["id"])
        self.assertEqual({k: v for k, v in note.items() if k not in ("id", "created_at", "updated_at")},
                         {"cheat": False, "title": "Untitled note", "tags": [], "pinned": False, "pin_at": None, "markdown": "",
                          "revision": rev("")})
        self.assertRegex(note["created_at"], ISO)
        self.assertRegex(note["updated_at"], ISO)
        self.assertEqual(self.file(note["id"]).read_bytes(), b"")
        entry = self.index_json()["notes"][note["id"]]
        self.assertEqual({k: entry[k] for k in ("title", "tags", "pinned", "pin_at")}, {"title": "Untitled note", "tags": [], "pinned": False, "pin_at": None})
        self.assertEqual(entry["created_at"], note["created_at"])
        self.assertEqual(self.index_json()["version"], 1)
        self.assertEqual(self.get(note["id"]), note)

    def test_ids_are_random_not_derived_from_the_title(self):
        ids = {self.create(title="Same title")["id"] for _ in range(8)}
        self.assertEqual(len(ids), 8)
        self.assertTrue(all(ID.match(i) for i in ids))
        self.assertFalse(any("same" in i for i in ids))

    def test_create_with_everything_and_text_is_cleaned(self):
        note = self.create(title="  Exam   traps \n", markdown="line one\r\nline two  \rtab\there\x00\x1b[0m\u202e end\ud800\n", tags=["#Exam", "Hard Part", "exam"])
        self.assertEqual(note["title"], "Exam traps")
        self.assertEqual(note["tags"], ["exam", "hard-part"])
        self.assertEqual(note["markdown"], "line one\nline two  \ntab\there[0m end\n")           # espaces de fin gardés, contrôles retirés
        self.assertEqual(self.file(note["id"]).read_bytes(), note["markdown"].encode("utf-8"))
        self.assertEqual(note["revision"], rev(note["markdown"]))

    def test_title_validation(self):
        for bad in ("", "   ", "\n\t", "x" * 121, 3, ["a"], {"a": 1}):
            st, err, _ = self.req("POST", BASE, {"title": bad})
            self.assertEqual(st, 400, bad)
            self.assertIn("title", err["error"])
        self.assertEqual(self.create(title="x" * 120)["title"], "x" * 120)
        self.assertEqual(self.create(title=None)["title"], "Untitled note")
        self.assertEqual(self.listing()["count"], 3)                                      # les refus n'ont rien créé (cheat + 2)

    def test_tags_validation_and_normalisation(self):
        self.assertEqual(self.create(tags=["  ##Machine Learning  ", "ÉCOLE", "a--b", "-x-", "a_b!", "#", "   ", "x" * 40])["tags"],
                         ["machine-learning", "cole", "a-b", "x", "ab", "x" * 30])
        for bad in ("exam", {"a": 1}, [1], ["a", None], [["a"]]):
            self.assertEqual(self.req("POST", BASE, {"tags": bad})[0], 400, bad)
        twelve = [f"t{i}" for i in range(12)]
        self.assertEqual(self.create(tags=twelve + twelve)["tags"], twelve)               # doublons retirés avant le compte
        st, err, _ = self.req("POST", BASE, {"tags": twelve + ["t12"]})
        self.assertEqual(st, 400)
        self.assertIn("too many tags", err["error"])

    def test_markdown_limits(self):
        self.assertEqual(self.req("POST", BASE, {"markdown": 3})[0], 400)
        exact = "a" * 200_000
        note = self.create(markdown=exact)
        self.assertEqual(len(note["markdown"]), 200_000)
        st, err, _ = self.req("POST", BASE, {"markdown": "é" * 100_001})                     # 200 002 octets UTF-8
        self.assertEqual(st, 413, err)
        self.assertEqual(self.put(note, "a" * 200_001, expect=413)["error"].split(" (")[0], "the note is too large")
        self.assertEqual(self.get(note["id"])["markdown"], exact)

    def test_list_has_full_markdown_and_the_count_includes_the_cheat_sheet(self):
        a = self.create(title="A", markdown="alpha")
        b = self.create(title="B", markdown="beta")
        data = self.listing()
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["notes"][0]["id"], "cheat")
        self.assertEqual({n["id"]: n["markdown"] for n in data["notes"][1:]}, {a["id"]: "alpha", b["id"]: "beta"})

    def test_put_changes_the_text_and_the_revision(self):
        note = self.create(title="T", markdown="first")
        out = self.put(note, "second\n")
        self.assertEqual((out["markdown"], out["revision"]), ("second\n", rev("second\n")))
        self.assertNotEqual(out["revision"], note["revision"])
        self.assertEqual(self.file(note["id"]).read_text(encoding="utf-8"), "second\n")
        self.assertEqual(self.get(note["id"]), out)
        self.assertEqual({k: out[k] for k in ("id", "title", "tags", "created_at")}, {k: note[k] for k in ("id", "title", "tags", "created_at")})

    def test_put_cleans_the_text_like_create(self):
        note = self.create(title="T")
        out = self.put(note, "a\r\nb\x00\u202e\ud800 c  \n")
        self.assertEqual(out["markdown"], "a\nb c  \n")

    def test_put_stale_revision_is_409_with_the_current_note(self):
        note = self.create(title="T", markdown="mine")
        theirs = self.put(note, "theirs")
        st, err, _ = self.req("PUT", f"{BASE}/{note['id']}", {"markdown": "overwrite", "revision": note["revision"]})
        self.assertEqual(st, 409)
        self.assertIn("error", err)
        self.assertEqual({k: v for k, v in err.items() if k != "error"}, theirs)
        self.assertEqual(self.get(note["id"])["markdown"], "theirs")

    def test_put_validation(self):
        note = self.create(title="T")
        url = f"{BASE}/{note['id']}"
        for body in ({}, {"markdown": "x"}, {"revision": note["revision"]}, {"markdown": 3, "revision": note["revision"]},
                     {"markdown": "x", "revision": 3}, {"markdown": "x", "revision": ""}, {"markdown": "x", "revision": None}):
            self.assertEqual(self.req("PUT", url, body)[0], 400, body)
        self.assertEqual(self.req("PUT", f"{BASE}/abcdefghij", {"markdown": "x", "revision": "r"})[0], 404)
        self.assertEqual(self.get(note["id"])["markdown"], "")

    def test_put_with_the_same_text_writes_nothing_and_keeps_the_revision(self):
        note = self.create(title="T", markdown="same\n")
        path = self.file(note["id"])
        old = 1_600_000_000_000_000_000
        os.utime(path, ns=(old, old))
        out = self.put(note, "same\r\n")                                                  # même texte une fois normalisé
        self.assertEqual((out["revision"], out["markdown"]), (note["revision"], "same\n"))
        self.assertEqual(path.stat().st_mtime_ns, old)                                    # aucune écriture
        self.assertEqual(out["updated_at"], self.get(note["id"])["updated_at"])

    def test_a_hand_edited_file_changes_the_revision_for_free(self):
        """Une édition faite dans Obsidian change le texte, donc la révision : l'éditeur resté sur l'ancienne reçoit 409."""
        note = self.create(title="T", markdown="before\n")
        self.file(note["id"]).write_bytes(b"edited in Obsidian\r\nline 2\r\n")
        now = self.get(note["id"])
        self.assertEqual(now["markdown"], "edited in Obsidian\nline 2\n")                    # CRLF lu en LF
        self.assertEqual(now["revision"], rev(now["markdown"]))
        self.assertNotEqual(now["revision"], note["revision"])
        st, err, _ = self.req("PUT", f"{BASE}/{note['id']}", {"markdown": "mine", "revision": note["revision"]})
        self.assertEqual((st, err["markdown"]), (409, now["markdown"]))
        self.assertEqual(self.listing()["notes"][1]["revision"], now["revision"])

    def test_updated_at_is_the_file_mtime_and_created_at_comes_from_the_index(self):
        note = self.create(title="T")
        path = self.file(note["id"])
        stamp = 1_700_000_000
        os.utime(path, (stamp, stamp))
        got = self.get(note["id"])
        self.assertEqual(got["updated_at"], time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stamp)) + got["updated_at"][19:])
        self.assertEqual(got["created_at"], note["created_at"])
        idx = self.index_json()
        del idx["notes"][note["id"]]["created_at"]                                         # index sans date : repli sur la date du fichier
        (self.notes / "index.json").write_text(json.dumps(idx), encoding="utf-8")
        self.assertEqual(self.get(note["id"])["created_at"], got["updated_at"])

    def test_the_revision_is_16_hex_of_the_sha256_of_the_utf8_text(self):
        note = self.create(markdown="Gradient é∑ \U0001f600")
        self.assertRegex(note["revision"], r"^[0-9a-f]{16}$")
        self.assertEqual(note["revision"], hashlib.sha256("Gradient é∑ \U0001f600".encode("utf-8")).hexdigest()[:16])


class TestPatchAndPins(NotesCase):
    def test_patch_title_tags_and_validation_is_all_or_nothing(self):
        note = self.create(title="Old", tags=["keep"], markdown="body")
        out = self.patch(note["id"], {"title": "  New  title ", "tags": ["#A b", "A-B", "c"]})
        self.assertEqual((out["title"], out["tags"]), ("New title", ["a-b", "c"]))
        self.assertEqual((out["markdown"], out["revision"]), ("body", note["revision"]))      # métadonnées seulement : texte et révision intacts
        self.assertEqual(self.get(note["id"])["title"], "New title")
        for body in ({"title": "ok", "tags": "bad"}, {"title": "ok", "pinned": "yes"}, {"title": ""}, {"title": "x" * 121},
                     {"tags": ["a"] * 3 + [f"t{i}" for i in range(12)]}, {"pinned": 1}, {"title": None}, {}, {"unknown": 1}):
            self.assertEqual(self.req("PATCH", f"{BASE}/{note['id']}", body)[0], 400, body)
        after = self.get(note["id"])
        self.assertEqual((after["title"], after["tags"], after["pinned"]), ("New title", ["a-b", "c"], False))      # rien n'a changé
        self.assertEqual(self.req("PATCH", f"{BASE}/abcdefghij", {"title": "x"})[0], 404)

    def test_pin_order_is_most_recent_pin_first_then_by_update_time(self):
        a, b, c, d = (self.create(title=t) for t in "ABCD")
        base = 1_700_000_000_000_000_000
        for i, n in enumerate((a, b, c, d)):                                               # même seconde, nanosecondes différentes
            os.utime(self.file(n["id"]), ns=(base + i, base + i))
        self.assertEqual(self.ids(), ["cheat", d["id"], c["id"], b["id"], a["id"]])        # les plus récemment modifiées d'abord
        pa = self.patch(a["id"], {"pinned": True})
        self.assertEqual((pa["pinned"], pa["pin_at"]), (True, 1))
        pb = self.patch(b["id"], {"pinned": True})
        self.assertEqual(pb["pin_at"], 2)
        self.assertEqual(self.ids(), ["cheat", b["id"], a["id"], d["id"], c["id"]])         # épinglées par pin_at décroissant, puis le reste
        pa = self.patch(a["id"], {"pinned": True})                                         # ré-épingler remonte en tête
        self.assertEqual(pa["pin_at"], 3)
        self.assertEqual(self.ids()[:3], ["cheat", a["id"], b["id"]])
        un = self.patch(a["id"], {"pinned": False})
        self.assertEqual((un["pinned"], un["pin_at"]), (False, None))
        self.assertEqual(self.ids(), ["cheat", b["id"], d["id"], c["id"], a["id"]])
        self.assertEqual(self.index_json()["pin_seq"], 3)                                  # le compteur ne redescend jamais
        e = self.create(title="E")
        self.assertEqual(self.patch(e["id"], {"pinned": True})["pin_at"], 4)

    def test_editing_a_note_moves_it_to_the_top_of_the_unpinned(self):
        a, b = self.create(title="A"), self.create(title="B")
        for i, n in enumerate((a, b)):
            os.utime(self.file(n["id"]), ns=(1_700_000_000_000_000_000 + i * 10**9,) * 2)
        self.assertEqual(self.ids()[1], b["id"])
        self.put(a, "touched")
        self.assertEqual(self.ids()[1], a["id"])

    def test_cheat_sheet_patch_only_tags(self):
        for body in ({"title": "Renamed"}, {"pinned": False}, {"title": "Cheat sheet"}, {"title": "x", "tags": ["a"]}):
            st, err, _ = self.req("PATCH", f"{BASE}/cheat", body)
            self.assertEqual((st, err["error"]), (400, "the cheat sheet cannot be renamed or unpinned"), body)
        self.assertEqual(self.get("cheat")["tags"], [])
        out = self.patch("cheat", {"tags": ["#Exam", "Final Review", "exam"]})
        self.assertEqual((out["id"], out["cheat"], out["tags"], out["title"], out["pinned"], out["pin_at"]),
                         ("cheat", True, ["exam", "final-review"], "Cheat sheet", True, 0))
        self.assertEqual(self.index_json()["cheat"]["tags"], ["exam", "final-review"])
        self.assertEqual(self.listing()["notes"][0]["tags"], ["exam", "final-review"])
        self.assertEqual(self.patch("cheat", {"pinned": True})["tags"], ["exam", "final-review"])         # déjà épinglée : rien à faire
        self.assertEqual(self.patch("cheat", {"tags": []})["tags"], [])
        self.assertEqual(self.req("PATCH", f"{BASE}/cheat", {"tags": "bad"})[0], 400)
        self.assertEqual(self.req("PATCH", f"{BASE}/cheat", {})[0], 400)

    def test_cheat_tags_survive_note_writes_and_cheat_sheet_edits(self):
        self.patch("cheat", {"tags": ["keep"]})
        note = self.create(title="N")
        self.patch(note["id"], {"pinned": True})
        self.req("DELETE", f"{BASE}/{note['id']}")
        self.put(self.get("cheat"), "# Sheet\n")
        self.assertEqual(self.get("cheat")["tags"], ["keep"])


class TestDelete(NotesCase):
    def test_delete_moves_the_file_to_the_trash_and_drops_the_entry(self):
        a, b = self.create(title="A", markdown="a text"), self.create(title="B")
        st, out, _ = self.req("DELETE", f"{BASE}/{a['id']}")
        self.assertEqual((st, out), (200, {"deleted": a["id"], "count": 2}))                 # cheat sheet + B
        self.assertFalse(self.file(a["id"]).exists())
        (trashed,) = list((self.notes / ".trash").iterdir())
        self.assertRegex(trashed.name, rf"^{a['id']}-\d{{8}}-\d{{6}}\.md$")
        self.assertEqual(trashed.read_text(encoding="utf-8"), "a text")
        self.assertNotIn(a["id"], self.index_json()["notes"])
        self.assertIn(b["id"], self.index_json()["notes"])
        self.get(a["id"], expect=404)
        self.assertEqual(self.ids(), ["cheat", b["id"]])
        self.assertEqual(self.req("DELETE", f"{BASE}/{a['id']}")[0], 404)                  # deux fois : inconnue
        self.assertEqual(self.req("DELETE", f"{BASE}/abcdefghij")[0], 404)

    def test_the_cheat_sheet_cannot_be_deleted(self):
        st, err, _ = self.req("DELETE", f"{BASE}/cheat")
        self.assertEqual((st, err), (400, {"error": "the cheat sheet cannot be deleted"}))

    def test_the_trash_keeps_the_50_most_recent_ordered_by_the_stamp_in_the_name(self):
        trash = self.notes / ".trash"
        trash.mkdir(parents=True)
        # 55 notes déjà supprimées : l'id DÉCROÎT quand l'horodatage croît (le tri par nom ordonnerait par id) ; la date de modification
        # du fichier est inversée aussi (c'est celle de la dernière édition, pas de la suppression)
        for i in range(55):
            p = trash / f"{54 - i:010d}-20200101-0000{i:02d}.md"
            p.write_text(str(i), encoding="utf-8")
            os.utime(p, (2_000_000_000 - i, 2_000_000_000 - i))
        (trash / "readme.txt").write_text("not a note", encoding="utf-8")                  # hors motif : jamais touché
        note = self.create(title="N")
        self.assertEqual(self.req("DELETE", f"{BASE}/{note['id']}")[0], 200)
        kept = sorted(p.name for p in trash.iterdir() if p.name.endswith(".md"))
        self.assertEqual(len(kept), 50)
        stamps = sorted(re.search(r"-(\d{8}-\d{6})", n).group(1) for n in kept)
        self.assertIn(note["id"], " ".join(kept))                                          # la suppression du jour est gardée
        self.assertEqual(stamps[:5], [f"20200101-0000{i:02d}" for i in range(6, 11)])       # les 6 plus anciennes (0..5) sont parties
        self.assertTrue((trash / "readme.txt").exists())

    def test_a_deleted_note_is_never_restored_by_id_reuse(self):
        a = self.create(title="A")
        self.req("DELETE", f"{BASE}/{a['id']}")
        self.assertEqual(self.req("PUT", f"{BASE}/{a['id']}", {"markdown": "x", "revision": a["revision"]})[0], 404)
        self.assertEqual(self.req("POST", f"{BASE}/{a['id']}/append", {"text": "x"})[0], 404)
        self.assertEqual(self.req("PATCH", f"{BASE}/{a['id']}", {"title": "x"})[0], 404)
        self.assertFalse(self.file(a["id"]).exists())


class TestAppend(NotesCase):
    def check(self, existing, text, expected, label=None):
        note = self.create(title="N", markdown=existing)
        out = self.append(note["id"], text, label)
        self.assertEqual(out["note"]["markdown"], expected)
        self.assertEqual(self.file(note["id"]).read_text(encoding="utf-8"), expected)
        self.assertEqual(out["before"], {"markdown": note["markdown"], "revision": note["revision"]})
        self.assertEqual(out["note"]["revision"], rev(expected))
        return note, out

    def test_bullet_format(self):
        self.check("", "hello", "- hello\n")
        self.check("", "hello", "- hello *(W04 · B2)*\n", label="W04 · B2")
        self.check("", "  padded \n", "- padded\n")
        self.check("", "a\nb\n\nc", "- a\n  b\n\n  c\n")
        self.check("", "a\nb\n\nc", "- a\n  b\n\n  c *(L)*\n", label="L")                   # balise après la DERNIÈRE ligne
        self.check("", "a\r\nb", "- a\n  b\n")
        self.check("", "x", "- x\n", label="   ")                                            # étiquette vide : aucune

    def test_consecutive_bullets_form_one_list_and_other_text_gets_a_blank_line(self):
        self.check("- one\n", "two", "- one\n- two\n")
        self.check("- one", "two", "- one\n- two\n")                                         # sans \n final
        self.check("- one\n\n\n  \n", "two", "- one\n- two\n")                               # lignes vides de fin retirées
        self.check("* star\n", "two", "* star\n- two\n")
        self.check("Intro paragraph\n", "two", "Intro paragraph\n\n- two\n")
        self.check("# Title\n", "two", "# Title\n\n- two\n")
        self.check("- list\n\nParagraph after the list\n", "two", "- list\n\nParagraph after the list\n\n- two\n")
        self.check("   \n\n", "two", "- two\n")                                              # note blanche : la puce seule

    def test_after_a_multiline_bullet_the_next_one_still_follows_directly(self):
        note = self.create(title="N")
        self.append(note["id"], "first\ncontinued", "L")
        self.append(note["id"], "second")
        self.append(note["id"], "third\n\nmore")
        self.assertEqual(self.get(note["id"])["markdown"], "- first\n  continued *(L)*\n- second\n- third\n\n  more\n")

    def test_the_ui_undoes_an_append_with_a_put_of_before(self):
        note = self.create(title="N", markdown="Intro  \n- a\n")                             # espaces de fin : deux espaces = saut de ligne
        out = self.append(note["id"], "b")
        undone = self.put(out["note"], out["before"]["markdown"])
        self.assertEqual((undone["markdown"], undone["revision"]), ("Intro  \n- a\n", out["before"]["revision"]))

    def test_append_bumps_updated_at_but_not_created_at(self):
        note = self.create(title="N")
        os.utime(self.file(note["id"]), (1_600_000_000, 1_600_000_000))
        old = self.get(note["id"])["updated_at"]
        out = self.append(note["id"], "x")["note"]
        self.assertGreater(out["updated_at"][:4], old[:4])
        self.assertEqual(out["created_at"], note["created_at"])

    def test_append_validation(self):
        note = self.create(title="N", markdown="keep")
        url = f"{BASE}/{note['id']}/append"
        for body, needle in (({}, "text"), ({"text": 3}, "text"), ({"text": "  \n "}, "empty"), ({"text": "x" * 8001}, "too long"),
                             ({"text": "x", "label": 3}, "label"), ({"text": "x", "label": "y" * 121}, "label")):
            st, err, _ = self.req("POST", url, body)
            self.assertEqual(st, 400, body)
            self.assertIn(needle, err["error"], body)
        self.assertEqual(self.append(note["id"], "x" * 8000)["note"]["markdown"][:11], "keep\n\n- xxx")   # limites incluses
        self.assertTrue(self.append(note["id"], "y", "z" * 120)["note"]["markdown"].endswith("- y *(" + "z" * 120 + ")*\n"))
        self.assertEqual(self.req("POST", f"{BASE}/abcdefghij/append", {"text": "x"})[0], 404)

    def test_append_to_the_cheat_sheet_is_refused(self):
        st, err, _ = self.req("POST", f"{BASE}/cheat/append", {"text": "x"})
        self.assertEqual((st, err["error"]), (400, "use /cheatsheet/add for the cheat sheet"))
        self.assertFalse((self.quizzes / "cheatsheet.md").exists())

    def test_append_over_the_size_limit_is_413_and_changes_nothing(self):
        big = "a" * 199_990
        note = self.create(title="N", markdown=big)
        st, err, _ = self.req("POST", f"{BASE}/{note['id']}/append", {"text": "b" * 100})
        self.assertEqual(st, 413, err)
        self.assertEqual(self.get(note["id"])["markdown"], big)

    def test_concurrent_appends_are_serialized(self):
        note = self.create(title="N")
        results = []

        def work(i):
            results.append(self.req("POST", f"{BASE}/{note['id']}/append", {"text": f"item {i}"})[0])

        threads = [threading.Thread(target=work, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [200] * 20)
        lines = self.get(note["id"])["markdown"].splitlines()
        self.assertEqual(sorted(lines), sorted(f"- item {i}" for i in range(20)))            # aucune puce perdue, aucune ligne vide


class TestLimitsAndStorage(NotesCase):
    def test_too_many_notes_is_409(self):
        self.seed(500)
        self.assertEqual(self.listing()["count"], 501)
        st, err, _ = self.req("POST", BASE, {"title": "one more"})
        self.assertEqual((st, err["error"]), (409, "too many notes (max 500 per course)"))
        self.assertEqual(len(list(self.notes.glob("*.md"))), 500)
        self.assertEqual(self.req("DELETE", f"{BASE}/n000000000")[0], 200)                  # libérer une place suffit
        self.create(title="fits now")

    def test_orphan_files_and_entries_are_ignored_and_dropped_at_the_next_write(self):
        ids = self.seed(2)
        (self.notes / "zzzzzzzzzz.md").write_text("no index entry", encoding="utf-8")        # fichier sans entrée
        (self.notes / "README.md").write_text("not an id", encoding="utf-8")
        (self.notes / ids[1]).with_suffix(".md").unlink()                                    # entrée sans fichier
        self.assertEqual(self.ids(), ["cheat", ids[0]])
        self.get("zzzzzzzzzz", expect=404)
        self.get(ids[1], expect=404)
        self.assertEqual(self.req("PUT", f"{BASE}/zzzzzzzzzz", {"markdown": "x", "revision": "r"})[0], 404)
        self.assertIn(ids[1], self.index_json()["notes"])                                     # lire n'a rien réécrit
        new = self.create(title="new")
        self.assertEqual(sorted(self.index_json()["notes"]), sorted([ids[0], new["id"]]))    # l'entrée orpheline est tombée
        self.assertTrue((self.notes / "zzzzzzzzzz.md").exists())                             # le fichier orphelin n'est jamais supprimé

    def test_an_invalid_index_is_treated_as_empty_and_rewritten_at_the_next_write(self):
        self.notes.mkdir(parents=True)
        index = self.notes / "index.json"
        (self.notes / "abcdefghij.md").write_text("orphan after corruption", encoding="utf-8")
        for garbage in (b"{not json", b"", b"[1, 2]", b"null", b"\xff\xfe\x00bad utf8", b"[" * 200_000, b"9" * 5000,
                        b'{"notes": [1], "pin_seq": "x", "cheat": 3}', b'{"notes": {"abcdefghij": 5}}',
                        b'{"notes": {"../x": {"title": "t"}, "ABCDEFGHIJ": {"title": "t"}}}'):
            index.write_bytes(garbage)
            data = self.listing()                                                              # jamais un 500
            self.assertEqual([n["id"] for n in data["notes"]], ["cheat"], garbage[:20])
            self.assertEqual(self.req("GET", f"{BASE}/cheat")[0], 200)
            self.assertEqual(self.req("GET", "/api/index")[0], 200)
        index.write_bytes(b"{not json")
        note = self.create(title="fresh")
        self.assertEqual(sorted(self.index_json()["notes"]), [note["id"]])                    # réécrit, valide
        self.assertEqual(self.ids(), ["cheat", note["id"]])

    def test_hostile_values_in_a_valid_index_are_normalised(self):
        (nid,) = self.seed(1)
        (self.notes / "index.json").write_text(json.dumps({"version": 9, "pin_seq": -4, "cheat": {"tags": "x"}, "notes": {nid: {
            "title": "  \u202etitle\x00  with\nnewline ", "tags": ["A b", 3, "A-b", "#"], "pinned": "yes", "pin_at": "x",
            "created_at": ["no"]}}}), encoding="utf-8")
        note = self.get(nid)
        self.assertEqual((note["title"], note["tags"], note["pinned"], note["pin_at"]), ("title with newline", ["a-b"], False, None))
        self.assertRegex(note["created_at"], ISO)                                              # repli sur la date du fichier
        (self.notes / "index.json").write_text(json.dumps({"notes": {nid: {"title": "p", "pinned": True, "pin_at": 7}}, "pin_seq": 2}), encoding="utf-8")
        self.assertEqual(self.get(nid)["pin_at"], 7)
        other = self.create(title="o")
        self.assertEqual(self.patch(other["id"], {"pinned": True})["pin_at"], 8)               # le compteur dépasse les épingles lues

    def test_symlinks_leaving_the_course_are_refused(self):
        outside = self.tmp / "outside"
        outside.mkdir(exist_ok=True)
        secret = outside / "secret.md"
        secret.write_text("secret", encoding="utf-8")
        note = self.create(title="N", markdown="mine")
        path = self.file(note["id"])
        path.unlink()
        try:
            path.symlink_to(secret)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        for method, url, body in (("GET", f"{BASE}/{note['id']}", None), ("GET", BASE, None),
                                  ("PUT", f"{BASE}/{note['id']}", {"markdown": "x", "revision": "r"}),
                                  ("PATCH", f"{BASE}/{note['id']}", {"title": "x"}), ("DELETE", f"{BASE}/{note['id']}", None),
                                  ("POST", f"{BASE}/{note['id']}/append", {"text": "x"})):
            st, err, _ = self.req(method, url, body)
            self.assertEqual(st, 500, (method, url))
            self.assertIn("inside the course", err["error"])
        self.assertEqual(secret.read_text(encoding="utf-8"), "secret")
        self.assertTrue(path.is_symlink())

    def test_a_notes_folder_or_index_symlinked_outside_is_refused(self):
        outside = self.tmp / "outside-notes"
        shutil.rmtree(outside, ignore_errors=True)
        outside.mkdir()
        try:
            self.notes.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("liens symboliques indisponibles")
        for method, body in (("GET", None), ("POST", {"title": "x"})):
            st, err, _ = self.req(method, BASE, body)
            self.assertEqual(st, 500, method)
            self.assertIn("inside the course", err["error"])
        self.assertEqual(list(outside.iterdir()), [])                                          # rien n'a été écrit dehors
        self.assertEqual(self.req("GET", "/api/index")[0], 200)                               # le compte ignore ce dossier : jamais d'erreur
        self.assertEqual(ql.notes_count(self.quizzes), 1)
        self.notes.unlink()
        self.notes.mkdir()
        (outside / "index.json").write_text(json.dumps({"notes": {}}), encoding="utf-8")
        (self.notes / "index.json").symlink_to(outside / "index.json")
        self.assertEqual(self.req("GET", BASE)[0], 500)
        self.assertEqual(self.req("POST", BASE, {"title": "x"})[0], 500)
        self.assertEqual(json.loads((outside / "index.json").read_text(encoding="utf-8")), {"notes": {}})

    def test_writes_are_atomic_no_temp_file_is_left(self):
        note = self.create(title="N", markdown="a")
        self.put(note, "b")
        self.append(note["id"], "c")
        self.patch(note["id"], {"pinned": True})
        self.assertEqual(sorted(p.name for p in self.notes.iterdir()), sorted([f"{note['id']}.md", "index.json"]))

    def test_obsidian_friendly_files(self):
        note = self.create(title="Obsidian", markdown="# Heading\n\ntext $x^2$\n")
        self.assertEqual(self.file(note["id"]).read_text(encoding="utf-8"), "# Heading\n\ntext $x^2$\n")      # pas d'en-tête YAML


class TestCheatSheetInTheNotes(NotesCase):
    def test_put_delegates_to_the_cheat_sheet_commit_snapshots_and_undo_keep_working(self):
        cheat = self.get("cheat")
        out = self.put(cheat, "# Sheet\n- one\n")
        self.assertEqual((out["id"], out["cheat"], out["markdown"], out["revision"]), ("cheat", True, "# Sheet\n- one\n", "1"))
        self.assertRegex(out["updated_at"], ISO)
        self.assertRegex(out["created_at"], ISO)
        self.assertEqual((self.quizzes / "cheatsheet.md").read_text(encoding="utf-8"), "# Sheet\n- one\n")
        st, state, _ = self.req("GET", CHEAT)                                                  # même état que la route de la cheat sheet
        self.assertEqual((state["markdown"], str(state["revision"])), (out["markdown"], out["revision"]))
        out2 = self.put(out, "# Sheet\n- one\n- two\n")
        self.assertEqual(out2["revision"], "2")
        self.assertEqual(len(list((self.quizzes / ".cheatsheet-history").iterdir())), 2)       # un instantané par écriture
        st, undone, _ = self.req("POST", f"{CHEAT}/undo", {})                                    # l'annulation de la cheat sheet marche toujours
        self.assertEqual((st, undone["markdown"]), (200, "# Sheet\n- one\n"))
        self.assertEqual(self.get("cheat")["markdown"], "# Sheet\n- one\n")

    def test_put_stale_revision_is_409_with_the_current_cheat_note(self):
        cheat = self.get("cheat")
        theirs = self.put(cheat, "theirs\n")
        st, err, _ = self.req("PUT", f"{BASE}/cheat", {"markdown": "mine", "revision": "0"})
        self.assertEqual(st, 409)
        self.assertEqual({k: v for k, v in err.items() if k != "error"}, theirs)
        self.assertEqual(self.req("PUT", f"{BASE}/cheat", {"markdown": "x", "revision": 1})[0], 200)       # un entier JSON est accepté aussi

    def test_put_validation_and_cleaning_for_the_cheat_sheet(self):
        for revision in ("abc", "1.5", "-1", None, True, 1.5, "", "9" * 30, ["1"]):
            self.assertEqual(self.req("PUT", f"{BASE}/cheat", {"markdown": "x", "revision": revision})[0], 400, revision)
        self.assertEqual(self.req("PUT", f"{BASE}/cheat", {"markdown": 3, "revision": "0"})[0], 400)
        st, err, _ = self.req("PUT", f"{BASE}/cheat", {"markdown": "x" * 200_001, "revision": "0"})
        self.assertEqual(st, 413, err)
        out = self.put(self.get("cheat"), "a  \r\n\x00b  \n")                                    # clean_sheet : espaces de fin retirés
        self.assertEqual(out["markdown"], "a\nb\n")
        self.assertFalse((self.quizzes / ".cheatsheet-history" / "x").exists())

    def test_a_hand_edit_of_the_cheat_sheet_is_seen_in_the_list_with_a_new_revision(self):
        out = self.put(self.get("cheat"), "v1\n")
        (self.quizzes / "cheatsheet.md").write_text("edited by hand\n", encoding="utf-8")
        now = self.listing()["notes"][0]
        self.assertEqual((now["markdown"], now["revision"]), ("edited by hand\n", "2"))
        self.assertEqual(self.req("PUT", f"{BASE}/cheat", {"markdown": "mine", "revision": out["revision"]})[0], 409)

    def test_the_cheat_sheet_is_always_first_even_when_notes_are_pinned(self):
        a = self.create(title="A")
        self.patch(a["id"], {"pinned": True})
        notes = self.listing()["notes"]
        self.assertEqual([n["id"] for n in notes], ["cheat", a["id"]])
        self.assertEqual(notes[0]["pin_at"], 0)


class TestIsolation(NotesCase):
    def test_strip_unsafe_matches_the_cheat_sheet_one(self):
        rng = random.Random(7)
        pool = ["a", "Z", "é", "\n", "\t", "\r", "\x00", "\x1b", "\x7f", "\u202e", "\u2066", "\u200b", "\u200e", "\ud800", "\U0001f600", " ", "\u00a0"]
        samples = ["", "plain", "a\x00b\u202ec\ud800d"] + ["".join(rng.choice(pool) for _ in range(rng.randint(0, 40))) for _ in range(300)]
        for text in samples:
            self.assertEqual(self.mod.strip_unsafe(text), self.cs.strip_unsafe(text), repr(text))

    def test_no_module_imports_another_api_module_at_the_top_level(self):
        """Isolation : notes.py n'importe ni cheatsheet ni serve (serve tourne en __main__) en tête de fichier ; quizlib et cheatsheet
        n'importent pas notes (ils lisent l'index des notes par quizlib)."""
        def top_level_imports(name):
            tree = ast.parse((SCRIPTS / f"{name}.py").read_text(encoding="utf-8"))
            return {a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names} | \
                   {n.module.split(".")[0] for n in tree.body if isinstance(n, ast.ImportFrom) and n.module}
        self.assertFalse({"cheatsheet", "serve", "slides"} & top_level_imports("notes"), top_level_imports("notes"))
        self.assertFalse({"notes", "serve"} & top_level_imports("cheatsheet"))
        self.assertFalse({"notes", "cheatsheet", "slides", "serve"} & top_level_imports("quizlib"))
        self.assertIn("quizlib", top_level_imports("notes"))

    def test_a_cheat_sheet_that_cannot_be_imported_leaves_the_ordinary_notes_working(self):
        """Import de cheatsheet impossible depuis notes.py (sys.modules[...] = None) : liste, création, lecture, PUT, PATCH,
        ajout et suppression des notes ordinaires répondent comme d'habitude ; seule l'entrée « cheat » est signalée."""
        note = self.create(title="Before", markdown="text")
        with mock.patch.dict(sys.modules, {"cheatsheet": None}):
            self.assertIsNone(self.mod.cheat_module())
            data = self.listing()
            cheat, ordinary = data["notes"][0], data["notes"][1:]
            self.assertEqual((cheat["id"], cheat["markdown"], cheat["revision"], cheat["error"]), ("cheat", "", "0", "the cheat sheet is unavailable"))
            self.assertEqual([n["id"] for n in ordinary], [note["id"]])
            self.assertEqual(data["count"], 2)
            fresh = self.create(title="During", markdown="x", tags=["t"])
            self.assertEqual(self.get(fresh["id"])["tags"], ["t"])
            self.put(fresh, "y")
            self.assertEqual(self.patch(fresh["id"], {"pinned": True})["pin_at"], 1)
            self.assertEqual(self.append(fresh["id"], "z")["note"]["markdown"], "y\n\n- z\n")
            self.assertEqual(self.req("DELETE", f"{BASE}/{fresh['id']}")[0], 200)
            self.assertEqual(self.patch("cheat", {"tags": ["still"]})["tags"], ["still"])          # les tags de la feuille vivent dans l'index
            self.assertEqual(self.req("GET", f"{BASE}/cheat")[0], 500)
            st, err, _ = self.req("PUT", f"{BASE}/cheat", {"markdown": "x", "revision": "0"})
            self.assertEqual((st, err["error"]), (500, "cheat sheet unavailable"))
            self.assertEqual(self.req("GET", "/api/index")[1]["courses"][0]["notes_count"], 2)
        self.assertEqual(self.listing()["notes"][0].get("error"), None)                         # l'import revient dès qu'il redevient possible

    def test_a_cheat_sheet_that_fails_to_load_degrades_only_its_entry(self):
        (self.quizzes / "cheatsheet.md").mkdir()                                               # un dossier à la place de la feuille : OSError
        self.addCleanup((self.quizzes / "cheatsheet.md").rmdir)
        note = self.create(title="N")
        data = self.listing()
        self.assertEqual(data["notes"][0]["error"], "the cheat sheet can't be read")
        self.assertEqual(self.ids()[1:], [note["id"]])

    def test_a_broken_cheatsheet_module_file_does_not_take_the_notes_routes_down(self):
        """Vrai fichier cassé : scripts/cheatsheet.py absent du chemin d'import, remplacé par un module qui ne s'importe pas. Le
        répartiteur de serve.py met la cheat sheet de côté (500 sur SES routes), `notes` répond (copie de notes.py à côté de lui)."""
        mods = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, mods, True)
        shutil.copy(SCRIPTS / "notes.py", mods / "notes.py")
        (mods / "cheatsheet.py").write_text("import dependance_inexistante_xyz\n", encoding="utf-8")
        saved = {name: sys.modules.pop(name, None) for name in ("cheatsheet", "notes")}
        path_before = list(sys.path)

        def restore():
            for name, mod in saved.items():
                sys.modules.pop(name, None)
                if mod is not None:
                    sys.modules[name] = mod
            sys.path[:] = path_before
            serve.reset_api_modules()

        self.addCleanup(restore)
        with mock.patch.object(serve, "API_MODULE_DIR", mods), mock.patch.object(serve, "API_MODULES", ("cheatsheet", "notes")):
            serve.reset_api_modules()
            note = self.create(title="Survivor", markdown="alive")
            data = self.listing()
            self.assertEqual([n["id"] for n in data["notes"]][1:], [note["id"]])
            self.assertIn("error", data["notes"][0])
            self.assertEqual(self.append(note["id"], "more")["note"]["markdown"], "alive\n\n- more\n")
            st, err, _ = self.req("GET", CHEAT)
            self.assertEqual(st, 500)
            self.assertIn("dependance_inexistante_xyz", err["error"])
            st, ping, _ = self.req("GET", "/api/ping")
            self.assertEqual(list(ping["broken_modules"]), ["cheatsheet"])


class TestStatsCount(NotesCase):
    """La page du cours et le menu de gauche lisent /api/stats (pas /api/index) : `notes_count` y est aussi, avec la même définition."""

    def stats_count(self):
        st, stats, _ = self.req("GET", "/api/stats")
        self.assertEqual(st, 200)
        courses = [c for s in stats["semesters"] for c in s["courses"]]
        (course,) = [c for c in courses if c["key"] == "Ma1/Test"]
        return course["notes_count"]

    def index_count(self):
        (course,) = [c for c in self.req("GET", "/api/index")[1]["courses"] if c["key"] == "Ma1/Test"]
        return course["notes_count"]

    def test_stats_carry_the_same_count_as_the_index(self):
        self.assertEqual(self.stats_count(), 1)
        a = self.create(title="A")
        self.create(title="B")
        self.assertEqual(self.stats_count(), 3)
        self.assertEqual(self.stats_count(), self.index_count())
        (self.notes / "zzzzzzzzzz.md").write_text("orphan", encoding="utf-8")                  # sans entrée : ignoré
        self.assertEqual(self.stats_count(), 3)
        self.req("DELETE", f"{BASE}/{a['id']}")
        self.assertEqual(self.stats_count(), 2)

    def test_an_unreadable_notes_index_counts_only_the_cheat_sheet(self):
        self.create(title="A")
        (self.notes / "index.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.stats_count(), 1)


class TestIndexCount(NotesCase):
    def count(self):
        st, index, _ = self.req("GET", "/api/index")
        self.assertEqual(st, 200)
        (course,) = [c for c in index["courses"] if c["key"] == "Ma1/Test"]
        return course["notes_count"]

    def test_notes_count_is_the_cheat_sheet_plus_the_notes_that_have_an_entry_and_a_file(self):
        self.assertEqual(self.count(), 1)
        a, b = self.create(title="A"), self.create(title="B")
        self.assertEqual(self.count(), 3)
        (self.notes / "zzzzzzzzzz.md").write_text("orphan", encoding="utf-8")                  # sans entrée : ignoré
        self.assertEqual(self.count(), 3)
        self.file(b["id"]).unlink()                                                             # entrée sans fichier : ignorée
        self.assertEqual(self.count(), 2)
        self.req("DELETE", f"{BASE}/{a['id']}")
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.listing()["count"], self.count())                                 # même définition que `count` des listes

    def test_count_matches_the_list_and_keeps_the_existing_keys(self):
        self.create(title="A")
        st, index, _ = self.req("GET", "/api/index")
        course = index["courses"][0]
        for key in ("key", "id", "name", "semester", "quizzes"):
            self.assertIn(key, course)
        self.assertEqual(course["notes_count"], 2)
        json.dumps(index)                                                                       # sérialisable (aucun Path dans la sortie)

    def test_an_unreadable_index_counts_only_the_cheat_sheet(self):
        self.create(title="A")
        (self.notes / "index.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(self.count(), 1)

    def test_the_notes_folder_is_not_a_quiz_and_its_name_is_reserved(self):
        for label in ("notes", "Notes", "NOTES"):
            self.assertTrue(ql.is_reserved_label(label), label)
            with self.assertRaises(ValueError):
                ql.check_label(label)
        self.assertFalse(ql.is_reserved_label("notes2"))
        self.assertFalse(ql.is_reserved_label("my-notes"))
        self.assertIn("notes", ql.RESERVED_LABELS)
        self.create(title="A")
        shutil.copy(HERE / "fixture-quiz.json", self.notes / "quiz.json")                       # un quiz.json planté dans notes/ : jamais un quiz
        self.assertEqual([e["dir"].name for e in ql.scan(self.root)], ["W01"])
        self.assertEqual([p.parent.name for p in ql.quiz_json_paths(self.root / "Ma1" / "Test")], ["W01"])
        index = ql.index(self.root)
        self.assertEqual([q["dir"] for c in index["courses"] for q in c["quizzes"]], ["Ma1/Test/quizzes/W01"])

    def test_a_course_with_only_a_broken_quiz_still_gets_a_count(self):
        broken = self.tmp / "root2"
        quizzes = broken / "Ma1" / "Broken" / "quizzes"
        (quizzes / "W01").mkdir(parents=True)
        (quizzes / "W01" / "quiz.json").write_text("{broken", encoding="utf-8")
        (quizzes / "notes").mkdir()
        (quizzes / "notes" / "abcdefghij.md").write_text("x", encoding="utf-8")
        (quizzes / "notes" / "index.json").write_text(json.dumps({"notes": {"abcdefghij": {"title": "t"}}}), encoding="utf-8")
        (course,) = ql.index(broken)["courses"]
        self.assertEqual((course["key"], course["notes_count"]), ("Ma1/Broken", 2))

    def test_the_count_ignores_a_notes_folder_outside_the_root(self):
        elsewhere = self.tmp / "elsewhere"
        shutil.rmtree(elsewhere, ignore_errors=True)
        (elsewhere / "Ma1" / "Test" / "quizzes").mkdir(parents=True)
        root = self.tmp / "root3"
        root.mkdir(exist_ok=True)
        link = root / "Ma1"
        if not link.exists():
            try:
                link.symlink_to(elsewhere / "Ma1", target_is_directory=True)
            except OSError:
                self.skipTest("liens symboliques indisponibles")
        (elsewhere / "Ma1" / "Test" / "quizzes" / "W01").mkdir(exist_ok=True)
        shutil.copy(HERE / "fixture-quiz.json", elsewhere / "Ma1" / "Test" / "quizzes" / "W01" / "quiz.json")
        notes = elsewhere / "Ma1" / "Test" / "quizzes" / "notes"
        notes.mkdir(exist_ok=True)
        (notes / "abcdefghij.md").write_text("x", encoding="utf-8")
        (notes / "index.json").write_text(json.dumps({"notes": {"abcdefghij": {"title": "t"}}}), encoding="utf-8")
        for course in ql.index(root)["courses"]:
            self.assertEqual(course["notes_count"], 1)                                          # le dossier sort de la racine : seule la cheat sheet


class TestProvenance(NotesCase):
    """Cheat sheet : `source.where == "note"`, la balise de provenance est le titre de la note, lu sur le serveur."""

    def add(self, text, source, expect=202, **env):
        with mock.patch.dict(os.environ, {k: str(v) for k, v in env.items()}):
            st, data, _ = self.req("POST", f"{CHEAT}/add", {"text": text, "source": source})
            self.assertEqual(st, expect, data)
            if st != 202:
                return data
            job = self.cs.JOBS.wait(data["job"]["id"], 20)
            self.assertEqual(job["state"], "done", job)
            return job

    def prompt(self):
        calls = [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]
        return calls[-1]["stdin"]

    def sheet(self):
        return (self.quizzes / "cheatsheet.md").read_text(encoding="utf-8")

    def test_the_tag_is_the_title_of_the_note_read_on_the_server(self):
        note = self.create(title="Exam traps", markdown="secret body")
        self.add("Beware of sign errors", {"where": "note", "note_id": note["id"]})
        prompt = self.prompt()
        self.assertIn("- Balise de provenance à utiliser : *(Exam traps)*", prompt)
        self.assertIn("Origine de l'extrait : une des notes de l'étudiant.", prompt)
        self.assertNotIn("secret body", prompt)                                                  # le texte de la note n'est pas envoyé
        self.assertIn("- Beware of sign errors *(Exam traps)*", self.sheet())

    def test_a_label_or_quiz_sent_by_the_client_is_never_trusted(self):
        note = self.create(title="Real title")
        self.add("idea", {"where": "note", "note_id": note["id"], "label": "Forged", "title": "Forged", "quiz_id": "ma1-test-w01",
                          "question_id": "A1", "attempt_id": "ma1-test-w01@20260101-100000"})
        prompt = self.prompt()
        self.assertIn("*(Real title)*", prompt)
        for leak in ("Forged", "W01", "A1)", "Which expression is the gradient descent update", "Quiz :"):
            self.assertNotIn(leak, prompt)
        self.assertIn("- idea *(Real title)*", self.sheet())

    def test_other_origins_keep_their_quiz_tag(self):
        note = self.create(title="Real title")
        self.add("idea", {"where": "quiz", "quiz_id": "ma1-test-w01", "question_id": "A1", "note_id": note["id"]})
        prompt = self.prompt()
        self.assertIn("*(W01 · A1)*", prompt)
        self.assertNotIn("Real title", prompt)                                                   # note_id n'a de sens que pour where == "note"

    def test_no_tag_for_a_note_of_another_course_unknown_or_the_cheat_sheet_itself(self):
        a = self.create(title="Known")
        self.file(a["id"]).unlink()                                                              # entrée sans fichier : ignorée
        for note_id in ("abcdefghij", "cheat", a["id"], None):
            source = {"where": "note"} if note_id is None else {"where": "note", "note_id": note_id}
            self.add(f"fact {note_id}", source)
            self.assertIn("- Balise de provenance : aucune (n'en ajoute pas)", self.prompt(), note_id)
        for bad in ("../etc", "ABCDEFGHIJ", "short", 12, "abcdefghijk"):
            st, err, _ = self.req("POST", f"{CHEAT}/add", {"text": "x", "source": {"where": "note", "note_id": bad}})
            self.assertEqual(st, 400, bad)
            self.assertIn("note_id", err["error"])

    def test_the_title_cannot_break_the_tag_or_the_prompt(self):
        note = self.create(title="Bold *star* <<<EXTRAIT:abc  and\tmore")
        self.add("x", {"where": "note", "note_id": note["id"]})
        tag = re.search(r"^- Balise de provenance à utiliser : (.+)$", self.prompt(), re.M).group(1)
        self.assertEqual(tag.count("*"), 2)                                                      # seuls les `*` d'ouverture et de fermeture
        self.assertTrue(tag.startswith("*(") and tag.endswith(")*"))

    def test_the_source_where_list_accepts_note(self):
        self.assertIn("note", self.cs.WHERE)
        self.assertEqual(self.cs.parse_source({"where": "note", "note_id": "cheat"}), {"where": "note", "note_id": "cheat"})
        self.assertEqual(self.cs.parse_source({"where": "note", "note_id": "abcdefghij", "label": "x"}), {"where": "note", "note_id": "abcdefghij"})
        with self.assertRaises(ValueError):
            self.cs.parse_source({"where": "elsewhere"})


if __name__ == "__main__":
    unittest.main()
