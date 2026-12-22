"""Slides cliquables depuis la correction (scripts/slides.py, quiz.py slides, assets/slides.js).

    python3 -m unittest discover -s tests -p 'test_slides.py'

Fixtures seulement (jamais ~/Documents/EPFL) : racine temporaire, note et PDF minimaux écrits à la main.
Les tests de rendu sautent (skip explicite) si pdftoppm / pdfinfo sont absents.
"""
import copy
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))
os.environ.setdefault("QUIZ_AUTOGRADE", "0")
import quizlib as ql  # noqa: E402
import serve  # noqa: E402
import slides as sl  # noqa: E402

NODE = shutil.which("node")
HAVE_PDFTOPPM = shutil.which("pdftoppm") is not None
HAVE_PDFINFO = shutil.which("pdfinfo") is not None
PNG = b"\x89PNG\r\n\x1a\n"

# --------------------------------------------------------------------------- fixtures

NOTE = """tags: x
---
# Week 1 — Introduction
## Alpha topic <sub>p3–5</sub>
### Alpha detail <sub>p4</sub>
## Beta topic <sub>p6–9</sub>
## Shared title <sub>p2</sub>

# Week 2 — Industry
## The Five Forces of Competition <sub>p8–20</sub>
### (1/5) Bargaining power of buyers <sub>p10–11</sub>
### (3/5) Threat of substitutes <sub>p14–15</sub>
## Shared title <sub>p20</sub>
## Learning / estimation / fitting <sub>p3</sub>
## Overparameterization — the $D > N$ issue <sub>p4</sub>

# Week 3 — Producers
## Short-run production <sub>p2–5</sub>
### Profit maximization <sub>p3</sub>
### Marginal cost <sub>p4</sub>
## Long-run production <sub>p2–5</sub>
### Profit maximization <sub>p3</sub>
### Isoquants <sub>p4</sub>

# Week 4 — Regularization
## Ridge <sub>reg p2–5</sub>
## Least squares <sub>ls p2–5</sub>
## Gradient descent <sub>p31–35</sub>

# Week 5 — Nothing here
## Orphan topic <sub>p2</sub>
"""
LINES = NOTE.splitlines()

DECKS_RAW = [
    {"id": "w01-intro", "file": "W01-intro.pdf", "title": "Lecture 1", "kind": "reader", "weeks": [1], "pages": 12},
    {"id": "w02-industry", "file": "W02-industry.pdf", "title": "Lecture 2", "weeks": [2], "pages": 24, "page_offset": 1},
    {"id": "w03a-short", "file": "W03a-short.pdf", "title": "Lecture 3a", "weeks": [3], "pages": 10,
     "headings": ["Short-run production", "Marginal cost"]},
    {"id": "w03b-long", "file": "W03b-long.pdf", "title": "Lecture 3b", "weeks": [3], "pages": 10,
     "headings": ["Long-run production", "Isoquants"]},
    {"id": "w04a-ls", "file": "W04a-ls.pdf", "title": "Lecture 4a", "weeks": [4], "pages": 10, "page_prefix": "ls"},
    {"id": "w04b-reg", "file": "W04b-reg.pdf", "title": "Lecture 4b", "weeks": [4], "pages": 10, "page_prefix": "reg"},
    {"id": "w04-opt", "file": "W04-opt.pdf", "title": "Lecture 4c", "weeks": [4], "pages": 56},
]


def decks_fixture(raw=None):
    manifest, problems = sl.validate_manifest({"version": 1, "decks": copy.deepcopy(raw or DECKS_RAW)})
    assert not problems, problems
    return manifest["decks"]


DECKS = decks_fixture()
HEADINGS = sl.parse_note(LINES)


def resolve(heading=None, pages=None, weeks=(), decks=None):
    ref = {}
    if heading is not None:
        ref["heading"] = heading
    if pages is not None:
        ref["pages"] = pages
    return sl.resolve_question(ref, decks or DECKS, HEADINGS, set(weeks))


def make_pdf(n_pages):
    """PDF minimal valide de `n_pages` pages (texte Helvetica), table xref exacte : lisible par pdfinfo / pdftoppm."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    kids = []
    for i in range(n_pages):
        page, content = 4 + 2 * i, 5 + 2 * i
        kids.append(f"{page} 0 R")
        stream = f"BT /F1 48 Tf 40 120 Td (Slide {i + 1}) Tj ET".encode()
        objs[page] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 240] /Contents {content} 0 R "
                      f"/Resources << /Font << /F1 3 0 R >> >> >>").encode()
        objs[content] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {n_pages} >>".encode()
    out, offsets = bytearray(b"%PDF-1.4\n"), {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for num in sorted(objs):
        out += b"%010d 00000 n \n" % offsets[num]
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def sha(data):
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- pages citées

PARSE_CASES = [
    ("p10–13, p20", [(None, 10, 13), (None, 20, 20)]),
    ("p. 26–32", [(None, 26, 32)]),
    ("pp. 3-4", [(None, 3, 4)]),
    ("p10-13", [(None, 10, 13)]),
    ("p10—13", [(None, 10, 13)]),
    ("p10−13", [(None, 10, 13)]),
    ("p10 – 13", [(None, 10, 13)]),
    ("p5", [(None, 5, 5)]),
    ("p5;p7", [(None, 5, 5), (None, 7, 7)]),
    ("p5, 7–9", [(None, 5, 5), (None, 7, 9)]),
    ("pages 4–6", [(None, 4, 6)]),
    ("slide 12", [(None, 12, 12)]),
    ("p13–10", [(None, 10, 13)]),
    ("p0, p3", [(None, 3, 3)]),
    ("p4 (see fig.), p9", [(None, 4, 4), (None, 9, 9)]),
    ("intro p12–16", [("intro", 12, 16)]),
    ("reg p16–20, loss p15", [("reg", 16, 20), ("loss", 15, 15)]),
    ("loss p5, p11–14", [("loss", 5, 5), ("loss", 11, 14)]),
    ("p6–8, p38–39; loss p11–13", [(None, 6, 8), (None, 38, 39), ("loss", 11, 13)]),
    ("loss p5, p11–14; p31–35", [("loss", 5, 5), ("loss", 11, 14), (None, 31, 35)]),
    ("", []), ("sans pages", []), ("p", []), ("—", []),
]


class TestParsePages(unittest.TestCase):
    def test_cases(self):
        for text, expected in PARSE_CASES:
            got = [(e["prefix"], e["a"], e["b"]) for e in sl.parse_pages(text)]
            self.assertEqual(got, expected, text)

    def test_non_string_never_raises(self):
        for value in (None, 12, ["p1"], {"a": 1}, True):
            self.assertEqual(sl.parse_pages(value), [])

    def test_only_ascii_digits_make_a_page_number(self):
        """`\\d` de Python accepte « ３ » (et int() le convertit), pas celui de JS : slides.js lisait [] là où le serveur lisait p3."""
        for text in ("p３", "p٣", "p３–５", "p1–５", "p9999９"):
            self.assertEqual(sl.parse_pages(text), [], text)
        self.assertEqual([(e["a"], e["b"]) for e in sl.parse_pages("p.\u00a026–32, p10\u2009–\u200913")], [(26, 32), (10, 13)])

    def test_carry_only_when_no_prefix(self):
        els = sl.parse_pages("loss p5, p11–14; p31–35; p40")
        self.assertEqual([e["carry"] for e in els], [None, None, "loss", "loss"])
        self.assertEqual([e["prefix"] for e in els], ["loss", "loss", None, None])

    def test_format_and_merge(self):
        self.assertEqual(sl.fmt_pages([(10, 13), (20, 20)]), "p10–13, p20")
        self.assertEqual(sl.fmt_pages([(5, 5)], "loss"), "loss p5")
        self.assertEqual(sl.fmt_pages([]), "")
        self.assertEqual(sl.merge_ranges([(6, 6), (4, 8), (9, 9), (20, 22), (1, 2)]), [[1, 2], [4, 9], [20, 22]])

    def test_pdf_page_is_clamped(self):
        self.assertEqual(sl.pdf_page(10, 1, 24), 11)
        self.assertEqual(sl.pdf_page(24, 1, 24), 24)
        self.assertEqual(sl.pdf_page(1, -3, 24), 1)
        self.assertEqual(sl.pdf_page(99, 0, 24), 24)


# --------------------------------------------------------------------------- manifest

class TestManifest(unittest.TestCase):
    def test_valid_manifest_is_normalized(self):
        manifest, problems = sl.validate_manifest({"version": 1, "course": {"id": "x"}, "decks": DECKS_RAW})
        self.assertEqual(problems, [])
        d = {x["id"]: x for x in manifest["decks"]}
        self.assertEqual(d["w02-industry"]["page_offset"], 1)
        self.assertEqual(d["w01-intro"]["page_offset"], 0)
        self.assertEqual(d["w01-intro"]["kind"], "reader")
        self.assertEqual(d["w02-industry"]["kind"], "slides")
        self.assertEqual(d["w04a-ls"]["page_prefix"], "ls")
        self.assertEqual(d["w03a-short"]["headings"], ["Short-run production", "Marginal cost"])

    def test_unusable_manifests(self):
        for data in (None, [], "x", {"decks": []}, {"version": 2, "decks": []}, {"version": True, "decks": []},
                     {"version": "1", "decks": []}, {"version": 1}, {"version": 1, "decks": {}}):
            manifest, problems = sl.validate_manifest(data)
            self.assertIsNone(manifest, data)
            self.assertTrue(problems)

    def test_invalid_decks_are_dropped_one_by_one(self):
        good = DECKS_RAW[0]
        bad = [
            {**good, "id": "../x"}, {**good, "id": "Upper"}, {**good, "id": ""}, {**good, "id": "-x"}, {**good, "id": "a" * 70},
            {**good, "id": "ok1", "file": "../x.pdf"}, {**good, "id": "ok2", "file": "sub/x.pdf"},
            {**good, "id": "ok3", "file": "x.txt"}, {**good, "id": "ok4", "file": ".hidden.pdf"}, {**good, "id": "ok5", "file": "a b.pdf"},
            {**good, "id": "ok6", "weeks": []}, {**good, "id": "ok7", "weeks": ["2"]}, {**good, "id": "ok8", "weeks": [True]},
            {**good, "id": "ok9", "weeks": [0]}, {**good, "id": "ok10", "pages": 0}, {**good, "id": "ok11", "pages": "37"},
            {**good, "id": "ok12", "pages": True}, {**good, "id": "ok13", "kind": "video"}, "string", None, 3,
        ]
        manifest, problems = sl.validate_manifest({"version": 1, "decks": bad + [good]})
        self.assertEqual([d["id"] for d in manifest["decks"]], ["w01-intro"])
        self.assertEqual(len(problems), len(bad))

    def test_invalid_optional_fields_are_ignored_with_a_problem(self):
        raw = {**DECKS_RAW[0], "page_offset": "1", "headings": "x", "page_prefix": "bad prefix!", "sha256": "zz"}
        manifest, problems = sl.validate_manifest({"version": 1, "decks": [raw]})
        deck = manifest["decks"][0]
        self.assertEqual((deck["page_offset"], deck["headings"], deck["page_prefix"], deck["sha256"]), (0, [], None, None))
        self.assertEqual(len(problems), 4)
        manifest, problems = sl.validate_manifest({"version": 1, "decks": [{**DECKS_RAW[0], "page_offset": True}]})
        self.assertEqual(manifest["decks"][0]["page_offset"], 0)

    def test_a_trailing_newline_never_passes_validation(self):
        """`$` accepte « \\n » final : un id « x\\n » finirait dans les URL et Content-Disposition (fullmatch partout)."""
        good = DECKS_RAW[0]
        for bad in ({**good, "id": "newline\n"}, {**good, "id": "ok1", "file": "x.pdf\n"}):
            manifest, problems = sl.validate_manifest({"version": 1, "decks": [bad, good]})
            self.assertEqual([d["id"] for d in manifest["decks"]], ["w01-intro"], bad)
            self.assertTrue(problems)
        raw = {**good, "page_prefix": "loss\n", "sha256": "a" * 64 + "\n"}
        manifest, problems = sl.validate_manifest({"version": 1, "decks": [raw]})
        self.assertEqual((manifest["decks"][0]["page_prefix"], manifest["decks"][0]["sha256"]), (None, None))
        self.assertEqual(len(problems), 2)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                sl.add_deck(tmp, Path(tmp) / "none.pdf", [1], prefix="loss\n")

    def test_manifest_symlinked_outside_the_slides_folder_is_not_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            d = tmp / "slides"
            d.mkdir()
            (tmp / "outside.json").write_text(json.dumps({"version": 1, "decks": DECKS_RAW}), encoding="utf-8")
            (d / "manifest.json").symlink_to(tmp / "outside.json")
            r = sl.load_manifest(d)
            self.assertEqual((r["ok"], r["code"], r["manifest"]), (False, "invalid_manifest", None))
            self.assertTrue(r["problems"])
            self.assertNotIn(str(tmp), json.dumps(r))
            # un lien vers un autre fichier du MÊME dossier reste permis (comme pour les PDF)
            (d / "manifest.json").unlink()
            (d / "real.json").write_text(json.dumps({"version": 1, "decks": DECKS_RAW[:1]}), encoding="utf-8")
            (d / "manifest.json").symlink_to(d / "real.json")
            self.assertTrue(sl.load_manifest(d)["ok"])
            # le résultat gardé en cache ne survit pas à un lien redirigé vers l'extérieur (même mtime et taille impossibles ici)
            (d / "manifest.json").unlink()
            (d / "manifest.json").symlink_to(tmp / "outside.json")
            self.assertFalse(sl.load_manifest(d)["ok"])

    def test_too_deeply_nested_manifest_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "slides"
            d.mkdir()
            (d / "manifest.json").write_text("[" * 200_000, encoding="utf-8")
            r = sl.load_manifest(d)                                                  # ne lève jamais (docstring)
            self.assertEqual((r["ok"], r["code"], r["manifest"]), (False, "invalid_manifest", None))
            self.assertTrue(r["problems"])
            self.assertNotIn(tmp, json.dumps(r))

    def test_unreadable_manifest_message_has_no_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "slides"
            d.mkdir()
            (d / "manifest.json").write_text(json.dumps({"version": 1, "decks": DECKS_RAW}), encoding="utf-8")
            with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied", str(d / "manifest.json"))):
                r = sl.load_manifest(d)
            self.assertEqual((r["ok"], r["code"]), (False, "invalid_manifest"))
            self.assertNotIn(tmp, json.dumps(r))

    def test_duplicate_ids_keep_the_first(self):
        manifest, problems = sl.validate_manifest({"version": 1, "decks": [DECKS_RAW[0], {**DECKS_RAW[1], "id": "w01-intro"}]})
        self.assertEqual([d["file"] for d in manifest["decks"]], ["W01-intro.pdf"])
        self.assertTrue(any("double" in p for p in problems))

    def test_load_manifest_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "slides"
            self.assertEqual(sl.load_manifest(d)["code"], "no_manifest")
            d.mkdir()
            self.assertEqual(sl.load_manifest(d)["code"], "no_manifest")
            (d / "manifest.json").write_text("{not json", encoding="utf-8")
            r = sl.load_manifest(d)
            self.assertEqual((r["ok"], r["code"]), (False, "invalid_manifest"))
            (d / "manifest.json").write_bytes(b"\xff\xfe\x00")
            self.assertEqual(sl.load_manifest(d)["code"], "invalid_manifest")
            (d / "manifest.json").write_text(json.dumps({"version": 1, "decks": DECKS_RAW}), encoding="utf-8")
            r = sl.load_manifest(d)
            self.assertTrue(r["ok"])
            self.assertEqual(len(r["manifest"]["decks"]), len(DECKS_RAW))
            time.sleep(0.01)                                       # le cache suit (mtime, taille)
            (d / "manifest.json").write_text(json.dumps({"version": 1, "decks": DECKS_RAW[:2]}), encoding="utf-8")
            self.assertEqual(len(sl.load_manifest(d)["manifest"]["decks"]), 2)

    def test_deck_file_stays_inside_the_slides_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "slides").mkdir()
            (tmp / "slides" / "a.pdf").write_bytes(make_pdf(1))
            (tmp / "secret.pdf").write_bytes(make_pdf(1))
            (tmp / "slides" / "link.pdf").symlink_to(tmp / "secret.pdf")
            (tmp / "slides" / "dir.pdf").mkdir()
            ok = lambda f: sl.deck_file(tmp / "slides", {"file": f})   # noqa: E731
            self.assertEqual(ok("a.pdf"), (tmp / "slides" / "a.pdf").resolve())
            for bad in ("link.pdf", "dir.pdf", "absent.pdf", "../secret.pdf", "sub/../a.pdf"):
                self.assertIsNone(ok(bad), bad)
            self.assertIsNone(sl.deck_file(tmp / "slides", {}))


# --------------------------------------------------------------------------- note et résolution

class TestNote(unittest.TestCase):
    def test_week_comes_from_the_position_of_the_heading(self):
        by_title = {}
        for h in HEADINGS:
            by_title.setdefault(h["title"], []).append(h["week"])
        self.assertEqual(by_title["Alpha detail"], [1])
        self.assertEqual(by_title["Shared title"], [1, 2])
        self.assertEqual(by_title["Profit maximization"], [3, 3])
        self.assertEqual(by_title["Orphan topic"], [5])

    def test_paths_and_keys(self):
        h = next(x for x in HEADINGS if x["title"] == "(1/5) Bargaining power of buyers")
        self.assertEqual(h["path"][1:], ["The Five Forces of Competition", "(1/5) Bargaining power of buyers"])
        self.assertEqual(h["keys"][-1], ql.norm_key("(1/5) Bargaining power of buyers"))

    def test_code_fences_are_ignored(self):
        lines = ["# Week 1", "## A", "```", "# Week 9", "## fake", "```", "## B"]
        self.assertEqual([h["title"] for h in sl.parse_note(lines)], ["Week 1", "A", "B"])

    def test_ref_alternatives(self):
        self.assertEqual(sl.ref_alternatives("A › B"), [["A › B"], ["A", "B"]])
        self.assertEqual(sl.ref_alternatives("A > B"), [["A > B"], ["A", "B"]])
        self.assertEqual(sl.ref_alternatives("Title with $a > b$ math"), [["Title with $a > b$ math"]])
        self.assertEqual(sl.ref_alternatives("   "), [])

    def test_match_ref(self):
        titles = lambda ref: [h["title"] for h in sl.match_ref(HEADINGS, ref)]   # noqa: E731
        self.assertEqual(titles("Alpha detail"), ["Alpha detail"])
        self.assertEqual(titles("Alpha topic › Alpha detail"), ["Alpha detail"])
        self.assertEqual(titles("Beta topic › Alpha detail"), [])
        self.assertEqual(titles("The Five Forces of Competition › (3⁄5) Threat of substitutes"), ["(3/5) Threat of substitutes"])
        self.assertEqual(titles("alpha DETAIL"), ["Alpha detail"])
        self.assertEqual(titles("Learning / estimation / fitting"), ["Learning / estimation / fitting"])
        self.assertEqual(titles("Overparameterization — the $D > N$ issue"), ["Overparameterization — the $D > N$ issue"])
        self.assertEqual(titles("Short-run production › Profit maximization"), ["Profit maximization"])
        self.assertEqual(len(sl.match_ref(HEADINGS, "Profit maximization")), 2)
        self.assertEqual(sl.match_ref(HEADINGS, "Nope"), [])
        self.assertEqual(sl.match_ref(HEADINGS, ""), [])

    def test_quiz_weeks(self):
        self.assertEqual(sl.quiz_weeks({"scope": {"weeks": [2, 3]}}), {2, 3})
        self.assertEqual(sl.quiz_weeks({"source": {"selector": {"weeks": [4]}}}), {4})
        self.assertEqual(sl.quiz_weeks({}), set())
        self.assertEqual(sl.quiz_weeks({"scope": {"weeks": ["x", None, True]}}), set())
        start = next(h["line"] for h in HEADINGS if h["title"].startswith("Week 3"))
        quiz = {"scope": {"weeks": []}, "source": {"selector": {"weeks": [], "lines": [[start, start + 5]]}, "ranges": [[start, start + 5]]}}
        self.assertEqual(sl.quiz_weeks(quiz, LINES), {3})
        self.assertEqual(sl.quiz_weeks(quiz), set())


ML_NOTE = """# Week 1 — Intro, regression and loss
## What ML is <sub>intro p12–19</sub>
## Linear regression <sub>reg p10–14</sub>
## Loss functions <sub>loss p2–4</sub>
### Convexity <sub>loss p11–13</sub>
## Additional notes — Week 1 <sub>reg p16–20, loss p15</sub>

# Week 2 — Optimization
## Learning as an optimization problem <sub>p2–4</sub>
### Optimization landscapes <sub>p6–8</sub>
## Non-smooth optimization <sub>p31–35</sub>
### Optimality conditions <sub>p38–39</sub>

# Week 3 — Least squares
## Least squares <sub>ls p2–13</sub>
## Overfitting <sub>fit p2–10</sub>
## Ridge <sub>reg p3–15</sub>
"""
ML_DECKS = [
    {"id": "w01a-intro", "file": "W01a-intro.pdf", "weeks": [1], "pages": 53, "page_prefix": "intro", "headings": ["What ML is"]},
    {"id": "w01b-regression", "file": "W01b-regression.pdf", "weeks": [1], "pages": 20, "page_prefix": "reg", "headings": ["Linear regression"]},
    {"id": "w01c-loss", "file": "W01c-loss.pdf", "weeks": [1], "pages": 16, "page_prefix": "loss", "headings": ["Loss functions", "Convexity"]},
    {"id": "w02-optimization", "file": "W02-optimization.pdf", "weeks": [2], "pages": 56,
     "headings": ["Learning as an optimization problem", "Optimization landscapes", "Non-smooth optimization",
                                                                      "Optimality conditions"]},
    {"id": "w03a-ls", "file": "W03a-ls.pdf", "weeks": [3], "pages": 15, "page_prefix": "ls", "headings": ["Least squares"]},
    {"id": "w03b-fit", "file": "W03b-fit.pdf", "weeks": [3], "pages": 10, "page_prefix": "fit", "headings": ["Overfitting"]},
    {"id": "w03d-reg", "file": "W03d-reg.pdf", "weeks": [3], "pages": 19, "page_prefix": "reg", "headings": ["Ridge"]},
]


class TestResolveMissingDeck(unittest.TestCase):
    """Un préfixe explicite (`intro p12–16`) désigne un deck précis : s'il n'est pas dans la bibliothèque (PDF absent, retiré du
    manifest, préfixe inconnu), la question n'est PAS résolue vers un autre deck de la semaine (ses pages 12 à 16 seraient
    celles d'un autre cours) : `missing` le dit, `reason` vaut « deck_missing » si rien d'autre n'est cité."""

    HEADINGS = sl.parse_note(ML_NOTE.splitlines())

    def r(self, heading, pages, drop=(), weeks=(1, 2)):
        decks = decks_fixture([d for d in ML_DECKS if d["id"] not in drop])
        return sl.resolve_question({"heading": heading, "pages": pages}, decks, self.HEADINGS, set(weeks))

    def test_the_cited_deck_is_absent(self):
        r = self.r(["Learning as an optimization problem"], "intro p12–16", drop=("w01a-intro",))
        self.assertEqual((r["decks"], r["groups"], r["ranges"], r["reason"]), ([], [], [], "deck_missing"))
        self.assertEqual(r["missing"], [{"prefix": "intro", "label": "intro p12–16"}])

    def test_unknown_prefix(self):
        r = self.r(["Convexity"], "zzz p3")
        self.assertEqual((r["decks"], r["reason"]), ([], "deck_missing"))
        self.assertEqual(r["missing"], [{"prefix": "zzz", "label": "zzz p3"}])

    def test_other_citations_still_resolve(self):
        r = self.r(["Convexity", "Learning as an optimization problem"], "intro p3; loss p5, p11", drop=("w01a-intro",))
        self.assertEqual([g["decks"] for g in r["groups"]], [["w01c-loss"]])
        self.assertEqual(r["groups"][0]["label"], "loss p5, p11")
        self.assertEqual(r["missing"], [{"prefix": "intro", "label": "intro p3"}])
        self.assertIsNone(r["reason"])

    def test_prefix_case_and_grouping(self):
        r = self.r(["Convexity"], "Intro p3, p5; INTRO p9", drop=("w01a-intro",))
        self.assertEqual(len(r["missing"]), 1)                                        # un seul deck cité, deux écritures
        self.assertEqual(r["missing"][0]["label"], "Intro p3, p5, p9")

    def test_present_prefix_and_courses_without_prefixes_are_unchanged(self):
        r = self.r(["Convexity"], "loss p5")
        self.assertNotIn("missing", r)
        self.assertEqual(r["decks"], ["w01c-loss"])
        # aucun deck à préfixe dans la bibliothèque (le cas de CorpStrat) : pas de règle de préfixe, la résolution par titre s'applique
        plain = decks_fixture([d for d in DECKS_RAW if "page_prefix" not in d])
        r = sl.resolve_question({"heading": "Alpha topic", "pages": "ch3 p4"}, plain, HEADINGS, {1})
        self.assertNotIn("missing", r)
        self.assertEqual(r["decks"], ["w01-intro"])

    def test_build_quiz_slides_and_validate_warning(self):
        quiz = {"scope": {"weeks": [1]}, "questions": [{"id": "A1", "source_ref": {"heading": "Convexity", "pages": "intro p12–16"}}]}
        decks = decks_fixture([d for d in ML_DECKS if d["id"] != "w01a-intro"])
        out = sl.build_quiz_slides(quiz, decks, ML_NOTE.splitlines())
        qi = out["questions"]["A1"]
        self.assertEqual((qi["decks"], qi["reason"], qi["missing"]), ([], "deck_missing", [{"prefix": "intro", "label": "intro p12–16"}]))

    def test_real_ml_citations_all_have_their_deck(self):
        """Contrôle de non-régression : aucune des citations préfixées du quiz ML d'exemple ne devient « deck absent »."""
        for heads, pages in ((["Loss functions", "Non-smooth optimization"], "loss p5, p11–14; p31–35"),
                             (["Learning as an optimization problem", "Loss functions"], "reg p16–20, loss p15"),
                             (["Least squares", "Overfitting"], "ls p2–4; p5")):
            r = self.r(heads, pages, weeks=(1, 2, 3))
            self.assertNotIn("missing", r, pages)


class TestBuildQuizSlidesParts(unittest.TestCase):
    """La correction d'une tentative d'une partie ne donne pas le détail (pages) des questions de l'autre, pas encore passées."""

    def quiz(self):
        return {"scope": {"weeks": [1]}, "questions": [
            {"id": "A1", "part": "core", "source_ref": {"heading": "Alpha detail", "pages": "p4"}},
            {"id": "B1", "part": "deep", "source_ref": {"heading": "Alpha topic", "pages": "p3–5"}},
            {"id": "X1", "source_ref": {"heading": "Alpha topic", "pages": "p2"}}]}

    def test_parts_filter(self):
        self.assertEqual(sorted(sl.build_quiz_slides(self.quiz(), DECKS, LINES)["questions"]), ["A1", "B1", "X1"])
        self.assertEqual(sorted(sl.build_quiz_slides(self.quiz(), DECKS, LINES, parts=["core"])["questions"]), ["A1", "X1"])
        self.assertEqual(sorted(sl.build_quiz_slides(self.quiz(), DECKS, LINES, parts=["deep"])["questions"]), ["B1", "X1"])
        self.assertEqual(sorted(sl.build_quiz_slides(self.quiz(), DECKS, LINES, parts=["core", "deep"])["questions"]), ["A1", "B1", "X1"])
        self.assertEqual(sl.build_quiz_slides(self.quiz(), DECKS, LINES, detail=False, parts=["core"])["questions"], {})


class TestNoteReading(unittest.TestCase):
    """read_note_lines part à CHAQUE affichage de résultats : source.note peut désigner n'importe quel chemin absolu."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        sl._NOTES.clear()

    def quiz(self, note, vault=None):
        return {"source": {"note": str(note), "vault": vault}}

    def test_regular_note_is_read_and_cached_by_mtime_and_size(self):
        note = self.tmp / "n.md"
        note.write_text("# Week 1\n## A\n", encoding="utf-8")
        self.assertEqual(sl.read_note_lines(self.quiz(note)), ["# Week 1", "## A"])
        note.write_text("# Week 1\n## A\n## B\n", encoding="utf-8")
        self.assertEqual(sl.read_note_lines(self.quiz(note)), ["# Week 1", "## A", "## B"])
        self.assertEqual(sl.read_note_lines({"source": {"note": "n.md", "vault": str(self.tmp)}}), ["# Week 1", "## A", "## B"])

    def test_what_is_not_a_regular_file_is_never_read(self):
        """Pas de lecture sans fin (/dev/zero : le serveur a grossi jusqu'au OOM), pas de thread bloqué (tube nommé)."""
        fifo = self.tmp / "pipe.md"
        os.mkfifo(fifo)
        box = {}
        t = threading.Thread(target=lambda: box.update(out=sl.read_note_lines(self.quiz(fifo))), daemon=True)
        t.start()
        t.join(3)
        self.assertFalse(t.is_alive(), "lecture d'un tube nommé : le thread est bloqué")
        self.assertIsNone(box.get("out", "pas fini"))
        (self.tmp / "dir.md").mkdir()
        self.assertIsNone(sl.read_note_lines(self.quiz(self.tmp / "dir.md")))
        self.assertIsNone(sl.read_note_lines(self.quiz("/dev/null")))              # périphérique « caractère » inoffensif : [] avant, None maintenant
        link = self.tmp / "link.md"
        link.symlink_to("/dev/null")
        self.assertIsNone(sl.read_note_lines(self.quiz(link)))
        self.assertIsNone(sl.read_note_lines(self.quiz(self.tmp / "absent.md")))

    def test_a_note_beyond_the_size_cap_is_ignored(self):
        big = self.tmp / "big.md"
        with open(big, "wb") as f:
            f.truncate(sl.MAX_NOTE_BYTES + 1)                                     # fichier creux : rien n'est écrit sur le disque
        self.assertIsNone(sl.read_note_lines(self.quiz(big)))
        with open(big, "wb") as f:
            f.truncate(sl.MAX_NOTE_BYTES)
        self.assertIsNotNone(sl.read_note_lines(self.quiz(big)))
        small = self.tmp / "small.md"                                             # la lecture est bornée aussi quand la taille annoncée ment
        small.write_text("a" * 11, encoding="utf-8")
        lying = types.SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=3, st_mtime_ns=1)
        with mock.patch.object(sl, "MAX_NOTE_BYTES", 10):
            self.assertIsNone(sl.read_note_lines(self.quiz(small)))               # 11 octets annoncés
            with mock.patch.object(sl.os, "fstat", return_value=lying):           # 3 octets annoncés, 11 lus
                self.assertIsNone(sl.read_note_lines(self.quiz(small)))

    def test_unreadable_or_undecodable_note_is_none(self):
        bad = self.tmp / "bad.md"
        bad.write_bytes(b"# \xff\xfe\n")
        self.assertIsNone(sl.read_note_lines(self.quiz(bad)))

    def test_malformed_source_shapes_give_none_never_an_exception(self):
        for source in ("x", 5, [1], None, {}, {"note": 5}, {"note": ""}, {"note": "  "}, {"note": None}, {"note": ["a"]},
                       {"note": "a\0b"}, {"note": "rel.md", "vault": 5}, {"note": "rel.md", "vault": ["x"]},
                       {"note": "rel.md", "vault": "a\0b"}, {"note": "x" * 5000}):
            self.assertIsNone(sl.read_note_lines({"source": source}), source)
        self.assertIsNone(sl.read_note_lines({}))
        self.assertIsNone(sl.read_note_lines(None))


class TestMalformedShapes(unittest.TestCase):
    def test_pure_functions_survive_every_shape(self):
        decks, _ = sl.validate_manifest({"version": 1, "decks": DECKS_RAW})
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, change in malformed_quizzes(Path("/nonexistent/note.md")).items():
            quiz = {"id": "x", "questions": [], "scope": {"weeks": [1]}, **change}
            out = sl.build_quiz_slides(quiz, decks["decks"], sl.read_note_lines(quiz))
            self.assertIn("available", out, name)
            sl.quiz_weeks(quiz, LINES)
            self.assertIn("rows", sl.resolve_quiz(quiz, tmp))                       # chemin de quiz.py slides resolve / validate


class TestResolveMixedPrefixes(unittest.TestCase):
    """ML : les semaines 1, 3… préfixent leurs pages (`loss p11–13`), la semaine 2 non. Une page sans préfixe est une page du
    deck sans page_prefix (annexe du plan), quel que soit l'ordre de la citation et le recoupement avec les `headings`."""

    DECKS = decks_fixture(ML_DECKS)
    HEADINGS = sl.parse_note(ML_NOTE.splitlines())

    def r(self, heading, pages, weeks=(1, 2)):
        return sl.resolve_question({"heading": heading, "pages": pages}, self.DECKS, self.HEADINGS, set(weeks))

    def groups(self, r):
        return [(g["decks"], g["label"]) for g in r["groups"]]

    def test_plain_pages_never_go_to_a_prefixed_deck_when_a_deck_without_prefix_is_a_candidate(self):
        # `p2–4` tient dans le deck loss (16 p.) comme dans celui de la semaine 2, et « Loss functions › Convexity » (3 points :
        # titre + parent listés par le deck loss) l'emporte sur « Learning as an optimization problem » (2) au score des titres
        want = [(["w02-optimization"], "p2–4"), (["w01c-loss"], "loss p3–4")]
        for heads in (["Learning as an optimization problem", "Convexity"], ["Convexity", "Learning as an optimization problem"]):
            r = self.r(heads, "p2–4; loss p3–4")
            self.assertEqual(self.groups(r), want, heads)
            self.assertFalse(r["ambiguous"])
            self.assertEqual(r["ranges"], [[2, 4]])

    def test_the_order_of_the_citation_changes_nothing(self):
        heads = ["Learning as an optimization problem", "Convexity"]
        a = self.r(heads, "loss p11–13; p10–14")
        b = self.r(heads, "p10–14; loss p11–13")
        for r in (a, b):
            self.assertFalse(r["ambiguous"])
            self.assertEqual(sorted(g["decks"][0] for g in r["groups"]), ["w01c-loss", "w02-optimization"])
        self.assertEqual(self.groups(a), [(["w01c-loss"], "loss p11–13"), (["w02-optimization"], "p10–14")])
        self.assertEqual(self.groups(b), [(["w02-optimization"], "p10–14"), (["w01c-loss"], "loss p11–13")])

    def test_real_citations_of_the_ml_quiz(self):
        r = self.r(["Loss functions", "Non-smooth optimization", "Optimality conditions"], "p6–8, p38–39; loss p11–13")
        self.assertEqual(self.groups(r), [(["w02-optimization"], "p6–8, p38–39"), (["w01c-loss"], "loss p11–13")])
        r = self.r(["Loss functions", "Non-smooth optimization"], "loss p5, p11–14; p31–35")      # `;` remet le préfixe à zéro
        self.assertEqual(self.groups(r), [(["w01c-loss"], "loss p5, p11–14"), (["w02-optimization"], "p31–35")])
        self.assertFalse(r["ambiguous"])

    def test_prefix_still_selects_its_deck_whatever_the_headings_say(self):
        r = self.r(["Learning as an optimization problem", "Loss functions"], "reg p16–20, loss p15")
        self.assertEqual(self.groups(r), [(["w01b-regression"], "reg p16–20"), (["w01c-loss"], "loss p15")])

    def test_plain_pages_beyond_the_deck_without_prefix_are_dropped_not_given_to_another_deck(self):
        r = self.r(["Convexity", "Learning as an optimization problem"], "loss p5; p70")      # 56 pages : p70 n'existe nulle part
        self.assertEqual(self.groups(r), [(["w01c-loss"], "loss p5"), (["w02-optimization"], "p70")])
        self.assertEqual(r["groups"][1]["ranges"], [])
        self.assertEqual(r["dropped"], ["p70"])

    def test_weeks_with_prefixes_only_keep_the_carried_prefix_as_a_tie_breaker(self):
        # semaine 3 : tous les decks ont un préfixe → pas de règle « sans préfixe » ; `ls p2–4; p5` : le préfixe précédent
        r = self.r(["Least squares", "Overfitting"], "ls p2–4; p5", weeks=[3])
        self.assertEqual([g["decks"][0] for g in r["groups"]], ["w03a-ls"])
        self.assertEqual(r["groups"][0]["cited"], [[2, 5]])
        r = self.r(["Overfitting"], "p5", weeks=[3])                        # aucun préfixe nulle part : le titre décide
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03b-fit"], False))
        r = self.r(["Least squares", "Overfitting"], "p5", weeks=[3])       # titres de deux decks, pas de préfixe : les deux
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-ls", "w03b-fit"], True))

    def test_every_pair_of_headings_of_the_ml_note_keeps_both_decks(self):
        heads = {1: ["What ML is", "Linear regression", "Loss functions"], 2: ["Learning as an optimization problem",
                                                                            "Non-smooth optimization"]}
        want = {"What ML is": ("intro p12–19", "w01a-intro"), "Linear regression": ("reg p10–14", "w01b-regression"),
                "Loss functions": ("loss p2–4", "w01c-loss")}
        for h1 in heads[1]:
            for h2 in heads[2]:
                cite, deck = want[h1]
                for pages in (f"p2–4; {cite}", f"{cite}; p2–4"):
                    r = self.r([h1, h2], pages)
                    self.assertFalse(r["ambiguous"], (h1, h2, pages))
                    self.assertEqual(sorted(g["decks"][0] for g in r["groups"]), sorted([deck, "w02-optimization"]), (h1, h2, pages))


class TestResolve(unittest.TestCase):
    def test_simple_page_range_in_the_week_deck(self):
        r = resolve("Alpha detail", "p4")
        self.assertEqual((r["decks"], r["ranges"], r["label"], r["weeks"], r["reason"]), (["w01-intro"], [[4, 4]], "p4", [1], None))
        self.assertFalse(r["ambiguous"])

    def test_week_deduced_from_heading_not_from_quiz_weeks(self):
        """Quiz econometrics W03 (weeks [3]) qui cite un titre de la semaine 2 : le deck est celui de la semaine 2."""
        r = resolve("The Five Forces of Competition › (1/5) Bargaining power of buyers", "p10–11", weeks=[3])
        self.assertEqual((r["decks"], r["weeks"]), (["w02-industry"], [2]))

    def test_page_offset_is_applied_and_label_keeps_the_cited_numbers(self):
        r = resolve("The Five Forces of Competition", "p8–20")
        self.assertEqual((r["ranges"], r["cited"], r["label"]), ([[9, 21]], [[8, 20]], "p8–20"))

    def test_pages_are_clamped_to_the_deck(self):
        r = resolve("The Five Forces of Competition", "p20–40")           # deck de 24 pages, décalage 1 : 21–24
        self.assertEqual((r["ranges"], r["dropped"], r["reason"]), ([[21, 24]], [], None))
        r = resolve("Alpha topic", "p10–15")                              # deck de 12 pages : tronqué à 10–12
        self.assertEqual((r["ranges"], r["dropped"], r["reason"]), ([[10, 12]], [], None))
        r = resolve("Alpha topic", "p13–15")                              # entièrement hors du deck
        self.assertEqual((r["ranges"], r["dropped"], r["reason"]), ([], ["p13–15"], "out_of_range"))
        r = resolve("Alpha topic", "p4, p30")
        self.assertEqual((r["ranges"], r["dropped"], r["reason"]), ([[4, 4]], ["p30"], None))

    def test_heading_list_and_title_without_parent(self):
        r = resolve(["Alpha detail", "Beta topic"], "p4–9")
        self.assertEqual((r["decks"], r["ranges"]), (["w01-intro"], [[4, 9]]))

    def test_heading_missing_from_the_note_falls_back_to_quiz_weeks(self):
        r = resolve("Inexistant", "p3", weeks=[1])
        self.assertEqual((r["decks"], r["weeks"]), (["w01-intro"], [1]))

    def test_no_weeks_at_all_guesses_from_the_page_ceiling(self):
        r = resolve("Inexistant", "p50", decks=DECKS)
        self.assertEqual((r["decks"], r.get("guess")), (["w04-opt"], True))
        r = resolve("Inexistant", "p500")
        self.assertEqual((r["decks"], r["reason"]), ([], "no_deck"))

    def test_week_without_deck(self):
        r = resolve("Orphan topic", "p2")
        self.assertEqual((r["decks"], r["reason"], r["weeks"]), ([], "no_deck", [5]))

    def test_title_in_two_weeks_prefers_the_quiz_weeks(self):
        self.assertEqual(resolve("Shared title", "p2", weeks=[1])["decks"], ["w01-intro"])
        self.assertEqual(resolve("Shared title", "p20", weeks=[2])["decks"], ["w02-industry"])
        r = resolve("Shared title", "p2")                                  # aucune semaine de quiz : les deux
        self.assertEqual((r["decks"], r["ambiguous"]), (["w01-intro", "w02-industry"], True))

    def test_multi_week_quiz(self):
        r = resolve(["Alpha detail", "Marginal cost"], "p4", weeks=[1, 3])
        self.assertEqual(sorted(r["weeks"]), [1, 3])
        # deux semaines, citation sans préfixe : rien ne dit laquelle des deux porte p4 → les deux decks, jamais un seul en silence
        self.assertEqual((r["decks"], r["ambiguous"]), (["w01-intro", "w03a-short"], True))
        r = resolve("Marginal cost", "p4", weeks=[1, 3])                   # un seul titre : ses `headings` tranchent
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short"], False))
        r = resolve("Orphan-free title", "p4", weeks=[1, 3])               # aucun titre retrouvé : semaines du quiz, sans indice
        self.assertEqual((r["decks"], r["ambiguous"]), (["w01-intro", "w03a-short", "w03b-long"], True))

    def test_two_decks_in_one_week_are_told_apart_by_headings(self):
        r = resolve("Short-run production › Marginal cost", "p4", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short"], False))
        r = resolve("Isoquants", "p4", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03b-long"], False))

    def test_shared_heading_is_told_apart_by_the_parent_path(self):
        r = resolve("Short-run production › Profit maximization", "p3", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short"], False))
        r = resolve("Long-run production › Profit maximization", "p3", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03b-long"], False))

    def test_still_ambiguous_returns_every_candidate(self):
        r = resolve("Profit maximization", "p3", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short", "w03b-long"], True))
        self.assertEqual(r["groups"][0]["decks"], ["w03a-short", "w03b-long"])
        self.assertEqual(r["ranges"], [[3, 3]])

    def test_pages_that_fit_only_one_deck_break_the_tie(self):
        decks = decks_fixture([{**DECKS_RAW[2], "headings": []}, {**DECKS_RAW[3], "headings": [], "pages": 30}])
        r = resolve("Orphan-free", "p25", weeks=[3], decks=decks)
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03b-long"], False))

    def test_headings_of_two_decks_without_prefix_propose_both_decks(self):
        """Micro Ch3a / Ch3b : deux titres de decks différents, des pages sans préfixe → on ne sait pas lesquelles vont
        où : les deux decks (`ambiguous`), pas le seul deck au meilleur score. Dans les deux ordres de citation."""
        for heads in (["Short-run production", "Isoquants"], ["Isoquants", "Short-run production"]):
            for pages in ("p3; p4", "p3–4"):
                r = resolve(heads, pages, weeks=[3])
                self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short", "w03b-long"], True), (heads, pages))
                self.assertEqual(len(r["groups"]), 1)
        # un titre sans indice à côté d'un titre connu : le titre connu seul décide
        r = resolve(["Short-run production", "Not in any deck"], "p3", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short"], False))
        # deux titres du même deck : un seul deck
        r = resolve(["Short-run production", "Marginal cost"], "p3–4", weeks=[3])
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03a-short"], False))
        # pages qui ne tiennent que dans l'un des decks (10 pages chacun, ici l'un en compte 30) : l'autre est écarté
        decks = decks_fixture([DECKS_RAW[2], {**DECKS_RAW[3], "pages": 30}])
        r = resolve(["Short-run production", "Isoquants"], "p25", weeks=[3], decks=decks)
        self.assertEqual((r["decks"], r["ambiguous"]), (["w03b-long"], False))

    def test_prefix_selects_the_deck_within_the_week(self):
        r = resolve("Ridge", "reg p2–5")
        self.assertEqual((r["decks"], r["ranges"], r["label"]), (["w04b-reg"], [[2, 5]], "reg p2–5"))
        r = resolve("Least squares", "ls p2–5")
        self.assertEqual(r["decks"], ["w04a-ls"])

    def test_prefix_is_only_resolved_with_the_week(self):
        decks = decks_fixture(DECKS_RAW + [{"id": "w09-reg", "file": "W09-reg.pdf", "weeks": [9], "pages": 40, "page_prefix": "reg"}])
        self.assertEqual(resolve("Ridge", "reg p2", decks=decks)["decks"], ["w04b-reg"])

    def test_unprefixed_pages_go_to_the_deck_without_prefix(self):
        r = resolve(["Gradient descent", "Ridge"], "p31–35; reg p2–5", weeks=[4])
        self.assertEqual([(g["decks"], g["ranges"], g["label"]) for g in r["groups"]],
                         [(["w04-opt"], [[31, 35]], "p31–35"), (["w04b-reg"], [[2, 5]], "reg p2–5")])
        self.assertEqual((r["decks"], r["ranges"]), (["w04-opt", "w04b-reg"], [[31, 35]]))

    def test_semicolon_resets_the_prefix_but_pages_beyond_the_deck_go_elsewhere(self):
        r = resolve(["Ridge", "Gradient descent"], "reg p2–5, p3; p31–35", weeks=[4])
        self.assertEqual([(g["decks"], g["label"]) for g in r["groups"]],
                         [(["w04b-reg"], "reg p2–5"), (["w04-opt"], "p31–35")])

    def test_groups_follow_the_citation_order(self):
        r = resolve(["Gradient descent", "Ridge"], "reg p2–5; p31–35", weeks=[4])
        self.assertEqual([g["label"] for g in r["groups"]], ["reg p2–5", "p31–35"])

    def test_title_without_pages_gives_the_deck_only(self):
        r = resolve("Alpha detail", None)
        self.assertEqual((r["decks"], r["ranges"], r["reason"]), (["w01-intro"], [], "no_pages"))

    def test_garbage_input_never_raises(self):
        for ref in (None, 3, "x", [], {"heading": None}, {"heading": [1, None], "pages": 5}, {"pages": {}}):
            sl.resolve_question(ref, DECKS, HEADINGS, {1})
            sl.resolve_question(ref, [], [], set())

    def test_build_quiz_slides(self):
        quiz = {"scope": {"weeks": [1]}, "source": {}, "questions": [
            {"id": "A1", "source_ref": {"heading": "Alpha detail", "pages": "p4"}},
            {"id": "A2", "source_ref": {"heading": "Shared title"}},
            {"id": "A3", "source_ref": {}},
            {"id": "A4"},
            {"id": "B1", "source_ref": {"heading": "Orphan topic", "pages": "p2"}},
            "junk",
        ]}
        out = sl.build_quiz_slides(quiz, DECKS, LINES)
        self.assertTrue(out["available"])
        self.assertEqual(sorted(out["questions"]), ["A1", "A2", "B1"])
        self.assertEqual([d["id"] for d in out["decks"]], ["w01-intro"])                     # « Shared title » : semaine du quiz
        self.assertEqual(out["questions"]["B1"]["reason"], "no_deck")
        self.assertEqual(set(out["decks"][0]), {"id", "title", "kind", "pages", "weeks", "page_offset"})

    def test_build_without_detail_gives_only_the_decks(self):
        quiz = {"scope": {"weeks": [1]}, "source": {}, "questions": [
            {"id": "A1", "source_ref": {"heading": "Alpha detail", "pages": "p4"}},
            {"id": "B1", "source_ref": {"heading": "Orphan topic", "pages": "p2"}}]}
        out = sl.build_quiz_slides(quiz, DECKS, LINES, detail=False)
        self.assertEqual((out["detail"], out["questions"], out["available"]), (False, {}, True))
        self.assertEqual([d["id"] for d in out["decks"]], ["w01-intro"])                      # semaines du quiz
        self.assertNotIn("p4", json.dumps(out))
        self.assertTrue(sl.build_quiz_slides(quiz, DECKS, LINES)["detail"])
        out = sl.build_quiz_slides({"scope": {"weeks": [5]}, "questions": []}, DECKS, LINES, detail=False)
        self.assertEqual((out["available"], out["reason"]), (False, "no_deck"))

    def test_build_without_note_uses_quiz_weeks(self):
        quiz = {"scope": {"weeks": [3]}, "questions": [{"id": "A1", "source_ref": {"heading": "Anything", "pages": "p2"}}]}
        out = sl.build_quiz_slides(quiz, DECKS, None)
        self.assertEqual(out["questions"]["A1"]["decks"], ["w03a-short", "w03b-long"])
        self.assertTrue(out["questions"]["A1"]["ambiguous"])

    def test_quiz_without_week_nor_note(self):
        quiz = {"questions": [{"id": "A1", "source_ref": {"heading": "Anything", "pages": "p2"}}]}
        out = sl.build_quiz_slides(quiz, DECKS, None)
        self.assertEqual(out["questions"]["A1"].get("guess"), True)
        out = sl.build_quiz_slides({"questions": []}, DECKS, None)
        self.assertEqual((out["available"], out["reason"], out["decks"]), (False, "no_deck", []))

    def test_quiz_weeks_without_deck(self):
        quiz = {"scope": {"weeks": [5]}, "questions": [{"id": "A1", "source_ref": {"heading": "Orphan topic", "pages": "p2"}}]}
        out = sl.build_quiz_slides(quiz, DECKS, LINES)
        self.assertFalse(out["available"])
        self.assertIn("week 5", out["message"])


# --------------------------------------------------------------------------- serveur

QUIZ_ID = "ma1-test-w01"


def malformed_quizzes(note_path):
    """Variantes de quiz.json mal formées (édité à la main, vieux format, autre outil) : GET /slides ne doit jamais lever."""
    ok = [{"id": "A1", "source_ref": {"heading": "Alpha detail", "pages": "p4"}}]
    note = str(note_path)
    return {
        "questions=5": {"questions": 5}, "questions='x'": {"questions": "x"}, "questions={}": {"questions": {"A1": 1}},
        "questions=null": {"questions": None},
        "questions: junk": {"questions": [5, None, "x", [], [1], {"id": 3}, {"id": "q", "source_ref": 5}, {"id": "q", "source_ref": []},
                                          {"id": "q", "source_ref": {"heading": 5, "pages": 7}},
                                          {"id": "q", "source_ref": {"heading": [None, {}, 4], "pages": ["p1"]}}] + ok},
        "source='x'": {"source": "x"}, "source=5": {"source": 5}, "source=[1]": {"source": [1]}, "source=null": {"source": None},
        "note=5": {"source": {"note": 5}}, "note=['a']": {"source": {"note": ["a"]}}, "note with NUL": {"source": {"note": "a\u0000b"}},
        "vault=5": {"source": {"note": "rel.md", "vault": 5}},
        "selector='x', ranges=5": {"source": {"note": note, "selector": "x", "ranges": 5}},
        "ranges: junk": {"source": {"note": note, "selector": {"weeks": "1"}, "ranges": [["a", "b"], 5, [1], [None, 2]]}},
        "scope=[1]": {"scope": [1]}, "scope='x'": {"scope": "x"}, "scope.weeks='1'": {"scope": {"weeks": "1"}},
        "scope.weeks: junk": {"scope": {"weeks": [None, "a", 2.5, True, [1]]}},
    }


def quiz_fixture(note_path):
    return {
        "schema_version": 1, "id": QUIZ_ID, "revision": 1, "errata": [], "title": "Test", "language": "en",
        "created_at": "2026-09-14T10:00:00+02:00",
        "course": {"id": "test", "name": "Test", "semester": "Ma1", "dir": "Ma1/Test", "moc": None},
        "scope": {"label": "W01", "weeks": [1]},
        "source": {"vault": None, "note": str(note_path), "selector": {"weeks": [1], "lines": []}, "ranges": [[1, 5]], "sha256": "x"},
        "questions": [
            {"id": "A1", "source_ref": {"heading": "Alpha detail", "pages": "p4"}},
            {"id": "A2", "source_ref": {"heading": "Alpha topic", "pages": "p3–5, p9"}},
            {"id": "A3", "source_ref": {"heading": "The Five Forces of Competition", "pages": "p8–20"}},
            {"id": "A4", "source_ref": {"heading": "Orphan topic", "pages": "p2"}},
            {"id": "A5", "source_ref": {"heading": "Alpha topic", "pages": "p40"}},
        ],
    }


class SlidesServerCase(unittest.TestCase):
    """Serveur sur un port éphémère ; racine temporaire avec un cours (quiz + slides + deux PDF de test)."""

    @classmethod
    def setUpClass(cls):
        os.environ["QUIZ_QUIET"] = "1"
        cls.tmp = Path(tempfile.mkdtemp())
        cls.root = cls.tmp / "root"
        cls.course = cls.root / "Ma1" / "Test"
        quiz_dir = cls.course / "quizzes" / "W01"
        quiz_dir.mkdir(parents=True)
        (cls.tmp / "note.md").write_text(NOTE, encoding="utf-8")
        (quiz_dir / "quiz.json").write_text(json.dumps(quiz_fixture(cls.tmp / "note.md")), encoding="utf-8")
        cls.slides = cls.course / "quizzes" / "slides"
        cls.slides.mkdir()
        cls.pdf1, cls.pdf2 = make_pdf(12), make_pdf(24)
        (cls.slides / "W01-intro.pdf").write_bytes(cls.pdf1)
        (cls.slides / "W02-industry.pdf").write_bytes(cls.pdf2)
        cls.write_manifest({"version": 1, "decks": [
            {"id": "w01-intro", "file": "W01-intro.pdf", "title": "Lecture 1", "weeks": [1], "pages": 12},
            {"id": "w02-industry", "file": "W02-industry.pdf", "title": "Lecture 2", "weeks": [2], "pages": 24, "page_offset": 1},
            {"id": "w03-ghost", "file": "W03-ghost.pdf", "title": "Fichier absent", "weeks": [3], "pages": 5}]})
        cls.attempt_id = cls.add_attempt(quiz_dir, QUIZ_ID)         # le détail par question n'est donné que pour une correction
        cls.server = serve.make_server(cls.root, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def add_attempt(cls, quiz_dir, quiz_id, stem="20261221-100000"):
        """Écrit une tentative minimale dans `quiz_dir` ; renvoie son id (le serveur ne regarde que son existence)."""
        (quiz_dir / "attempts").mkdir(exist_ok=True)
        (quiz_dir / "attempts" / f"{stem}.json").write_text(json.dumps({"attempt_id": f"{quiz_id}@{stem}", "answers": {}}), encoding="utf-8")
        return f"{quiz_id}@{stem}"

    def detail_url(self, quiz_id=QUIZ_ID, attempt_id=None):
        """GET /slides avec le détail par question (comme la page de correction : ?attempt=<id>)."""
        return f"/api/quizzes/{quiz_id}/slides?attempt={attempt_id or self.attempt_id}"

    @classmethod
    def write_manifest(cls, data):
        (cls.slides / "manifest.json").write_text(json.dumps(data), encoding="utf-8")

    def setUp(self):
        serve.reset_api_modules()
        self.addCleanup(shutil.rmtree, self.root / ".course-quiz", True)

    def req(self, method, path, headers=None, body=None, parse=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        content = r.read()
        c.close()
        if parse:
            try:
                return r.status, json.loads(content), r
            except ValueError:
                pass
        return r.status, content, r

    def get(self, path, **kw):
        return self.req("GET", path, **kw)


class TestSlidesAttemptParts(SlidesServerCase):
    """?attempt= d'une tentative Concept : le détail (pages) des questions d'Approfondir, pas encore passées, n'est pas donné."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        quiz = quiz_fixture(cls.tmp / "note.md")
        quiz["id"] = "ma1-test-parts"
        quiz["scope"] = {"label": "W01b", "weeks": [1]}
        quiz["questions"] = [dict(q, part="core" if q["id"] in ("A1", "A2") else "deep") for q in quiz["questions"]]
        qdir = cls.course / "quizzes" / "W01b"
        qdir.mkdir()
        (qdir / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        (qdir / "attempts").mkdir()
        for stem, parts in (("20261221-100000", ["core"]), ("20261221-110000", ["deep"]), ("20261221-120000", ["core", "deep"]),
                            ("20261221-130000", None), ("20261221-140000", ["junk"])):
            att = {"attempt_id": f"ma1-test-parts@{stem}", "answers": {}}
            if parts is not None:
                att["parts"] = parts
            (qdir / "attempts" / f"{stem}.json").write_text(json.dumps(att), encoding="utf-8")

    def ids(self, stem):
        st, body, _ = self.get(self.detail_url("ma1-test-parts", f"ma1-test-parts@{stem}"))
        self.assertEqual(st, 200)
        self.assertTrue(body["detail"])
        return sorted(body["questions"])

    def test_only_the_questions_of_the_attempt_parts(self):
        self.assertEqual(self.ids("20261221-100000"), ["A1", "A2"])               # core : rien des questions d'Approfondir (A3–A5)
        self.assertEqual(self.ids("20261221-110000"), ["A3", "A4", "A5"])        # deep seulement : rien de A1 / A2
        both = ["A1", "A2", "A3", "A4", "A5"]
        self.assertEqual(self.ids("20261221-120000"), both)
        self.assertEqual(self.ids("20261221-130000"), both)                      # tentative ancienne, sans parts : les deux
        self.assertEqual(self.ids("20261221-140000"), both)                      # parts illisible : les deux (attempt_parts)


class TestSlidesIndexEndpoint(SlidesServerCase):
    def test_resolved_questions(self):
        st, body, r = self.get(self.detail_url())
        self.assertEqual(st, 200)
        self.assertTrue(body["available"])
        self.assertEqual([d["id"] for d in body["decks"]], ["w01-intro", "w02-industry"])      # w03-ghost : PDF absent
        self.assertTrue(any("w03-ghost" in p for p in body["problems"]))
        q = body["questions"]
        self.assertEqual((q["A1"]["decks"], q["A1"]["ranges"], q["A1"]["label"]), (["w01-intro"], [[4, 4]], "p4"))
        self.assertEqual((q["A2"]["ranges"], q["A2"]["dropped"], q["A2"]["label"]), ([[3, 5], [9, 9]], [], "p3–5, p9"))
        self.assertEqual((q["A3"]["decks"], q["A3"]["ranges"]), (["w02-industry"], [[9, 21]]))
        self.assertEqual(q["A4"]["reason"], "no_deck")
        self.assertEqual(q["A5"]["reason"], "out_of_range")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")

    def test_without_attempt_only_the_decks_are_given(self):
        """`GET /api/quizzes/<id>` retire source_ref avant la correction ; /slides ne doit pas le rendre par la bande : sans
        tentative existante du quiz, ni plages de pages, ni label, ni decks propres à chaque question — seulement la liste
        des decks des semaines du quiz."""
        urls = {
            "no attempt": f"/api/quizzes/{QUIZ_ID}/slides",
            "empty": f"/api/quizzes/{QUIZ_ID}/slides?attempt=",
            "unknown attempt": f"/api/quizzes/{QUIZ_ID}/slides?attempt={QUIZ_ID}@20200101-000000",
            "attempt of another quiz": f"/api/quizzes/{QUIZ_ID}/slides?attempt=ma1-other-w01@20261221-100000",
            "not an id": f"/api/quizzes/{QUIZ_ID}/slides?attempt=../../etc/passwd",
            "traversal": f"/api/quizzes/{QUIZ_ID}/slides?attempt={QUIZ_ID}@..%2F..%2Fquiz",
            "id of the quiz only": f"/api/quizzes/{QUIZ_ID}/slides?attempt={QUIZ_ID}",
        }
        for name, url in urls.items():
            st, body, _ = self.get(url)
            self.assertEqual(st, 200, name)
            self.assertEqual((body["detail"], body["questions"]), (False, {}), name)
            self.assertEqual([d["id"] for d in body["decks"]], ["w01-intro"], name)             # semaines du quiz (1) seulement
            text = json.dumps(body)
            for leak in ('"label"', '"ranges"', '"cited"', '"dropped"', "p3–5", "p40"):
                self.assertNotIn(leak, text, name)
        st, body, _ = self.get(self.detail_url())
        self.assertEqual((st, body["detail"]), (200, True))
        self.assertEqual(body["questions"]["A2"]["label"], "p3–5, p9")

    def test_attempt_must_belong_to_this_quiz_and_exist(self):
        other = self.course / "quizzes" / "W05"
        other.mkdir()
        self.addCleanup(shutil.rmtree, other, True)
        quiz = quiz_fixture(self.tmp / "note.md")
        quiz.update(id="ma1-test-w05", scope={"label": "W05", "weeks": [1]})
        (other / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        foreign = self.add_attempt(other, "ma1-test-w05")
        st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides?attempt={foreign}")             # tentative d'un AUTRE quiz
        self.assertEqual((st, body["detail"], body["questions"]), (200, False, {}))
        st, body, _ = self.get(self.detail_url("ma1-test-w05", foreign))
        self.assertEqual((st, body["detail"], sorted(body["questions"])), (200, True, ["A1", "A2", "A3", "A4", "A5"]))
        corrupt = other / "attempts" / "20261221-110000.json"
        corrupt.write_text("{oops", encoding="utf-8")                                           # illisible : n'existe pas
        st, body, _ = self.get(self.detail_url("ma1-test-w05", "ma1-test-w05@20261221-110000"))
        self.assertEqual((st, body["detail"]), (200, False))
        corrupt.write_text("[]", encoding="utf-8")
        self.assertFalse(self.get(self.detail_url("ma1-test-w05", "ma1-test-w05@20261221-110000"))[1]["detail"])

    def test_manifest_absent(self):
        shutil.move(self.slides / "manifest.json", self.tmp / "manifest.bak")
        self.addCleanup(shutil.move, self.tmp / "manifest.bak", self.slides / "manifest.json")
        st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
        self.assertEqual((st, body["available"], body["reason"], body["decks"], body["questions"]), (200, False, "no_manifest", [], {}))

    def test_manifest_invalid(self):
        good = (self.slides / "manifest.json").read_text(encoding="utf-8")
        self.addCleanup((self.slides / "manifest.json").write_text, good, "utf-8")
        for text in ("{oops", "[]", '{"version": 7, "decks": []}', ""):
            (self.slides / "manifest.json").write_text(text, encoding="utf-8")
            st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
            self.assertEqual((st, body["available"], body["reason"]), (200, False, "invalid_manifest"), text)

    def test_deeply_nested_manifest_is_invalid_not_a_500(self):
        """Un manifest de 200 000 « [ » faisait lever RecursionError à json.loads, non attrapée : 500 (avec le texte de l'exception)
        sur toutes les routes slides du cours. Maintenant : invalid_manifest, sans trace de l'exception ; le serveur répond encore."""
        good = (self.slides / "manifest.json").read_text(encoding="utf-8")
        self.addCleanup((self.slides / "manifest.json").write_text, good, "utf-8")
        for text in ("[" * 200_000, '{"version": 1, "decks": ' + "[" * 200_000, '{"a":' * 100_000):
            (self.slides / "manifest.json").write_text(text, encoding="utf-8")
            st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
            self.assertEqual((st, body["available"], body["reason"]), (200, False, "invalid_manifest"), text[:20])
            self.assertNotIn("Recursion", json.dumps(body))
            for path in (f"/api/quizzes/{QUIZ_ID}/slides/w01-intro.pdf", f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages/1.png"):
                self.assertEqual(self.get(path)[0], 404, path)                    # pas de deck : 404 comme avec tout manifest invalide
        (self.slides / "manifest.json").write_text(good, encoding="utf-8")
        self.assertTrue(self.get(f"/api/quizzes/{QUIZ_ID}/slides")[1]["available"])

    def test_unknown_quiz_and_shapes(self):
        self.assertEqual(self.get("/api/quizzes/nope/slides")[0], 404)
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/")[0], 404)                  # URL canonique seulement (voir TestCanonicalUrls)
        for path in (f"/api/quizzes/{QUIZ_ID}/slides/x/y", f"/api/quizzes/{QUIZ_ID}/slides/a.png",
                     f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages", f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/other/1.png"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_only_get(self):
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            st, _, _ = self.req(method, f"/api/quizzes/{QUIZ_ID}/slides", headers={"Content-Type": "application/json"}, body=b"{}")
            self.assertIn(st, (404, 405), method)

    def test_host_is_checked(self):
        st, _, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides", headers={"Host": "evil.example"})
        self.assertEqual(st, 403)

    def test_malformed_quiz_json_never_gives_a_500(self):
        """« questions »: 5, « source »: "x", « note »: 5… répondaient 500 avec le texte de l'exception Python."""
        quiz_dir = self.course / "quizzes" / "W08"
        quiz_dir.mkdir()
        self.addCleanup(shutil.rmtree, quiz_dir, True)
        aid = self.add_attempt(quiz_dir, "ma1-test-w08")
        for name, change in malformed_quizzes(self.tmp / "note.md").items():
            quiz = quiz_fixture(self.tmp / "note.md")
            quiz.update(id="ma1-test-w08", scope={"label": "W08", "weeks": [1]})
            quiz.update(change)
            (quiz_dir / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
            st, body, _ = self.get(self.detail_url("ma1-test-w08", aid))
            self.assertEqual(st, 200, f"{name} : {body}")
            self.assertIsInstance(body["questions"], dict, name)
            self.assertNotIn("Error", json.dumps(body), name)

    def test_note_that_is_not_a_regular_file_is_not_read_by_the_endpoint(self):
        quiz_dir = self.course / "quizzes" / "W08"
        quiz_dir.mkdir()
        self.addCleanup(shutil.rmtree, quiz_dir, True)
        aid = self.add_attempt(quiz_dir, "ma1-test-w08")
        fifo = self.tmp / "pipe.md"
        os.mkfifo(fifo)
        self.addCleanup(fifo.unlink)
        for note in (fifo, Path("/dev/null"), self.tmp):
            quiz = quiz_fixture(note)
            quiz.update(id="ma1-test-w08", scope={"label": "W08", "weeks": [1]})
            (quiz_dir / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
            st, body, _ = self.get(self.detail_url("ma1-test-w08", aid))             # le client a 20 s : un tube nommé ferait échouer ici
            self.assertEqual((st, body["available"]), (200, True), note)
            self.assertEqual(body["questions"]["A1"]["decks"], ["w01-intro"], note)    # repli sur les semaines du quiz

    def test_a_course_without_slides_folder_never_reads_a_predictable_tmp_path(self):
        """Sans bibliothèque, load_manifest lisait <tmp>/course-quiz-no-such-dir/manifest.json, que tout utilisateur local peut écrire."""
        planted = self.tmp / "fake-tmp"
        (planted / "course-quiz-no-such-dir").mkdir(parents=True)
        (planted / "course-quiz-no-such-dir" / "manifest.json").write_text(json.dumps({"version": 1, "decks": [
            {"id": "x", "file": "x.pdf", "weeks": [1], "pages": 3}]}), encoding="utf-8")
        other = self.root / "Ma1" / "Bare" / "quizzes" / "W01"
        other.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root / "Ma1" / "Bare", True)
        quiz = quiz_fixture(self.tmp / "note.md")
        quiz.update(id="ma1-bare-w01", course={"id": "bare", "name": "Bare", "semester": "Ma1", "dir": "Ma1/Bare"})
        (other / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        with mock.patch.object(tempfile, "tempdir", str(planted)), mock.patch.object(sl, "load_manifest", wraps=sl.load_manifest) as spy:
            st, body, _ = self.get("/api/quizzes/ma1-bare-w01/slides")
            self.assertEqual((st, body["available"], body["reason"], body["questions"]), (200, False, "no_manifest", {}))
            self.assertEqual(spy.call_count, 0)                                     # aucune lecture de manifest sans dossier slides
            self.assertEqual(self.get("/api/quizzes/ma1-bare-w01/slides/x.pdf")[0], 404)

    def test_quiz_without_week_and_note(self):
        quiz_dir = self.course / "quizzes" / "W09"
        quiz_dir.mkdir()
        quiz = quiz_fixture(self.tmp / "absent-note.md")
        quiz.update(id="ma1-test-w09", scope={"label": "W09", "weeks": []})
        quiz["source"]["selector"] = {"weeks": [], "lines": []}
        quiz["source"]["ranges"] = []
        (quiz_dir / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        self.addCleanup(shutil.rmtree, quiz_dir, True)
        aid = self.add_attempt(quiz_dir, "ma1-test-w09")
        st, body, _ = self.get(self.detail_url("ma1-test-w09", aid))
        self.assertEqual(st, 200)
        self.assertEqual(body["questions"]["A1"].get("guess"), True)                          # repli : deck assez long
        self.assertTrue(body["available"])

    def test_multi_week_quiz(self):
        quiz_dir = self.course / "quizzes" / "W01-W02"
        quiz_dir.mkdir()
        quiz = quiz_fixture(self.tmp / "note.md")
        quiz.update(id="ma1-test-w01-w02", scope={"label": "W01-W02", "weeks": [1, 2]})
        quiz["source"]["selector"]["weeks"] = [1, 2]
        (quiz_dir / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        self.addCleanup(shutil.rmtree, quiz_dir, True)
        aid = self.add_attempt(quiz_dir, "ma1-test-w01-w02")
        st, body, _ = self.get(self.detail_url("ma1-test-w01-w02", aid))
        self.assertEqual([d["id"] for d in body["decks"]], ["w01-intro", "w02-industry"])
        self.assertEqual(body["questions"]["A3"]["decks"], ["w02-industry"])
        self.assertEqual(body["questions"]["A1"]["decks"], ["w01-intro"])

    def test_decks_carry_a_rev_that_changes_when_the_file_is_replaced(self):
        st, body, _ = self.get(self.detail_url())
        revs = {d["id"]: d.get("rev") for d in body["decks"]}
        self.assertTrue(all(isinstance(r, str) and len(r) == 12 for r in revs.values()), revs)
        self.assertNotEqual(revs["w01-intro"], revs["w02-industry"])
        pdf = self.slides / "W01-intro.pdf"
        self.addCleanup(pdf.write_bytes, self.pdf1)
        pdf.write_bytes(make_pdf(13))                                                        # deck remplacé (slides add --force)
        _, body2, _ = self.get(self.detail_url())
        self.assertNotEqual({d["id"]: d["rev"] for d in body2["decks"]}["w01-intro"], revs["w01-intro"])
        self.assertEqual({d["id"]: d["rev"] for d in body2["decks"]}["w02-industry"], revs["w02-industry"])

    def test_manifest_symlinked_outside_the_root_is_refused(self):
        outside = self.tmp / "outside-manifest.json"
        outside.write_text(json.dumps({"version": 1, "decks": [
            {"id": "w01-evil", "file": "W01-intro.pdf", "title": "EVIL", "weeks": [1], "pages": 3}]}), encoding="utf-8")
        good = (self.slides / "manifest.json").read_text(encoding="utf-8")
        (self.slides / "manifest.json").unlink()
        (self.slides / "manifest.json").symlink_to(outside)
        self.addCleanup(lambda: ((self.slides / "manifest.json").unlink(), (self.slides / "manifest.json").write_text(good, "utf-8")))
        st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
        self.assertEqual((st, body["available"], body["reason"], body["decks"]), (200, False, "invalid_manifest", []))
        self.assertNotIn("EVIL", json.dumps(body))
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-evil.pdf")[0], 404)

    def test_slides_folder_symlinked_outside_the_root_is_ignored(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "manifest.json").write_text(json.dumps({"version": 1, "decks": [
            {"id": "w01-evil", "file": "e.pdf", "weeks": [1], "pages": 3}]}), encoding="utf-8")
        (outside / "e.pdf").write_bytes(make_pdf(3))
        other = self.root / "Ma1" / "Other" / "quizzes"
        (other / "W01").mkdir(parents=True)
        quiz = quiz_fixture(self.tmp / "note.md")
        quiz.update(id="ma1-other-w01", course={"id": "other", "name": "Other", "semester": "Ma1", "dir": "Ma1/Other"})
        (other / "W01" / "quiz.json").write_text(json.dumps(quiz), encoding="utf-8")
        (other / "slides").symlink_to(outside)
        self.addCleanup(shutil.rmtree, self.root / "Ma1" / "Other", True)
        st, body, _ = self.get("/api/quizzes/ma1-other-w01/slides")
        self.assertEqual((st, body["available"], body["reason"]), (200, False, "no_manifest"))
        self.assertEqual(self.get("/api/quizzes/ma1-other-w01/slides/w01-evil.pdf")[0], 404)


class TestCanonicalUrls(SlidesServerCase):
    """Une seule adresse par ressource : barre finale, « // », « %xx » et zéros de tête désignaient le même fichier (et la même
    entrée du cache de rendus) sous d'autres URL ; ils répondent désormais 404. Les URL canoniques, elles, passent."""

    def raw(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})     # chemin tel quel (pas de normalisation du client)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_canonical_urls_answer(self):
        base = f"/api/quizzes/{QUIZ_ID}/slides"
        for path in (base, f"{base}?attempt={self.attempt_id}", f"{base}/w01-intro.pdf"):
            self.assertEqual(self.raw(path), 200, path)

    @unittest.skipUnless(HAVE_PDFTOPPM, "pdftoppm (poppler-utils) absent : rendu des pages non testé")
    def test_canonical_page_urls_answer(self):
        """Les pages PNG se rendent avec pdftoppm : sans lui, le serveur répond 503 (et non 200)."""
        base = f"/api/quizzes/{QUIZ_ID}/slides"
        for path in (f"{base}/w01-intro/pages/3.png", f"{base}/w01-intro/pages/3.png?dpi=80&v=abc"):
            self.assertEqual(self.raw(path), 200, path)

    def test_aliases_are_404(self):
        base = f"/api/quizzes/{QUIZ_ID}/slides"
        for path in (f"{base}/", f"{base}/?attempt={self.attempt_id}", f"{base}/w01-intro/pages/003.png", f"{base}/w01-intro/pages/03.png",
                     f"{base}/w01-intro/pages/3.png/", f"{base}//w01-intro.pdf", f"{base}/w01-intro.pdf/", f"{base}/w01-intro//pages/3.png",
                     f"{base}/w01-intro/pages/%33.png", f"{base}/w01%2Dintro.pdf", f"/api/quizzes/{QUIZ_ID}//slides",
                     f"/api/quizzes/%6da1-test-w01/slides", f"/api//quizzes/{QUIZ_ID}/slides", f"{base}/w01-intro/pages/0.png",
                     f"{base}/w01-intro/pages/00001.png", f"{base}/w01-intro/pages/-3.png"):
            self.assertEqual(self.raw(path), 404, path)

    def test_page_cache_has_one_entry_per_page(self):
        """pages/3.png et pages/003.png partageaient une entrée de cache : une seule URL valide, un seul fichier."""
        croot = self.root / ".course-quiz" / "slides-cache"
        shutil.rmtree(croot, True)
        base = f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages"
        if shutil.which("pdftoppm"):
            self.assertEqual(self.raw(f"{base}/3.png"), 200)
            self.assertEqual(self.raw(f"{base}/003.png"), 404)
            self.assertEqual(len(list(croot.glob("*/*.png"))), 1)


class TestSlidesPdfEndpoint(SlidesServerCase):
    URL = f"/api/quizzes/{QUIZ_ID}/slides/w01-intro.pdf"

    def test_full_file(self):
        st, body, r = self.get(self.URL, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Type")), (200, self.pdf1, "application/pdf"))
        self.assertEqual(r.getheader("Accept-Ranges"), "bytes")
        self.assertIn("W01-intro.pdf", r.getheader("Content-Disposition"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")

    def test_the_rev_query_of_the_link_is_ignored_by_the_route(self):
        """Le lien « Open PDF » porte `?v=<rev>` (cache du navigateur) : même réponse que sans."""
        _, plain, _ = self.get(self.URL, parse=False)
        st, body, r = self.get(self.URL + "?v=abc123", parse=False)
        self.assertEqual((st, body), (200, plain))
        self.assertEqual(r.getheader("Content-Type"), "application/pdf")

    def test_ranges(self):
        n = len(self.pdf1)
        st, body, r = self.get(self.URL, headers={"Range": "bytes=0-9"}, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Range")), (206, self.pdf1[:10], f"bytes 0-9/{n}"))
        st, body, r = self.get(self.URL, headers={"Range": "bytes=100-199"}, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Range")), (206, self.pdf1[100:200], f"bytes 100-199/{n}"))
        st, body, r = self.get(self.URL, headers={"Range": "bytes=-20"}, parse=False)
        self.assertEqual((st, body), (206, self.pdf1[-20:]))
        st, body, r = self.get(self.URL, headers={"Range": f"bytes={n - 5}-"}, parse=False)
        self.assertEqual((st, body), (206, self.pdf1[-5:]))
        st, body, r = self.get(self.URL, headers={"Range": f"bytes={n}-{n + 9}"}, parse=False)
        self.assertEqual((st, r.getheader("Content-Range")), (416, f"bytes */{n}"))
        st, body, r = self.get(self.URL, headers={"Range": "bytes=abc"}, parse=False)
        self.assertEqual((st, body), (200, self.pdf1))                                        # Range illisible : tout le fichier

    def test_ranges_with_numbers_of_thousands_of_digits_are_not_a_500(self):
        """bytes=<5000 chiffres>- / bytes=0-<5000 chiffres> / bytes=-<5000 chiffres> : int() levait ValueError, renvoyée au
        client en 500 avec le texte de l'exception. Début hors du fichier → 416, fin ou longueur démesurées → tout le fichier."""
        n = len(self.pdf1)
        huge = "9" * 5000
        st, body, r = self.get(self.URL, headers={"Range": f"bytes={huge}-"}, parse=False)
        self.assertEqual((st, r.getheader("Content-Range")), (416, f"bytes */{n}"))
        for header in (f"bytes=0-{huge}", f"bytes=-{huge}"):
            st, body, r = self.get(self.URL, headers={"Range": header}, parse=False)
            self.assertEqual((st, body, r.getheader("Content-Range")), (206, self.pdf1, f"bytes 0-{n - 1}/{n}"), header[:12])
        self.assertEqual(self.get(self.URL, parse=False)[0], 200)                 # le serveur répond toujours

    def test_the_pdf_is_served_whatever_sec_fetch_site_says(self):
        """Le PDF n'est PAS protégé contre les requêtes inter-site (seul le rendu PNG l'est) : le lecteur PDF du navigateur
        recharge le document par ses propres requêtes (Range) dont Sec-Fetch-Site n'est pas garanti ; le refuser casserait
        « Open PDF at page N ». Un Origin étranger sur un GET de fichier n'y change rien non plus."""
        for headers in ({}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "same-site", "Range": "bytes=0-9"}, {"Sec-Fetch-Site": "same-origin", "Range": "bytes=0-9"}):
            st, body, _ = self.get(self.URL, headers=headers, parse=False)
            self.assertIn(st, (200, 206), headers)
            self.assertEqual(body, self.pdf1[:10] if "Range" in headers else self.pdf1, headers)

    def test_a_range_request_reads_only_its_range(self):
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("tout le PDF lu")):
            st, body, r = self.get(self.URL, headers={"Range": "bytes=100-199"}, parse=False)
        self.assertEqual((st, body), (206, self.pdf1[100:200]))

    def test_file_body_is_a_lazy_sequence_without_path_in_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "a.pdf"
            f.write_bytes(b"0123456789")
            body = sl._FileBody(f, 10)
            self.assertEqual((len(body), body[2:5], body[:], bytes(body), body[8:99], body[5:2]), (10, b"234", b"0123456789",
                                                                                                    b"0123456789", b"89", b""))
            with self.assertRaises(TypeError):
                body[::2]
            f.unlink()
            with self.assertRaises(OSError) as ctx:
                body[:]
            self.assertNotIn(tmp, str(ctx.exception))

    def test_unreadable_pdf_gives_a_500_without_the_system_path(self):
        if os.geteuid() == 0:
            self.skipTest("root lit tout : chmod 000 sans effet")
        pdf = self.slides / "W01-intro.pdf"
        self.addCleanup(pdf.chmod, 0o644)
        pdf.chmod(0)
        for path in (self.URL, f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages/1.png"):
            st, body, _ = self.get(path)
            self.assertEqual(st, 500, path)
            self.assertRegex(body["error"], "could not (read|render)")
            self.assertNotIn(str(self.tmp), json.dumps(body))
            self.assertNotIn("Errno", json.dumps(body))

    def test_head(self):
        st, body, r = self.req("HEAD", self.URL, parse=False)
        self.assertEqual((st, body, r.getheader("Content-Length")), (200, b"", str(len(self.pdf1))))

    def test_unknown_or_hostile_decks(self):
        for deck in ("w99-none", "w03-ghost", "W01-intro", "w01-intro.pdf", "..", "%2e%2e", "%2e%2e%2fsecret",
                     "..%2f..%2fx", "w01-intro%2f..%2fw01-intro", "a%00b", "w01-intro%0a", "a" * 200, "%5c..", "x%20y"):
            st, _, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides/{deck}.pdf")
            self.assertIn(st, (404, 400), deck)
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/../../x.pdf")[0], 404)
        self.assertEqual(self.get(f"/api/quizzes/%2e%2e/slides/w01-intro.pdf")[0], 404)

    def test_file_with_a_slash_in_the_manifest_is_never_served(self):
        good = (self.slides / "manifest.json").read_text(encoding="utf-8")
        self.addCleanup((self.slides / "manifest.json").write_text, good, "utf-8")
        (self.root / "secret.pdf").write_bytes(make_pdf(1))
        self.addCleanup((self.root / "secret.pdf").unlink)
        for fname in ("../../../../secret.pdf", "/etc/passwd", "../x.pdf", "sub/W01-intro.pdf"):
            self.write_manifest({"version": 1, "decks": [{"id": "w01-intro", "file": fname, "weeks": [1], "pages": 3}]})
            st, body, _ = self.get(self.URL)
            self.assertEqual(st, 404, fname)
            st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides")
            self.assertEqual((body["available"], body["decks"]), (False, []), fname)

    def test_symlinked_pdf_is_not_served(self):
        (self.root / "secret.pdf").write_bytes(make_pdf(1))
        self.addCleanup((self.root / "secret.pdf").unlink)
        link = self.slides / "W05-link.pdf"
        link.symlink_to(self.root / "secret.pdf")
        self.addCleanup(link.unlink)
        good = (self.slides / "manifest.json").read_text(encoding="utf-8")
        self.addCleanup((self.slides / "manifest.json").write_text, good, "utf-8")
        self.write_manifest({"version": 1, "decks": [{"id": "w01-link", "file": "W05-link.pdf", "weeks": [1], "pages": 1}]})
        self.assertEqual(self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-link.pdf")[0], 404)


@unittest.skipUnless(HAVE_PDFTOPPM, "pdftoppm (poppler-utils) absent : rendu des pages non testé")
class TestSlidesPageEndpoint(SlidesServerCase):
    def page(self, n, deck="w01-intro", query=""):
        return self.get(f"/api/quizzes/{QUIZ_ID}/slides/{deck}/pages/{n}.png{query}", parse=False)

    def png_size(self, body):
        return int.from_bytes(body[16:20], "big"), int.from_bytes(body[20:24], "big")

    def test_png_and_cache_layout(self):
        st, body, r = self.page(3)
        self.assertEqual((st, r.getheader("Content-Type"), body[:8]), (200, "image/png", PNG))
        self.assertEqual(r.getheader("Cache-Control"), "private, max-age=3600")
        cached = self.root / ".course-quiz" / "slides-cache" / sha(self.pdf1) / "3-110.png"
        self.assertEqual(cached.read_bytes(), body)
        w, h = self.png_size(body)
        self.assertEqual((w, abs(h - 1100) <= 1), (1467, True))                                                 # largeur dpi × 40/3, proportions gardées

    def test_cross_site_get_neither_renders_nor_fills_the_cache(self):
        """<img src="http://127.0.0.1:8765/api/quizzes/…/pages/N.png"> sur une page quelconque lançait pdftoppm et remplissait le
        cache (<img> n'envoie pas d'Origin, mais Sec-Fetch-Site: cross-site). 403 avant tout rendu ; l'appli (same-origin), la barre
        d'adresse (none) et un client sans ces en-têtes sont servis."""
        cache = self.root / ".course-quiz" / "slides-cache"
        shutil.rmtree(cache, ignore_errors=True)
        url = f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages/6.png"
        own = f"http://127.0.0.1:{self.port}"
        with mock.patch.object(sl.subprocess, "run", side_effect=AssertionError("pdftoppm lancé pour une requête inter-site")):
            for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "http://evil.example"},
                            {"Sec-Fetch-Site": "cross-site", "Origin": own}):
                for query in ("", "?dpi=200"):
                    st, body, _ = self.get(url + query, headers=headers)
                    self.assertEqual((st, body), (403, {"error": "cross-site requests are not allowed here"}), (headers, query))
        self.assertFalse(cache.exists(), "le cache a été rempli par une requête inter-site")
        for headers in ({}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {"Origin": own}):
            shutil.rmtree(cache, ignore_errors=True)
            st, body, r = self.get(url, headers=headers, parse=False)
            self.assertEqual((st, body[:8], r.getheader("Content-Type")), (200, PNG, "image/png"), headers)

    def test_dpi_is_bounded(self):
        sizes = {}
        for dpi in ("60", "110", "200", "20", "999"):
            st, body, _ = self.page(1, query=f"?dpi={dpi}")
            self.assertEqual(st, 200, dpi)
            sizes[dpi] = self.png_size(body)[0]
        self.assertEqual(sizes["20"], sizes["60"])
        self.assertEqual(sizes["999"], sizes["200"])
        self.assertLess(sizes["60"], sizes["110"])
        self.assertLess(sizes["110"], sizes["200"])
        cache = self.root / ".course-quiz" / "slides-cache" / sha(self.pdf1)
        self.assertEqual(sorted(p.name for p in cache.glob("*.png")), ["1-110.png", "1-200.png", "1-60.png"])
        for bad in ("abc", "1e3", "-5", "10.5", "1%20"):
            self.assertEqual(self.page(1, query=f"?dpi={bad}")[0], 400, bad)
        self.assertEqual(self.page(1, query="?dpi=")[0], 200)                                  # vide = défaut

    def test_page_bounds(self):
        self.assertEqual(self.page(12)[0], 200)
        for n in ("0", "13", "00013", "99999", "100000", "-1", "1.5", "abc", "1e2"):
            self.assertEqual(self.page(n)[0], 404, n)

    def test_deck_page_count_comes_from_the_manifest_and_offset_is_not_applied_here(self):
        self.assertEqual(self.page(24, deck="w02-industry")[0], 200)
        self.assertEqual(self.page(25, deck="w02-industry")[0], 404)

    def test_hostile_decks(self):
        for deck in ("..", "%2e%2e", "w01-intro%2f..", "w99", "w03-ghost", "%2e%2e%2f%2e%2e"):
            self.assertEqual(self.page(1, deck=deck)[0], 404, deck)

    def test_second_call_does_not_render_again(self):
        calls = []
        real = subprocess.run

        def spy(cmd, *a, **kw):
            calls.append(cmd)
            return real(cmd, *a, **kw)

        with mock.patch.object(sl.subprocess, "run", spy):
            self.assertEqual(self.page(5)[0], 200)
            self.assertEqual(self.page(5)[0], 200)
            self.assertEqual(self.page(5, query="?dpi=110")[0], 200)
            self.assertEqual(self.page(5, query="?dpi=150")[0], 200)
        self.assertEqual(len(calls), 2)                                                        # 110 une fois, 150 une fois
        cmd = calls[0]
        self.assertEqual(cmd[:2], ["pdftoppm", "-png"])
        self.assertEqual((cmd[cmd.index("-scale-to-x") + 1], cmd[cmd.index("-scale-to-y") + 1]), (str(sl.render_width(110)), "-1"))
        self.assertIn("-singlefile", cmd)
        self.assertEqual((cmd[cmd.index("-f") + 1], cmd[cmd.index("-l") + 1]), ("5", "5"))
        self.assertIsInstance(cmd, list)

    def test_concurrent_requests_render_once_and_at_most_three_at_a_time(self):
        counter = {"now": 0, "max": 0, "calls": 0}
        lock = threading.Lock()
        real = subprocess.run

        def slow(cmd, *a, **kw):
            with lock:
                counter["now"] += 1
                counter["calls"] += 1
                counter["max"] = max(counter["max"], counter["now"])
            try:
                time.sleep(0.25)
                return real(cmd, *a, **kw)
            finally:
                with lock:
                    counter["now"] -= 1

        results = []
        with mock.patch.object(sl.subprocess, "run", slow):
            threads = [threading.Thread(target=lambda n=n: results.append(self.page(n)[0])) for n in [1] * 4 + [2, 3, 4, 5, 6, 7]]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(results, [200] * 10)
        self.assertEqual(counter["calls"], 7)                                                  # page 1 : un seul rendu
        self.assertLessEqual(counter["max"], sl.MAX_RENDERS)
        self.assertGreater(counter["max"], 1)

    def test_pdftoppm_missing_is_503(self):
        with mock.patch.object(sl.subprocess, "run", side_effect=FileNotFoundError("pdftoppm")):
            st, body, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages/9.png")
        self.assertEqual(st, 503)
        self.assertIn("pdftoppm", body["error"])

    def test_timeout_is_504_and_nothing_is_cached(self):
        with mock.patch.object(sl.subprocess, "run", side_effect=subprocess.TimeoutExpired("pdftoppm", 30)):
            st, _, _ = self.get(f"/api/quizzes/{QUIZ_ID}/slides/w01-intro/pages/10.png")
        self.assertEqual(st, 504)
        self.assertFalse((self.root / ".course-quiz" / "slides-cache" / sha(self.pdf1) / "10-110.png").exists())
        self.assertEqual(self.page(10)[0], 200)                                                # l'erreur ne reste pas

    def test_broken_pdf_is_500_without_leftovers(self):
        (self.slides / "W07-bad.pdf").write_bytes(b"%PDF-1.4 not really")
        self.addCleanup((self.slides / "W07-bad.pdf").unlink)
        good = (self.slides / "manifest.json").read_text(encoding="utf-8")
        self.addCleanup((self.slides / "manifest.json").write_text, good, "utf-8")
        self.write_manifest({"version": 1, "decks": [{"id": "w01-bad", "file": "W07-bad.pdf", "weeks": [1], "pages": 3}]})
        st, body, _ = self.page(1, deck="w01-bad")
        self.assertEqual(st, 500)
        leftovers = [p for p in (self.root / ".course-quiz" / "slides-cache").rglob("*") if p.is_file()]
        self.assertEqual(leftovers, [])

    def test_replaced_pdf_gets_a_new_cache_key(self):
        shutil.copyfile(self.slides / "W01-intro.pdf", self.tmp / "keep.pdf")
        self.addCleanup(shutil.copyfile, self.tmp / "keep.pdf", self.slides / "W01-intro.pdf")
        first = self.page(2)[1]
        other = make_pdf(12).replace(b"Slide", b"Folie")
        (self.slides / "W01-intro.pdf").write_bytes(other)
        second = self.page(2)[1]
        self.assertNotEqual(first, second)
        self.assertEqual(len({p.parent.name for p in (self.root / ".course-quiz" / "slides-cache").glob("*/2-110.png")}), 2)


class TestCachePrune(unittest.TestCase):
    def test_oldest_files_go_first_and_stale_tmp_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            croot = Path(tmp)
            (croot / "aa").mkdir()
            for i in range(5):
                f = croot / "aa" / f"{i}-110.png"
                f.write_bytes(b"x" * 1000)
                os.utime(f, (1000 + i, 1000 + i))
            stale = croot / ".tmp" / "render-old"
            stale.mkdir(parents=True)
            os.utime(stale, (1, 1))
            fresh = croot / ".tmp" / "render-new"
            fresh.mkdir()
            removed = sl.prune_cache(croot, limit=3000)
            left = sorted(p.name for p in (croot / "aa").glob("*.png"))
            self.assertEqual(left, ["3-110.png", "4-110.png"])                                # sous 80 % de 3000
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())
            self.assertEqual(removed, 4)
            self.assertEqual(sl.prune_cache(croot, limit=10 ** 9), 0)
            self.assertEqual(sl.prune_cache(croot / "absent", limit=1), 0)


class TestCacheLimitFromEnv(unittest.TestCase):
    """QUIZ_SLIDES_CACHE_MB non numérique levait ValueError À L'IMPORT : toutes les routes de slides répondaient 500."""

    def test_valid_values(self):
        self.assertEqual(sl.cache_limit_from_env({}), 1_000_000_000)
        self.assertEqual(sl.cache_limit_from_env({"QUIZ_SLIDES_CACHE_MB": "250"}), 250_000_000)
        self.assertEqual(sl.cache_limit_from_env({"QUIZ_SLIDES_CACHE_MB": " 0.5 "}), 500_000)
        self.assertEqual(sl.cache_limit_from_env({"QUIZ_SLIDES_CACHE_MB": "0"}), 0)
        self.assertEqual(sl.cache_limit_from_env({"QUIZ_SLIDES_CACHE_MB": ""}), 1_000_000_000)

    def test_invalid_values_fall_back_and_are_logged(self):
        import contextlib
        import io
        for raw in ("abc", "nan", "inf", "-5", "1e999", "10 Mo", "1,5", "0x10", "\x00"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(sl.cache_limit_from_env({"QUIZ_SLIDES_CACHE_MB": raw}), 1_000_000_000, raw)
            self.assertIn("QUIZ_SLIDES_CACHE_MB", err.getvalue(), raw)
            self.assertIn("1000 Mo", err.getvalue(), raw)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            sl.cache_limit_from_env({"QUIZ_SLIDES_CACHE_MB": "abc", "QUIZ_QUIET": "1"})
        self.assertEqual(err.getvalue(), "")                                                    # QUIZ_QUIET : pas de journal

    def test_import_survives_a_bad_value(self):
        env = {**os.environ, "QUIZ_SLIDES_CACHE_MB": "abc"}
        env.pop("QUIZ_QUIET", None)
        p = subprocess.run([sys.executable, "-c", "import slides; print(slides.CACHE_LIMIT)"], cwd=SKILL / "scripts",
                           capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "1000000000"), p.stderr)
        self.assertIn("QUIZ_SLIDES_CACHE_MB", p.stderr)


class TestWeekGuess(unittest.TestCase):
    """Semaine probable d'un PDF (`quiz.py slides scan`) : le nom du fichier d'abord, les dossiers parents seulement à défaut.
    Le préfixe de dossier « 01_Lecture_Slides » l'emportait sur le numéro du fichier : toute la bibliothèque d'econometrics était
    annoncée « semaine 1? »."""

    def test_the_file_name_wins_over_a_numbered_folder(self):
        for rel, week in (("01_Lecture_Slides/MGT581_Fall2026_01_CausalInference.pdf", 1),
                          ("01_Lecture_Slides/MGT581_Fall2026_02_OLS.pdf", 2),
                          ("01_Lecture_Slides/MGT581_Fall2026_03_OLS.pdf", 3),
                          ("01_Lecture_Slides/MGT581_Fall2026_08_ModelFit_RCT.pdf", 8),
                          ("econometrics/01_Lecture_Slides/MGT581_Fall2026_05_Inference.pdf", 5),
                          ("02_Course_Notes/Chapter_06_RCT.pdf", 6),                       # mot-clé « chapter » du nom
                          ("03_Problem_Sets/Set 4.pdf", 4),                                 # nombre isolé du nom
                          ("ADA/lectures/09 - Learning from data_ Unsupervised learning.pdf", 9)):
            self.assertEqual(sl.week_guess(rel), week, rel)

    def test_keywords_of_the_name_still_work(self):
        for rel, week in (("W02-industry.pdf", 2), ("Micro_Ch3a_Producer_Theory_Short_Run.pdf", 3), ("Micro_Ch4_Perfect_Comp__Welfare.pdf", 4),
                          ("lecture03b.pdf", 3), ("ML_course/lectures/03/lecture03b.pdf", 3), ("01_Lecture_Slides/Week 7 slides.pdf", 7),
                          ("Lecture 2 - part 1.pdf", 2), ("Semaine_5.pdf", 5), ("01_Lecture_Slides/W11_summary.pdf", 11)):
            self.assertEqual(sl.week_guess(rel), week, rel)

    def test_folders_are_used_when_the_name_has_no_week(self):
        for rel, week in (("course content/02 - Industry/x.pdf", 2), ("01_Lecture_Slides/Syllabus.pdf", 1), ("Week 5/summary.pdf", 5),
                          ("ML_course/lectures/03/slides.pdf", 3), ("ADA/lectures/10+11 - Handling text data.pdf", 10)):
            self.assertEqual(sl.week_guess(rel), week, rel)

    def test_what_is_not_a_week_is_not_guessed(self):
        for rel in ("Midterm.pdf", "final-exam-2023-solutions.pdf", "00_Admin/Syllabus_MGT581_2026_2027.pdf", "cheatsheet_v3.pdf",
                    "Micro/Midterm_Moodle_mock.pdf", "00_Admin/Coding_Exam_Guidelines.pdf", "Report 99.pdf", "GM_slide9a_9b_preview.pdf",
                    "00 - Syllabus/Syllabus_Corporate Strategy_EPFL_2026-27.pdf"):                    # année scolaire, pas la semaine 27
            self.assertIsNone(sl.week_guess(rel), rel)

    def test_scan_announces_each_pdf_with_its_own_week(self):
        with tempfile.TemporaryDirectory() as tmp:
            course = Path(tmp) / "Ma1" / "Econometrics"
            names = {"MGT581_Fall2026_02_OLS.pdf": 2, "MGT581_Fall2026_08_ModelFit_RCT.pdf": 8, "Overview.pdf": 1}
            (course / "01_Lecture_Slides").mkdir(parents=True)
            for name in names:
                (course / "01_Lecture_Slides" / name).write_bytes(make_pdf(3))
            with mock.patch.object(sl, "pdf_info", lambda path: {"pages": 3}):
                found = {Path(f["relative"]).name: f["week_guess"] for f in sl.scan_candidates(course)}
        self.assertEqual(found, names)


# --------------------------------------------------------------------------- quiz.py slides

QUIZ_PY = SKILL / "scripts" / "quiz.py"


def cli(*args):
    env = {**os.environ, "QUIZ_AUTOGRADE": "0"}
    p = subprocess.run([sys.executable, str(QUIZ_PY), *args], capture_output=True, text=True, timeout=120, env=env)
    return p.returncode, p.stdout + p.stderr


@unittest.skipUnless(HAVE_PDFINFO, "pdfinfo (poppler-utils) absent : quiz.py slides add non testé")
class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "EPFL"
        self.course = self.root / "Ma1" / "Test"
        (self.course / "course content" / "02 - Industry").mkdir(parents=True)
        self.pdf = self.course / "course content" / "02 - Industry" / "lecture two.pdf"
        self.pdf.write_bytes(make_pdf(24))
        (self.course / "course content" / "lecture_annotated.pdf").write_bytes(make_pdf(5))
        (self.course / "quizzes" / "W02").mkdir(parents=True)
        self.vault = self.tmp / "vault"
        (self.vault / "Ma1" / "Test").mkdir(parents=True)
        self.note = self.vault / "Ma1" / "Test" / "Notes.md"
        self.note.write_text(NOTE, encoding="utf-8")
        self.common = ("--root", str(self.root), "--vault", str(self.vault))

    def add(self, *extra, pdf=None):
        return cli("slides", "add", str(self.course), str(pdf or self.pdf), "--week", "2", *self.common, *extra)

    def test_add_list_scan(self):
        code, out = cli("slides", "list", str(self.course), *self.common)
        self.assertEqual(code, 0)
        self.assertIn("Aucune bibliothèque", out)
        code, out = self.add("--title", "Lecture 2 — Industry", "--headings", "The Five Forces of Competition", "Industry")
        self.assertEqual(code, 0, out)
        sdir = self.course / "quizzes" / "slides"
        self.assertEqual(sorted(p.name for p in sdir.iterdir()), ["W02-lecture-2-industry.pdf", "manifest.json"])
        data = json.loads((sdir / "manifest.json").read_text(encoding="utf-8"))
        deck = data["decks"][0]
        self.assertEqual((data["version"], deck["id"], deck["pages"], deck["weeks"], deck["kind"], deck["page_offset"]),
                         (1, "w02-lecture-2-industry", 24, [2], "slides", 0))
        self.assertEqual(deck["sha256"], sha(self.pdf.read_bytes()))
        self.assertEqual(deck["headings"], ["The Five Forces of Competition", "Industry"])
        self.assertEqual(deck["source"], "Ma1/Test/course content/02 - Industry/lecture two.pdf")
        self.assertEqual((sdir / deck["file"]).read_bytes(), self.pdf.read_bytes())
        manifest, problems = sl.validate_manifest(data)
        self.assertEqual((len(manifest["decks"]), problems), (1, []))
        code, out = cli("slides", "list", str(self.course), *self.common)
        self.assertIn("w02-lecture-2-industry", out)
        self.assertIn("24 p.", out)
        code, out = cli("slides", "scan", str(self.course), *self.common)
        self.assertIn("déjà dans la bibliothèque : w02-lecture-2-industry", out)
        self.assertIn("annoté", out)
        self.assertIn("semaine 2?", out)
        code, out = cli("slides", "scan", str(self.course), "--json", *self.common)
        listing = {f["relative"]: f for f in json.loads(out)}
        self.assertEqual(listing["course content/02 - Industry/lecture two.pdf"]["in_library"], "w02-lecture-2-industry")
        self.assertEqual(listing["course content/02 - Industry/lecture two.pdf"]["pages"], 24)
        self.assertEqual(listing["course content/lecture_annotated.pdf"]["annotated"], True)

    def test_add_refuses_duplicates_and_bad_input(self):
        self.assertEqual(self.add()[0], 0)
        code, out = self.add()
        self.assertEqual(code, 1)
        self.assertIn("déjà dans la bibliothèque", out)                                         # même sha256
        (self.course / "bad.pdf").write_bytes(b"not a pdf")
        code, out = self.add(pdf=self.course / "bad.pdf")
        self.assertEqual(code, 1)
        self.assertIn("pdfinfo", out)
        self.assertEqual(sorted(p.name for p in (self.course / "quizzes" / "slides").iterdir()), ["W02-lecture-two.pdf", "manifest.json"])
        code, out = cli("slides", "add", str(self.course), str(self.course / "nope.pdf"), "--week", "2", *self.common)
        self.assertEqual(code, 1)
        self.assertIn("introuvable", out)
        code, out = cli("slides", "add", str(self.course), str(self.pdf), *self.common)
        self.assertNotEqual(code, 0)                                                            # --week obligatoire

    def test_second_deck_of_a_week_gets_a_letter_and_manifest_is_preserved(self):
        self.assertEqual(self.add("--title", "First")[0], 0)
        path = self.course / "quizzes" / "slides" / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["decks"][0]["verified"] = {"method": "à la main"}
        data["missing"] = [{"week": 2, "reason": "x"}, {"week": 5, "reason": "y"}]
        data["extra"] = 1
        path.write_text(json.dumps(data), encoding="utf-8")
        other = self.course / "other.pdf"
        other.write_bytes(make_pdf(7))
        code, out = self.add("--title", "Second", "--prefix", "reg", "--offset", "2", "--kind", "reader", pdf=other)
        self.assertEqual(code, 0, out)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([d["file"] for d in data["decks"]], ["W02-first.pdf", "W02b-second.pdf"])   # le premier est « a » implicitement
        self.assertEqual(data["decks"][0]["verified"], {"method": "à la main"})
        self.assertEqual((data["decks"][1]["page_prefix"], data["decks"][1]["page_offset"], data["decks"][1]["kind"]), ("reg", 2, "reader"))
        self.assertEqual(data["missing"], [{"week": 5, "reason": "y"}])                         # la semaine 2 est couverte
        self.assertEqual(data["extra"], 1)
        self.assertEqual([p.name for p in path.parent.glob(".*")], [])                          # pas de .tmp oublié

    def test_resolve_and_validate_warning(self):
        self.assertEqual(self.add("--headings", "The Five Forces of Competition")[0], 0)
        quiz = quiz_fixture(self.note)
        quiz["source"]["note"] = str(self.note)
        quiz["scope"] = {"label": "W02", "weeks": [2]}
        quiz["questions"] = [
            {"id": "A1", "source_ref": {"heading": "The Five Forces of Competition › (1/5) Bargaining power of buyers", "pages": "p10–11"}},
            {"id": "A2", "source_ref": {"heading": "The Five Forces of Competition", "pages": "p20–30"}},
            {"id": "A3", "source_ref": {"heading": "The Five Forces of Competition", "pages": "p40"}},
            {"id": "A4", "source_ref": {"heading": "Orphan topic", "pages": "p2"}},
        ]
        qpath = self.course / "quizzes" / "W02" / "quiz.json"
        qpath.write_text(json.dumps(quiz), encoding="utf-8")
        code, out = cli("slides", "resolve", str(qpath), *self.common)
        self.assertEqual(code, 0, out)
        self.assertIn("A1", out)
        self.assertIn("w02-lecture-two 10–11", out)
        self.assertIn("2 résolue(s)", out)
        self.assertIn("2 en échec", out)
        code, out = cli("slides", "resolve", str(qpath), "--question", "A2", "--json", *self.common)
        rows = json.loads(out)["rows"]
        self.assertEqual([r["id"] for r in rows], ["A2"])
        self.assertEqual(rows[0]["result"]["ranges"], [[20, 24]])
        self.assertEqual(rows[0]["result"]["dropped"], [])
        # validate : avertissements (jamais d'erreur) pour les pages au-delà du deck
        problems = sl.page_warnings(quiz, self.course)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any("A2" in p and "p20–30" in p and "dépasse la fin" in p for p in problems))
        self.assertTrue(any("A3" in p and "p40" in p for p in problems))

    def test_resolve_does_not_count_unreadable_pages_as_resolved(self):
        self.assertEqual(self.add("--headings", "The Five Forces of Competition")[0], 0)
        quiz = quiz_fixture(self.note)
        quiz["scope"] = {"label": "W02", "weeks": [2]}
        long_text = "p10–11 " + "voir aussi les slides de la semaine passée " * 8
        quiz["questions"] = [
            {"id": "A1", "source_ref": {"heading": "The Five Forces of Competition", "pages": "p10–11"}},
            {"id": "A2", "source_ref": {"heading": "The Five Forces of Competition", "pages": 5}},
            {"id": "A3", "source_ref": {"heading": "The Five Forces of Competition", "pages": "see the slides"}},
            {"id": "A4", "source_ref": {"heading": "The Five Forces of Competition", "pages": long_text + "xx"}},
        ]
        qpath = self.course / "quizzes" / "W02" / "quiz.json"
        qpath.write_text(json.dumps(quiz), encoding="utf-8")
        code, out = cli("slides", "resolve", str(qpath), *self.common)
        self.assertEqual(code, 0, out)
        self.assertIn("1 résolue(s)", out)
        self.assertIn("3 en échec", out)
        for line in out.splitlines():
            if line.startswith(("A2", "A3", "A4")):
                self.assertIn("pages illisibles", line)
                self.assertNotIn("[ok]", line)
        a4 = next(line for line in out.splitlines() if line.startswith("A4"))
        self.assertLess(len(a4), 200)                                        # la citation est coupée à 40 caractères
        self.assertIn("…", a4)
        warnings = sl.page_warnings(quiz, self.course)
        self.assertTrue(any(w.startswith("A2") and "illisible" in w for w in warnings), warnings)
        self.assertTrue(any(w.startswith("A3") and "illisible" in w for w in warnings), warnings)
        self.assertFalse(any(w.startswith("A1") for w in warnings), warnings)

    def test_resolve_without_library(self):
        qpath = self.course / "quizzes" / "W02" / "quiz.json"
        qpath.write_text(json.dumps(quiz_fixture(self.note)), encoding="utf-8")
        code, out = cli("slides", "resolve", str(qpath), *self.common)
        self.assertEqual(code, 0)
        self.assertIn("Pas de bibliothèque", out)
        self.assertEqual(sl.page_warnings(quiz_fixture(self.note), self.course), [])

    def test_skeleton_writes_source_slides(self):
        out_dir = self.course / "quizzes" / "W01"
        code, out = cli("skeleton", str(self.course), str(self.note), "--week", "1", "--out", str(out_dir / "quiz.json"), *self.common)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads((out_dir / "quiz.json").read_text(encoding="utf-8"))["source"]["slides"], [])    # pas de manifest
        self.assertEqual(self.add()[0], 0)
        other = self.course / "w1.pdf"
        other.write_bytes(make_pdf(12))
        self.assertEqual(cli("slides", "add", str(self.course), str(other), "--week", "1", *self.common)[0], 0)
        code, out = cli("skeleton", str(self.course), str(self.note), "--week", "1", "--out", str(out_dir / "quiz.json"), "--force", *self.common)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads((out_dir / "quiz.json").read_text(encoding="utf-8"))["source"]["slides"], ["w01-w1"])
        self.assertIn("slides = w01-w1", out)
        code, out = cli("skeleton", str(self.course), str(self.note), "--week", "1", "--week", "2",
                        "--out", str(out_dir / "quiz.json"), "--force", *self.common)
        self.assertEqual(json.loads((out_dir / "quiz.json").read_text(encoding="utf-8"))["source"]["slides"], ["w01-w1", "w02-lecture-two"])

    def test_locate_reports_the_library(self):
        moc = self.vault / "Index & MOCs"
        moc.mkdir()
        (moc / "0299 Test MOC.md").write_text("# Test\n[[Ma1/Test/Notes]]\n", encoding="utf-8")
        code, out = cli("locate", "Test", *self.common)
        self.assertEqual(code, 0, out)
        self.assertIn("slides : aucune bibliothèque", out)
        self.assertEqual(self.add()[0], 0)
        code, out = cli("locate", "Test", *self.common)
        self.assertIn("1 deck(s), semaines 2", out)
        self.assertIn("SANS deck : semaines 1, 3, 4, 5", out)
        code, out = cli("locate", "Test", "--json", *self.common)
        state = json.loads(out)[0]["slides"]
        self.assertEqual((state["manifest"], state["decks"], state["weeks"], state["missing_weeks"]), (True, 1, [2], [1, 3, 4, 5]))

    def test_week_guess(self):
        for rel, week in (("course content/02 - Industry/x.pdf", 2), ("ML_course/lectures/03/lecture03a.pdf", 3),
                          ("Micro_Ch4_Perfect.pdf", 4), ("01_Lecture_Slides/Week 7 slides.pdf", 7), ("Midterm.pdf", None)):
            self.assertEqual(sl.week_guess(rel), week, rel)


# --------------------------------------------------------------------------- slides.js sous node

# Citations « exotiques » : les deux implémentations doivent les lire pareil (chiffres pleine chasse, espaces insécables…)
TWIN_EXOTIC = ["p３", "p٣", "p.\u00a026–32", "p10\u2009–\u200913", "\ufeffp3", "\x1cp3", "\x85p3", "p3\x85", "\u212a p3", "\u017flides 3",
               "p1\u30002", "loss\u00a0p5", "p３–５"]


# DOM minimal pour exécuter slides.js sous node (fenêtre des slides, liens de source) : juste ce que le fichier utilise.
FAKE_DOM_JS = r"""
let ROOT;
const camel = (k) => k.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
class N {
  constructor(tag) {
    this.tag = tag; this.kids = []; this.parent = null; this.dataset = {}; this.attrs = {}; this.on = {}; this.cls = new Set();
    this.scrollTop = 0; this.clientHeight = 100; this.style = { setProperty() {} };
    this.classList = { add: (...c) => c.forEach((x) => this.cls.add(x)), remove: (...c) => c.forEach((x) => this.cls.delete(x)),
                       contains: (c) => this.cls.has(c) };
  }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n === ROOT; }
  get children() { return this.kids.filter((k) => k.tag !== "#text"); }
  _nodes(list) { return list.flat().filter((k) => k != null && k !== false).map((k) => (typeof k === "object" ? k : Object.assign(new N("#text"), { text: String(k) }))); }
  _drop(k) { const i = this.kids.indexOf(k); if (i >= 0) this.kids.splice(i, 1); k.parent = null; }
  _put(list, at) { for (const k of list) if (k.parent) k.parent._drop(k); list.forEach((k) => (k.parent = this)); this.kids.splice(at < 0 ? this.kids.length : at, 0, ...list); }
  append(...c) { this._put(this._nodes(c), -1); }
  prepend(...c) { this._put(this._nodes(c), 0); }
  replaceChildren(...c) { for (const k of [...this.kids]) this._drop(k); this.append(...c); }
  remove() { if (this.parent) this.parent._drop(this); }
  addEventListener(t, f) { (this.on[t] = this.on[t] || []).push(f); }
  removeEventListener(t, f) { this.on[t] = (this.on[t] || []).filter((g) => g !== f); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  focus() {} scrollIntoView() {} getBoundingClientRect() { return { top: 0 }; }
  matches(sel) {
    const m = /^([a-z]*)((?:\.[\w-]+)*)(?:\[([\w-]+)\])?$/.exec(sel);
    if (!m) throw new Error("selector not supported by the fake DOM: " + sel);
    return (!m[1] || m[1] === this.tag) && m[2].split(".").filter(Boolean).every((c) => this.cls.has(c)) && (!m[3] || camel(m[3].replace(/^data-/, "")) in this.dataset);
  }
  querySelectorAll(sel) { const out = []; const walk = (n) => { for (const k of n.kids) { if (k.matches(sel)) out.push(k); walk(k); } }; walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  text() { return this.tag === "#text" ? this.text : this.kids.map((k) => (k.tag === "#text" ? k.text : k.text())).join(""); }
}
const el = (tag, attrs, ...kids) => {
  const n = new N(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") String(v).split(/\s+/).filter(Boolean).forEach((c) => n.cls.add(c));
    else if (k.startsWith("data-")) n.dataset[camel(k.slice(5))] = String(v);
    else if (k.startsWith("aria-")) n.attrs[k] = String(v);
    else if (/^on[a-z]+$/.test(k)) n.addEventListener(k.slice(2), v);
    else n[k] = v;
  }
  n.append(...kids);
  return n;
};
const handlers = {};
let info;
const CQ = { on(ev, f) { handlers[ev] = f; }, h: { el, api: async () => info },
  ui: { modal(o) {
    const dialog = el("div", {}, el("h2", { class: "cq-modal-h" }, o.title)); dialog.append(o.body);
    ROOT.append(dialog);
    return { dialog, el: dialog, close() { dialog.remove(); if (o.onClose) o.onClose(); } };
  } } };
ROOT = new N("body");
global.window = { CQ }; global.document = {};
const live = new Set(); let created = 0, honor = true; const pending = [];
URL.createObjectURL = () => { const u = "blob:" + (++created); live.add(u); return u; };
URL.revokeObjectURL = (u) => live.delete(u);
global.fetch = (url, opts) => new Promise((res, rej) => {
  const rec = { url, res, aborted: false };
  pending.push(rec);
  if (opts && opts.signal) opts.signal.addEventListener("abort", () => { rec.aborted = true; if (honor) rej(Object.assign(new Error("aborted"), { name: "AbortError" })); });
});
const answer = (rec) => rec.res({ ok: true, blob: async () => ({}) });
const tick = () => new Promise((r) => setTimeout(r, 5));
require("./assets/slides.js");
"""


def run_node(script):
    p = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60, cwd=str(SKILL))
    if p.returncode != 0:
        raise AssertionError(p.stderr or p.stdout)
    return json.loads(p.stdout)


@unittest.skipUnless(NODE, "node absent : slides.js non testé")
class TestSlidesJs(unittest.TestCase):
    def test_check(self):
        for name in ("slides.js", "app.js"):
            p = subprocess.run([NODE, "--check", str(SKILL / "assets" / name)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_parse_pages_is_the_twin_of_the_python_one(self):
        texts = [c[0] for c in PARSE_CASES] + ["p5; ;p6", "pp 3,4", "loss  p5 ,  p9", "P7", "Reg P3–4, loss p2"] + TWIN_EXOTIC
        got = run_node(f"const m=require('./assets/slides.js');console.log(JSON.stringify({json.dumps(texts)}.map(t=>m.parsePages(t))))")
        for text, js in zip(texts, got):
            self.assertEqual(js, sl.parse_pages(text), text)

    def test_parse_pages_twin_fuzz(self):
        """Mêmes résultats en Python et en JS sur des chaînes tirées d'un alphabet hostile : chiffres non ASCII (« ３ », « ٣ »),
        espaces que JS et Unicode ne comptent pas pareil (\\u00a0, \\u2009, \\ufeff, \\x1c, \\x85), lettres qui se replient en k / s
        / i sous IGNORECASE (« K » kelvin, « ſ », « ı »)."""
        import random
        rng = random.Random(7)
        alphabet = list("pP.,;() \n-–loss reg  ſK123456789０３٣") + ["pp", "page", "slides", "sl", "\u00a0", "\u2009", "\u2028", "\u3000",
                    "\ufeff", "\x1c", "\x85", "\u212a", "\u017f", "\u0131", "\u2212", "—", "loss ", "ML "]
        texts = ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 14))) for _ in range(4000)]
        got = run_node(f"const m=require('./assets/slides.js');const t=JSON.parse({json.dumps(json.dumps(texts))});"
                       "console.log(JSON.stringify(t.map(x=>m.parsePages(x))))")
        diffs = [(t, sl.parse_pages(t), js) for t, js in zip(texts, got) if sl.parse_pages(t) != js]
        self.assertEqual(diffs, [], diffs[:5])

    def test_non_strings(self):
        got = run_node("const m=require('./assets/slides.js');console.log(JSON.stringify([null,undefined,12,{},[]].map(m.parsePages)))")
        self.assertEqual(got, [[]] * 5)

    def test_pdf_page_and_clip(self):
        got = run_node("""const m=require('./assets/slides.js');
          console.log(JSON.stringify([m.pdfPage(10,1,24),m.pdfPage(24,1,24),m.pdfPage(1,-3,24),m.pdfPage(99,0,24),m.pdfPage(5),m.pdfPage('7','2',40),
            m.clipRange([20,40],1,24),m.clipRange([30,40],1,24),m.clipRange([1,2],-5,24),m.clipRange([3,4],0,12)]))""")
        self.assertEqual(got, [11, 24, 1, 24, 5, 9, [21, 24], None, None, [3, 4]])

    def test_format_and_merge(self):
        got = run_node("""const m=require('./assets/slides.js');
          console.log(JSON.stringify([m.fmtPages([[10,13],[20,20]]),m.fmtPages([[5,5]],'loss'),m.fmtPages([]),
            m.mergeRanges([[6,6],[4,8],[9,9],[20,22],[1,2]])]))""")
        self.assertEqual(got, ["p10–13, p20", "loss p5", "", [[1, 2], [4, 9], [20, 22]]])

    def test_chips(self):
        got = run_node("""const m=require('./assets/slides.js');
          const q = (heading, pages) => ({source_ref: {heading, pages}});
          console.log(JSON.stringify([
            m.chipsFor(q('The Five Forces of Competition › (1/5) Bargaining power of buyers', 'p10–11')),
            m.chipsFor(q(['Globalisation', 'Sustainability', 'Complexity'], 'p6–9')),
            m.chipsFor(q(['Optimization landscapes', 'Convexity'], 'p6–8, p38–39; loss p11–13')),
            m.chipsFor(q('Only a title')),
            m.chipsFor(q(undefined, 'p3')),
            m.chipsFor({}), m.chipsFor(null), m.chipsFor(q('x', 'unreadable')),
            m.chipsFor(q('A', 'p20, p10–13, p12')),
          ]))""")
        buyers, three, prefixed, plain, nothing, empty, none_, unreadable, sorted_ = got
        self.assertEqual((buyers[0]["pages"], buyers[0]["prefix"], buyers[0]["ranges"], buyers[0]["clickable"]),
                         ("p10–11", None, [[10, 11]], True))
        # la pastille montre le DERNIER segment du chemin (sans « (1/5) »), le chemin complet est dans l'infobulle
        self.assertEqual(buyers[0]["head"], "Bargaining power of buyers")
        self.assertEqual(buyers[0]["label"], "Bargaining power of buyers · p10–11")
        self.assertEqual(len(buyers), 1)
        self.assertEqual(buyers[0]["title"], "The Five Forces of Competition › (1/5) Bargaining power of buyers — p10–11")
        self.assertEqual([(c["label"], c["ranges"]) for c in three],
                         [("Globalisation; Sustainability; Complexity · p6–9", [[6, 9]])])
        self.assertEqual([(c["prefix"], c["pages"], c["ranges"]) for c in prefixed],
                         [(None, "p6–8, p38–39", [[6, 8], [38, 39]]), ("loss", "loss p11–13", [[11, 13]])])
        self.assertTrue(all(c["label"].startswith("Optimization landscapes; Convexity · ") for c in prefixed))
        self.assertEqual(plain, [{"label": "Only a title", "head": "Only a title", "title": "Only a title", "pages": "", "prefix": None, "ranges": [],
                                  "clickable": False}])                                   # sans pages : le texte d'origine, sans raccourci
        self.assertEqual([c["label"] for c in nothing], ["p3"])
        self.assertEqual((empty, none_), ([], []))
        self.assertFalse(unreadable[0]["clickable"])
        self.assertEqual(unreadable[0]["label"], "x (unreadable)")                  # pages illisibles : le texte d'origine, pas perdu
        self.assertEqual(sorted_[0]["ranges"], [[10, 13], [20, 20]])

    def test_short_head_keeps_the_last_segment_only(self):
        got = run_node("""const m=require('./assets/slides.js');
          console.log(JSON.stringify([m.shortHead('Five Forces › Buyers'), m.shortHead('A › B › (3⁄5) The C'), m.shortHead('Solo'), m.shortHead(''),
            m.shortHead(undefined), m.shortHead(' › '), m.shortHead('x › ' + 'long '.repeat(30)).length,
            m.chipsFor({source_ref: {heading: ['Five Forces › Buyers', 'Five Forces › Suppliers'], pages: 'p10–13'}})[0].label]))""")
        self.assertEqual(got[:6], ["Buyers", "C", "Solo", "", "", ""])
        self.assertLessEqual(got[6], 32)
        self.assertEqual(got[7], "Buyers; Suppliers · p10–13")

    def test_dropped_notes_say_which_pages_are_outside_the_deck(self):
        got = run_node("""const m=require('./assets/slides.js');
          const decks=[{id:'a',pages:37},{id:'b',pages:10}];
          const qi={groups:[{decks:['a'],ranges:[[5,7]],dropped:['p99']},{decks:['b'],ranges:[[2,3]],dropped:['loss p40','loss p50'],prefix:'loss'},{decks:['a'],ranges:[[1,1]],dropped:[]}]};
          console.log(JSON.stringify([m.droppedNotes(qi,decks), m.droppedNotes(qi), m.droppedNotes(null,decks), m.droppedNotes({groups:[{decks:['a'],ranges:[[1,2]]}]},decks),
            m.unavailableText({available:true,decks},{decks:['a'],reason:'out_of_range',groups:[{decks:['a'],ranges:[],dropped:['p99']}],dropped:['p99']})]))""")
        self.assertEqual(got[0], ["p99 is beyond this deck (37 pages)", "loss p40, loss p50 are beyond this deck (10 pages)"])
        self.assertEqual(got[1][0], "p99 is beyond this deck")                       # deck inconnu : sans le nombre de pages
        self.assertEqual((got[2], got[3]), ([], []))
        self.assertEqual(got[4], "p99 is beyond this deck (37 pages).")

    def test_the_window_tells_when_one_cited_range_is_outside_the_deck(self):
        """« p5–7, p99 » : l'onglet p5–7 s'ouvre ; p99 (hors du deck de 37 pages) n'était mentionné nulle part."""
        got = run_node(FAKE_DOM_JS + """
          (async () => {
            info = {available: true, decks: [{id: 'd', title: 'D', kind: 'slides', pages: 37, weeks: [1], page_offset: 0}],
              questions: {A2: {decks: ['d'], ranges: [[5, 7]], dropped: ['p99'], groups: [{decks: ['d'], prefix: null, ranges: [[5, 7]], dropped: ['p99']}]},
                          A3: {decks: ['d'], ranges: [[5, 7]], dropped: [], groups: [{decks: ['d'], prefix: null, ranges: [[5, 7]], dropped: []}]}}};
            const out = [];
            for (const id of ['A2', 'A3']) {
              const modal = CQ.slides.open({ quiz: { id: 'z' }, question: { id, source_ref: { heading: 'x', pages: 'p5–7, p99' } }, explain: true });
              await tick();
              const note = ROOT.querySelector('.sl-note');
              out.push([ROOT.querySelectorAll('.sl-tab').length, note ? note.text() : null]);
              modal.close();
            }
            console.log(JSON.stringify(out));
          })();""")
        self.assertEqual(got, [[1, "p99 is beyond this deck (37 pages)."], [1, None]])

    def test_shorten_title(self):
        got = run_node("""const m=require('./assets/slides.js');
          console.log(JSON.stringify([m.shortenTitle('Sustained value creation as managerial objective'),
            m.shortenTitle('A › B › C'), m.shortenTitle('The Five Forces of Competition › (3⁄5) Threat of substitutes'),
            m.shortenTitle(''), m.shortenTitle(undefined), m.shortenTitle('Short')]))""")
        self.assertEqual(got[0], "Sustained value creation as…")
        self.assertEqual(got[1], "B › C")
        self.assertEqual(got[2], "Five Forces of Competition › Threat of substitutes")
        self.assertEqual(got[3:], ["", "", "Short"])
        self.assertTrue(all(len(p) <= 29 for p in got[0].split(" › ")))

    def test_zoom_and_dpi(self):
        got = run_node("""const m=require('./assets/slides.js');
          console.log(JSON.stringify([m.dpiFor(0.5),m.dpiFor(1),m.dpiFor(1.25),m.dpiFor(1.5),m.dpiFor(2),
            m.stepZoom(1,1),m.stepZoom(1,-1),m.stepZoom(2,1),m.stepZoom(0.5,-1),m.stepZoom(1.1,1)]))""")
        self.assertEqual(got, [110, 110, 150, 150, 200, 1.25, 0.75, 2, 0.5, 1.25])

    def test_tabs_and_hint(self):
        got = run_node("""const m=require('./assets/slides.js');
          const info = {groups: [{decks: ['a'], prefix: null, ranges: [[6,8],[38,39]]}, {decks: ['b'], prefix: 'loss', ranges: [[11,13]]}]};
          const tabs = m.tabsFor(info);
          console.log(JSON.stringify([tabs.map(t=>t.label), m.tabForHint(tabs,[38,38]), m.tabForHint(tabs,[12,12]), m.tabForHint(tabs,null),
            m.tabForHint(tabs,[99,99]), m.tabForHint(tabs,[7,7],1), m.tabsFor(null), m.tabsFor({groups:[{ranges:[[3,3]]}]}).map(t=>t.label)]))""")
        self.assertEqual(got, [["p6–8", "p38–39", "loss p11–13"], 1, 2, 0, 0, 0, [], ["p3"]])

    def test_leaving_a_range_tab_never_leaves_a_blob_url_behind(self):
        """Les pages en vol d'un onglet quitté se résolvaient dans des figures détachées : leur URL d'objet n'était jamais libérée."""
        for honor in ("true", "false"):                  # fetch qui respecte l'abandon, ou qui répond quand même
            got = run_node(FAKE_DOM_JS + """
              honor = %s;
              info = {available: true, decks: [{id: 'd', title: 'D', kind: 'slides', pages: 30, weeks: [1], page_offset: 0, rev: 'abc'}],
                questions: {A1: {decks: ['d'], ranges: [[3, 6], [8, 12]], groups: [{decks: ['d'], prefix: null, ranges: [[3, 6], [8, 12]]}]}}};
              (async () => {
                const q = { id: 'A1', source_ref: { heading: 'x', pages: 'p3–6, p8–12' } };
                const modal = CQ.slides.open({ quiz: { id: 'z' }, question: q, explain: true });
                await tick();
                const first = pending.slice();                                               // p3…p6 : 4 requêtes
                ROOT.querySelectorAll('.sl-tab')[1].on.click[0]();                           // onglet « p8–12 » : 5 requêtes
                const second = pending.slice(first.length);
                first.forEach(answer);                                                       // les anciennes répondent quand même
                await tick();
                const afterOld = created;
                second.slice(0, 3).forEach(answer);
                await tick();
                const mid = [created, live.size];
                ROOT.querySelectorAll('.sl-tab')[0].on.click[0]();                           // retour à « p3–6 » avant la fin des trois autres
                const third = pending.slice(first.length + second.length);
                second.slice(3).forEach(answer);                                             // réponses tardives de l'onglet quitté
                await tick();
                third.forEach(answer);
                await tick();
                const before = [created, live.size];
                modal.close();                                                               // fermeture : tout est libéré
                console.log(JSON.stringify({ n: [first.length, second.length, third.length], aborted: first.every((r) => r.aborted), afterOld, mid, before,
                  after: live.size }));
              })();""" % honor)
            self.assertEqual(got["n"], [4, 5, 4], honor)
            self.assertTrue(got["aborted"], honor)                  # l'onglet quitté abandonne ses requêtes
            self.assertEqual(got["afterOld"], 0, honor)             # réponses tardives : aucune URL créée
            self.assertEqual(got["mid"], [3, 3], honor)             # les trois pages de l'onglet courant
            self.assertEqual(got["before"], [7, 4], honor)          # 3 + 4 pages de « p3–6 » ; les 3 de « p8–12 » libérées au changement d'onglet
            self.assertEqual(got["after"], 0, honor)                # fermeture : plus aucune URL vivante

    def test_a_closed_window_ignores_the_pages_still_in_flight(self):
        got = run_node(FAKE_DOM_JS + """
          honor = false;
          info = {available: true, decks: [{id: 'd', title: 'D', kind: 'slides', pages: 30, weeks: [1], page_offset: 0}],
            questions: {A1: {decks: ['d'], ranges: [[3, 6]], groups: [{decks: ['d'], prefix: null, ranges: [[3, 6]]}]}}};
          (async () => {
            const modal = CQ.slides.open({ quiz: { id: 'z' }, question: { id: 'A1', source_ref: { heading: 'x', pages: 'p3–6' } }, explain: true });
            await tick();
            const n = pending.length;
            modal.close();
            pending.forEach(answer);
            await tick();
            console.log(JSON.stringify({ n, created, live: live.size, aborted: pending.every((r) => r.aborted) }));
          })();""")
        self.assertEqual(got, {"n": 4, "created": 0, "live": 0, "aborted": True})

    def test_pdf_link_carries_the_deck_rev(self):
        """Les pages en PNG ont `&v=<rev>` ; le PDF (Cache-Control 5 min) doit l'avoir aussi après un `slides add --force`."""
        got = run_node(FAKE_DOM_JS + """
          (async () => {
            const out = [];
            for (const rev of ['abc', undefined]) {
              info = {available: true, decks: [{id: 'd', title: 'D', kind: 'slides', pages: 30, weeks: [1], page_offset: 0, rev}],
                questions: {A1: {decks: ['d'], ranges: [[3, 6]], groups: [{decks: ['d'], prefix: null, ranges: [[3, 6]]}]}}};
              const modal = CQ.slides.open({ quiz: { id: 'z' + out.length }, question: { id: 'A1', source_ref: { heading: 'x', pages: 'p3–6' } }, explain: true });
              await tick();
              out.push([ROOT.querySelector('.sl-pdf').href, pending[pending.length - 1].url]);
              modal.close();
            }
            console.log(JSON.stringify(out));
          })();""")
        self.assertEqual(got[0], ["/api/quizzes/z0/slides/d.pdf?v=abc#page=3", "/api/quizzes/z0/slides/d/pages/6.png?dpi=110&v=abc"])
        self.assertEqual(got[1][0], "/api/quizzes/z1/slides/d.pdf#page=3")

    def test_source_links_show_the_heading_once_and_each_one_is_judged_on_its_own_pages(self):
        """La ligne « Reread » est du texte cliquable (<a role=button>, pas une pastille) : « Titre › Sous-titre (p6–8) ; loss p40 »."""
        got = run_node(FAKE_DOM_JS + """
          info = {available: true, decks: [{id: 'a', title: 'A', kind: 'slides', pages: 30, weeks: [1], page_offset: 0},
                                           {id: 'b', title: 'B', kind: 'slides', pages: 10, weeks: [1], page_offset: 0, page_prefix: 'loss'}],
            questions: {A1: {decks: ['a', 'b'], ranges: [[6, 8]], groups: [{decks: ['a'], prefix: null, ranges: [[6, 8]]}]},     // « loss p40 » : hors du deck b
                        A2: {decks: ['a'], ranges: [[6, 8]], groups: [{decks: ['a'], prefix: null, ranges: [[6, 8]]}, {decks: ['b'], prefix: 'loss', ranges: [[2, 3]]}]},
                        A3: {decks: [], ranges: [], groups: [], reason: 'no_deck'}}};
          (async () => {
            const long = 'Industry attractiveness › Profitability differs across industries';
            const decorate = async (q) => {
              const holder = new N('span');
              handlers['results:card']({ card: { querySelector: () => holder }, q, quiz: { id: 'z' } });
              await tick();
              return holder;
            };
            const view = (holder) => holder.querySelectorAll('.sl-link').map((b) => {
              const sr = b.querySelector('.sr-only'); const srText = sr ? sr.text() : '';
              return { tag: b.tag, off: b.cls.has('sl-off'), title: b.title, role: b.role, tabindex: b.tabindex, sr: !!sr, srText, text: b.text().replace(srText, '') };
            });
            const one = await decorate({ id: 'A1', source_ref: { heading: long, pages: 'p6–8; loss p40' } });
            const two = await decorate({ id: 'A2', source_ref: { heading: ['A', 'B'], pages: 'p6–8; loss p2–3' } });
            const none = await decorate({ id: 'A3', source_ref: { heading: 'x', pages: 'p6–8' } });
            const bare = await decorate({ id: 'A2', source_ref: { pages: 'p6–8' } });                                  // pages sans titre
            const loose = await decorate({ id: 'A2', source_ref: { heading: 'Only a title' } });                       // titre sans pages : texte tel quel
            console.log(JSON.stringify({ one: view(one), two: view(two), none: view(none), bare: view(bare), loose: view(loose),
              oneText: one.text(), looseText: loose.text(), buttons: [one, two, none].map((h) => h.querySelectorAll('button').length) }));
          })();""")
        full = "Industry attractiveness › Profitability differs across industries"
        self.assertEqual([(c["tag"], c["off"], c["text"]) for c in got["one"]],
                         [("a", False, f"{full} (p6–8)"), ("span", True, "loss p40")])        # titre, une fois ; loss p40 inactif
        first, second = got["one"]
        self.assertEqual((first["role"], first["tabindex"], first["sr"]), ("button", "0", False))      # focusable, sans href
        self.assertIn("open the slides", first["title"])
        self.assertTrue(all(full in c["title"] for c in got["one"]), got["one"])                        # chemin complet en infobulle
        self.assertIn("slides not available", second["title"])
        self.assertIn("The cited pages (loss p40) are not in the slide deck.", second["title"])         # la raison, dans l'infobulle
        self.assertTrue(second["sr"])                                                                   # mention pour lecteurs d'écran
        self.assertIn("The cited pages (loss p40) are not in the slide deck.", second["srText"])       # … qui porte aussi la raison (pas seulement le survol)
        self.assertIsNone(second.get("role"))                                                           # inactif : ni bouton ni focusable
        self.assertIsNone(second.get("tabindex"))
        self.assertEqual([(c["off"], c["text"]) for c in got["two"]], [(False, "A; B (p6–8)"), (False, "loss p2–3")])
        self.assertEqual([c["off"] for c in got["none"]], [True])
        self.assertIn("no deck", got["none"][0]["title"])
        self.assertEqual([(c["off"], c["text"]) for c in got["bare"]], [(False, "p6–8")])
        self.assertEqual(got["loose"], [])                                                              # pas de pages : pas de lien
        self.assertEqual(got["looseText"], "Reread: Only a title")
        self.assertTrue(got["oneText"].startswith(f"Reread: {full} (p6–8); loss p40"), got["oneText"])   # séparateur « ; »
        self.assertEqual(got["buttons"], [0, 0, 0])                                                     # plus aucun <button> : voir cheatsheet.js

    def test_source_link_text(self):
        got = run_node("""const m=require('./assets/slides.js');
          const q = (heading, pages) => ({source_ref: {heading, pages}});
          const text = (heading, pages, i = 0, showHead = true) => { const c = m.chipsFor(q(heading, pages)); return m.sourceLinkText(c[i], [].concat(heading || []), showHead); };
          console.log(JSON.stringify([
            text('Strategy development › Strategic tensions', 'p35'),
            text('The Five Forces of Competition › (1/5) Bargaining power of buyers', 'p10–11'),
            text('A', 'p12, p13'),
            text('A', 'p6–8, p38–39; loss p11–13'),
            text('A', 'p6–8, p38–39; loss p11–13', 1),
            text('A', 'p6–8, p38–39; loss p11–13', 1, true),
            text('A', 'p6–8; loss p11–13', 0, false),
            text(['Globalisation', 'Sustainability'], 'p6–9'),
            text('Corporate strategy › Strategy development › Strategic tensions', 'p1'),
            text(undefined, 'p3–4'),
            text('Only a title'),
            text('x', 'unreadable'),
            text('A', 'p20, p10–13, p12'),
            text('Short › ' + 'long '.repeat(20), 'p2'),
            m.sourceLinkText(null, ['x']), m.sourceLinkText({clickable: true, pages: 'p2'}), m.sourceLinkText({clickable: true, pages: 'p2'}, null)]))""")
        self.assertEqual(got[0], "Strategy development › Strategic tensions (p35)")
        self.assertEqual(got[1], "Five Forces of Competition › Bargaining power of buyers (p10–11)")   # sans article ni « (1/5) »
        self.assertEqual(got[2], "A (p12–13)")                                                          # pages jointes
        self.assertEqual(got[3], "A (p6–8, p38–39)")
        self.assertEqual(got[4], "A (loss p11–13)")                                                     # le titre est écrit sur chaque lien…
        self.assertEqual(got[5], got[4])
        self.assertEqual(got[6], "p6–8")                                                                # …sauf quand showHead est faux
        self.assertEqual(got[7], "Globalisation; Sustainability (p6–9)")
        self.assertEqual(got[8], "Strategy development › Strategic tensions (p1)")                      # deux derniers niveaux
        self.assertEqual(got[9], "p3–4")                                                                # pages seules : sans parenthèses
        self.assertEqual(got[10], "Only a title")
        self.assertEqual(got[11], "x (unreadable)")                                                     # pages illisibles : texte d'origine
        self.assertEqual(got[12], "A (p10–13, p20)")
        self.assertTrue(got[13].startswith("Short › long long") and "…" in got[13] and got[13].endswith(" (p2)"), got[13])
        self.assertEqual(got[14:], ["", "p2", "p2"])

    def test_source_link_text_of_a_heading_with_tex_is_text(self):
        got = run_node("""const app=require('./assets/app.js');
          global.window={CQ:{h:{plainTeX:app.plainTeX}}};
          const m=require('./assets/slides.js');
          const h='Measure theory › Conditions for a $\\\\sigma$-algebra';
          console.log(JSON.stringify(m.sourceLinkText(m.chipsFor({source_ref:{heading:h,pages:'p34'}})[0], [h])))""")
        self.assertEqual(got, "Measure theory › Conditions for a σ-algebra (p34)")

    def test_a_source_link_opens_with_click_enter_and_space_only(self):
        got = run_node(FAKE_DOM_JS + """
          info = {available: true, decks: [{id: 'd', title: 'D', kind: 'slides', pages: 37, weeks: [1], page_offset: 0}],
            questions: {A2: {decks: ['d'], ranges: [[5, 7]], groups: [{decks: ['d'], prefix: null, ranges: [[5, 7]]}]}}};
          (async () => {
            const holder = new N('span');
            handlers['results:card']({ card: { querySelector: () => holder }, q: { id: 'A2', source_ref: { heading: 'H', pages: 'p5–7' } }, quiz: { id: 'z' } });
            await tick();
            const link = holder.querySelector('.sl-link');
            const key = (k) => { const e = { key: k, prevented: false, preventDefault() { this.prevented = true; } }; link.on.keydown.forEach((f) => f(e)); return e.prevented; };
            const opened = () => ROOT.kids.length;
            const out = { before: opened(), other: [key('a'), key('Tab'), key('Escape')], afterOther: opened() };
            out.enter = key('Enter'); await tick(); out.afterEnter = opened();
            out.space = key(' '); await tick(); out.afterSpace = opened();
            link.on.click.forEach((f) => f({})); await tick(); out.afterClick = opened();
            console.log(JSON.stringify(out));
          })();""")
        self.assertEqual((got["before"], got["other"], got["afterOther"]), (0, [False, False, False], 0))
        self.assertEqual((got["enter"], got["afterEnter"]), (True, 1))                      # preventDefault : Espace ne fait pas défiler la page
        self.assertEqual((got["space"], got["afterSpace"], got["afterClick"]), (True, 2, 3))

    def test_the_link_text_survives_the_cheat_sheet_export(self):
        """cheatsheet.js ignore les <button> : la ligne « Reread » rendue par slides.js doit rester du texte dans l'extrait Markdown
        (un <a> sans href, texte pour lecteurs d'écran du lien inactif exclu)."""
        got = run_node(FAKE_DOM_JS + """
          info = {available: true, decks: [{id: 'a', title: 'A', kind: 'slides', pages: 30, weeks: [1], page_offset: 0}],
            questions: {A1: {decks: ['a'], ranges: [[6, 8]], groups: [{decks: ['a'], prefix: null, ranges: [[6, 8]]}]}}};
          (async () => {
            const holder = new N('span'); holder.cls.add('reread');
            handlers['results:card']({ card: { querySelector: () => holder }, q: { id: 'A1', source_ref: { heading: 'Five Forces › Buyers', pages: 'p6–8; loss p40' } }, quiz: { id: 'z' } });
            await tick();
            const conv = (n) => (n.tag === '#text' ? { nodeType: 3, nodeValue: n.text }
              : { nodeType: 1, nodeName: n.tag.toUpperCase(), childNodes: n.kids.map(conv), getAttribute: (a) => (a === 'class' ? [...n.cls].join(' ') : null) });
            const theme = { nodeType: 1, nodeName: 'SPAN', childNodes: [{ nodeType: 3, nodeValue: 'Theme: ' }, { nodeType: 1, nodeName: 'A', childNodes: [{ nodeType: 3, nodeValue: 'Strategy' }], getAttribute: () => null }], getAttribute: () => null };
            const src = { nodeType: 1, nodeName: 'P', childNodes: [theme, conv(holder)], getAttribute: (a) => (a === 'class' ? 'src' : null) };
            delete global.window; delete global.document;
            const cs = require('./assets/cheatsheet.js');
            console.log(JSON.stringify(cs.selectionToMarkdown({ nodeType: 11, nodeName: '#document-fragment', childNodes: [src] })));
          })();""")
        self.assertEqual(got, "Theme: Strategy\nReread: Five Forces › Buyers (p6–8); loss p40")

    def test_tab_for_hint_follows_the_group_of_the_chip_not_only_the_page_numbers(self):
        """ML : la numérotation recommence à chaque deck. `loss p7–8` ne doit pas ouvrir l'onglet `p6–8` d'un autre deck."""
        got = run_node("""const m=require('./assets/slides.js');
          const info={groups:[{decks:['w02-optimization'],ranges:[[6,8],[38,39]],prefix:null},{decks:['w01c-loss-functions'],ranges:[[7,8]],prefix:'loss'}]};
          const chips=m.chipsFor({source_ref:{heading:['A','B'],pages:'p6–8, p38–39; loss p7–8'}});
          const tabs=m.tabsFor(info);
          console.log(JSON.stringify([tabs.map(t=>t.label), chips.map(c=>c.prefix),
            m.tabForHint(tabs, chips[1].ranges[0], 0, chips[1].prefix), m.tabForHint(tabs, chips[0].ranges[0], 0, chips[0].prefix),
            m.tabForHint(tabs, [38,38], 0, null), m.tabForHint(tabs, chips[1]), m.tabForHint(tabs, chips[0]),
            m.tabForHint(tabs, [7,8]), m.tabForHint(tabs, [7,8], 0, 'LOSS'),
            m.tabForHint(tabs, [50,50], 0, 'loss'), m.tabForHint(tabs, [50,50], 0, null), m.tabForHint(tabs, [7,8], 0, 'reg'),
            m.tabForHint([], [1,1], 0, 'loss')]))""")
        labels, prefixes, *picks = got
        self.assertEqual(labels, ["p6–8", "p38–39", "loss p7–8"])
        self.assertEqual(prefixes, [None, "loss"])
        # loss p7–8 → 2 ; p6–8 → 0 ; p38 → 1 ; pastille entière idem ; sans préfixe fourni : 1ᵉʳ onglet qui recoupe (compat) ;
        # 'LOSS' (casse) → 2 ; préfixe sans page commune : 1ᵉʳ onglet du groupe ; préfixe inconnu : recoupement seul
        self.assertEqual(picks, [2, 0, 1, 2, 0, 0, 2, 2, 0, 0, 0])

    def test_tabs_carry_the_page_offset_of_their_deck_and_use_it_for_the_hint(self):
        got = run_node("""const m=require('./assets/slides.js');
          const decks=[{id:'a',page_offset:0},{id:'b',page_offset:2}];
          const info={groups:[{decks:['a'],ranges:[[6,8]],prefix:null},{decks:['b'],ranges:[[9,10]],prefix:'loss'}]};
          const tabs=m.tabsFor(info, decks);
          console.log(JSON.stringify([tabs.map(t=>t.offset), m.tabForHint(tabs,[7,8],0,'loss'), m.tabForHint(tabs,[7,8]), m.tabForHint(tabs,[7,8],0,null),
            m.tabsFor(info).map(t=>t.offset)]))""")
        self.assertEqual(got, [[0, 2], 1, 0, 0, [None, None]])        # page citée 7–8 + décalage 2 du deck b = pages PDF 9–10

    def test_viewable(self):
        got = run_node("""const m=require('./assets/slides.js');
          const ok={available:true,questions:{A1:{decks:['a'],groups:[{decks:['a'],ranges:[[3,4]]}]},A2:{decks:[],groups:[]},
            A3:{decks:['a'],groups:[{decks:['a'],ranges:[]}],reason:'out_of_range'}}};
          console.log(JSON.stringify([m.viewable(ok,{id:'A1'}), m.viewable(ok,{id:'A2'}), m.viewable(ok,{id:'A3'}), m.viewable(ok,{id:'Z'}),
            m.viewable({available:false,questions:ok.questions},{id:'A1'}), m.viewable(null,{id:'A1'}), m.viewable(ok,null)]))""")
        self.assertEqual(got, [True, False, False, False, False, False, False])

    def test_a_citation_whose_deck_is_missing_is_not_viewable_and_says_so(self):
        """`missing` du serveur : le lien est inactif (tirets), « To review » défile jusqu'à la carte (viewable faux), la fenêtre dit
        quel deck manque, et la citation d'un autre deck de la même question reste ouvrable."""
        got = run_node("""const m=require('./assets/slides.js');
          const miss=[{prefix:'intro',label:'intro p12–16'}];
          const only={available:true,decks:[{id:'a'}],questions:{A1:{decks:[],groups:[],reason:'deck_missing',missing:miss}}};
          const mixed={available:true,decks:[{id:'a',page_offset:0,pages:20}],questions:{A1:{decks:['a'],ranges:[[5,5]],missing:miss,
            groups:[{decks:['a'],ranges:[[5,5]],prefix:'loss'}]}}};
          const chips=m.chipsFor({source_ref:{heading:'x',pages:'intro p12–16; loss p5'}});
          console.log(JSON.stringify([m.viewable(only,{id:'A1'}), m.unavailableText(only, only.questions.A1), m.missingNotes(only.questions.A1),
            m.viewable(mixed,{id:'A1'}), chips.map(c=>m.chipAvailable(c, mixed.questions.A1, mixed.decks)), m.missingNotes(mixed.questions.A1),
            m.missingNotes(null), m.missingNotes({})]))""")
        self.assertEqual(got[0], False)
        self.assertEqual(got[1], "The cited deck (intro p12–16) is not in this course's slide library.")
        self.assertEqual(got[2], ["intro p12–16: this deck is not in the slide library"])
        self.assertEqual(got[3:], [True, [False, True], ["intro p12–16: this deck is not in the slide library"], [], []])

    def test_headings_with_tex_are_shown_as_text_in_chips_and_tooltips(self):
        """Titre « Conditions for a $\\sigma$-algebra » : la pastille, l'infobulle et la ligne de contexte n'affichent pas le TeX brut
        (CQ.h.plainTeX d'app.js quand la page est là ; la pastille coupée par une ellipse ne peut plus laisser un `$` ouvert)."""
        got = run_node("""const app=require('./assets/app.js');
          global.window={CQ:{h:{plainTeX:app.plainTeX}}};
          const m=require('./assets/slides.js');
          const c=m.chipsFor({source_ref:{heading:'Measure theory › Conditions for a $\\\\sigma$-algebra and the cost $\\\\mathbf{w}$',pages:'p34'}});
          console.log(JSON.stringify([c[0].label, c[0].title, c[0].head]))""")
        self.assertNotIn("$", json.dumps(got))
        self.assertNotIn("\\", got[0] + got[1] + got[2])
        self.assertIn("σ-algebra", got[1])
        self.assertTrue(got[0].endswith("· p34"))

    def test_plain_tex_of_a_heading(self):
        """app.plainTeX : les mêmes délimiteurs que md() ; le texte hors des `$…$` n'est pas touché ; jamais d'exception."""
        texts = ["Conditions for a $\\sigma$-algebra", "cost is convex in $\\mathbf{w}$", "Bias of $\\hat{\\beta}_1$ and $x^2$", "Var $(X)=\\frac{a}{b}$",
                 "costs \\$5 here", "no math", "", "$\\mathbf{w}^\\top x$", "$$\\sum_{i=1}^n x_i$$ end", "open $ only", "$\\foo{bar}$"]
        got = run_node("const m=require('./assets/app.js');console.log(JSON.stringify(%s.map(m.plainTeX).concat([m.plainTeX(null), m.plainTeX(5)])))"
                       % json.dumps(texts))
        self.assertEqual(got, ["Conditions for a σ-algebra", "cost is convex in w", "Bias of β₁ and x²", "Var (X)=a/b", "costs $5 here",
                               "no math", "", "wᵀ x", "∑_(i=1)ⁿ xᵢ end", "open $ only", "foobar", None, 5])

    def test_open_gives_false_when_there_is_nothing_to_show_so_navigator_can_scroll(self):
        """navigator.js (« To review ») défile jusqu'à la carte quand open() rend false ou une Promise de false."""
        got = run_node("""
          const calls=[]; let reply;
          const node=()=>({replaceChildren(){}, classList:{add(){}}, querySelector(){return null}});
          const CQ={on(){}, h:{el:node, api:async(m,u)=>{calls.push(u); return reply;}},
                    ui:{modal:(o)=>{calls.push('modal:'+o.title); return {dialog:node(), close(){}};}}};
          global.window={CQ}; global.document={};
          require('./assets/slides.js');
          (async()=>{
            const out=[]; const q={id:'A1',source_ref:{heading:'x',pages:'p2'}};
            reply={available:false,reason:'no_manifest',message:'none',decks:[],questions:{}};
            out.push(await CQ.slides.open({quiz:{id:'z1'},question:q}));                                   // pas de bibliothèque
            reply={available:true,decks:[{id:'a'}],questions:{A1:{decks:[],groups:[],weeks:[5],reason:'no_deck'}}};
            out.push(await CQ.slides.open({quiz:{id:'z2'},question:q}));                                   // aucun deck pour cette question
            out.push(await CQ.slides.open({quiz:{id:'z2'},question:{id:'Q9'}}));                           // question inconnue (réponse déjà en cache)
            out.push(CQ.slides.open({quiz:{id:'z2'},question:q}));                                          // en cache : false tout de suite
            out.push(CQ.slides.open({}), CQ.slides.open({quiz:{id:'z2'}}));                                 // arguments invalides
            const before=calls.filter(c=>String(c).startsWith('modal')).length;
            const m=CQ.slides.open({quiz:{id:'z2'},question:q,explain:true});                              // ouverture avec explain : la fenêtre dit pourquoi
            await new Promise(r=>setTimeout(r,5));
            reply={available:false,reason:'error',message:'boom',decks:[],questions:{}};
            out.push(await CQ.slides.open({quiz:{id:'z3'},question:q}));                                   // erreur réseau de load()
            console.log(JSON.stringify({out, modals:calls.filter(c=>String(c).startsWith('modal')).length, before, explain: !!m && m!==false, apiCalls:calls.filter(c=>String(c).includes('/slides')).length}));
          })();""")
        self.assertEqual(got["out"], [False] * 7)
        self.assertEqual((got["before"], got["modals"], got["explain"]), (0, 1, True))        # seule la fenêtre `explain` s'est ouverte
        self.assertEqual(got["apiCalls"], 3)                                                  # un appel par quiz (z1, z2, z3)

    def test_the_request_names_the_attempt_being_corrected(self):
        """Le détail par question n'est donné que pour ?attempt=<id> d'une tentative du quiz : slides.js le passe (celui de
        l'événement results:card, d'open(), ou à défaut de la page de correction) et ne mélange pas les caches."""
        got = run_node("""
          const urls=[]; const handlers={};
          const node=()=>({replaceChildren(){}, classList:{add(){}}, querySelector(){return null}});
          const CQ={on(ev,f){handlers[ev]=f;}, page:{name:'results', ctx:{attempt_id:'z@20261221-100000'}},
                    h:{el:node, api:async(m,u)=>{urls.push(u); return {available:true,detail:true,decks:[],questions:{}};}},
                    ui:{modal:()=>({dialog:node(), close(){}})}};
          global.window={CQ}; global.document={};
          require('./assets/slides.js');
          (async()=>{
            const q={id:'A1',source_ref:{heading:'x',pages:'p2'}};
            const card={querySelector:()=>null};
            handlers['results:card']({card, q, quiz:{id:'z'}, attempt:{attempt_id:'z@20261221-100000'}});   // événement de la page
            await new Promise(r=>setTimeout(r,5));
            await CQ.slides.load({id:'z'});                                       // sans attempt : celle de CQ.page → même cache
            await CQ.slides.load({id:'z'}, 'z@20261221-110000');                  // une autre tentative : autre requête
            await CQ.slides.load('z', {attempt_id:'other@20261221-100000'});     // tentative d'un AUTRE quiz : ignorée → celle de CQ.page
            const canZ = CQ.slides.canOpen({id:'z'});
            CQ.page={name:'take', ctx:{}};
            await CQ.slides.load('y');                                            // pas de page de correction : aucun ?attempt
            await CQ.slides.load('y', 'z@20261221-100000');                       // id d'un autre quiz : refusé aussi
            console.log(JSON.stringify([urls, canZ, CQ.slides.canOpen('y')]));
          })();""")
        self.assertEqual(got[0], ["/api/quizzes/z/slides?attempt=z%4020261221-100000",
                                  "/api/quizzes/z/slides?attempt=z%4020261221-110000",
                                  "/api/quizzes/y/slides"])
        self.assertEqual(got[1:], [True, True])

    def test_links_of_a_library_without_deck_for_this_lecture_are_inactive_with_the_reason(self):
        """available:false / no_deck : la bibliothèque existe mais pas pour ces semaines : le lien est inactif (tirets, non cliquable) et son
        infobulle dit pourquoi. Sans bibliothèque (no_manifest), erreur réseau ou réponse sans détail (aucune tentative) : le texte
        d'origine reste tel quel. `open({explain: true})` ouvre toujours la fenêtre qui dit pourquoi."""
        got = run_node(FAKE_DOM_JS + """
          (async () => {
            const q = { id: 'A1', source_ref: { heading: 'Five Forces › Buyers', pages: 'p10–13' } };
            const run = async (reply, id) => {
              info = reply;
              const holder = new N('span');
              handlers['results:card']({ card: { querySelector: () => holder }, q, quiz: { id } });
              await tick();
              return { links: holder.querySelectorAll('.sl-link').map((b) => [b.cls.has('sl-off'), b.title, b.tag]), text: holder.text() };
            };
            const out = {};
            out.no_deck = await run({ available: false, detail: true, reason: 'no_deck', message: 'No slides for week 2 of this quiz in the course library.', decks: [], questions: { A1: { decks: [], groups: [], reason: 'no_deck', weeks: [2] } } }, 'a');
            out.invalid = await run({ available: false, detail: true, reason: 'invalid_manifest', message: 'manifest.json is not valid', decks: [], questions: {} }, 'b');
            out.no_manifest = await run({ available: false, detail: true, reason: 'no_manifest', message: 'none', decks: [], questions: {} }, 'c');
            out.error = await run({ available: false, reason: 'error', message: 'boom', decks: [], questions: {} }, 'd');
            out.no_detail = await run({ available: true, detail: false, decks: [{ id: 'a', title: 'A', pages: 5, weeks: [2], page_offset: 0 }], questions: {} }, 'e');
            out.missing = await run({ available: true, detail: true, decks: [{ id: 'a', title: 'A', pages: 5, weeks: [2], page_offset: 0 }],
              questions: { A1: { decks: [], groups: [], reason: 'deck_missing', missing: [{ prefix: null, label: 'p10–13' }] } } }, 'f');
            // la fenêtre ouverte avec explain dit pourquoi
            info = { available: false, detail: true, reason: 'no_deck', message: 'No slides for week 2 of this quiz in the course library.', decks: [], questions: {} };
            const modal = CQ.slides.open({ quiz: { id: 'a' }, question: q, explain: true });
            await tick();
            out.window = ROOT.text();
            console.log(JSON.stringify(out));
          })();""")
        self.assertEqual([b[0] for b in got["no_deck"]["links"]], [True])                    # lien inactif
        self.assertEqual(got["no_deck"]["links"][0][2], "span")                                # pas un <a> : rien à activer
        self.assertIn("slides not available", got["no_deck"]["links"][0][1])
        self.assertIn("No slides for week 2", got["no_deck"]["links"][0][1])                   # la raison du serveur
        self.assertIn("manifest.json is not valid", got["invalid"]["links"][0][1])
        self.assertEqual([b[0] for b in got["invalid"]["links"]], [True])
        self.assertIn("The cited deck (p10–13) is not in this course's slide library.", got["missing"]["links"][0][1])
        for name in ("no_manifest", "error", "no_detail"):
            self.assertEqual(got[name]["links"], [], name)
            self.assertEqual(got[name]["text"], "", name)                                      # texte « Reread » d'origine intact
        self.assertIn("Slides are not available for this lecture.", got["window"])
        self.assertIn("No slides for week 2", got["window"])

    def test_unavailable_text(self):
        got = run_node("""const m=require('./assets/slides.js');
          console.log(JSON.stringify([m.unavailableText(null,null), m.unavailableText({available:false,message:'No slides'},null),
            m.unavailableText({available:true},{decks:[],weeks:[5]}), m.unavailableText({available:true},null),
            m.unavailableText({available:true},{decks:['a'],reason:'out_of_range',dropped:['p40']}),
            m.unavailableText({available:true},{decks:['a']})]))""")
        self.assertEqual(got[1], "No slides")
        self.assertIn("week 5", got[2])
        self.assertIn("no deck", got[3])
        self.assertIn("p40", got[4])
        self.assertIn("no slide pages", got[5])


@unittest.skipUnless(NODE, "node absent : slides.js non testé")
class TestDarkPages(unittest.TestCase):
    def test_decision_is_pure(self):
        got = run_node("""const m=require('./assets/slides.js');
          const prefs=[null,undefined,true,false];
          console.log(JSON.stringify([prefs.map(p=>[true,false].map(os=>m.darkPagesOn(p,os))),
            m.darkPagesOn(), m.darkPagesOn(undefined,true), m.darkPagesOn(0,1), m.darkPagesOn('',true),
            ['1','0',null,undefined,'','x','true',1,true,false].map(m.parseDarkPref), m.DARK_KEY]))""")
        # sans préférence : sombre par défaut, mais seulement quand l'OS est en sombre ; « false » = pages d'origine
        self.assertEqual(got[0], [[True, False], [True, False], [True, False], [False, False]])
        self.assertEqual(got[1:5], [False, True, True, True])
        self.assertEqual(got[5], [True, False, None, None, None, None, None, None, True, False])
        self.assertEqual(got[6], "course-quiz:slides:dark")

    SCENE = FAKE_DOM_JS + """
      info = {available: true, decks: [{id: 'd', title: 'D', kind: 'slides', pages: 37, weeks: [1], page_offset: 0}],
        questions: {A2: {decks: ['d'], ranges: [[5, 7]], groups: [{decks: ['d'], prefix: null, ranges: [[5, 7]]}]}}};
      const q = { id: 'A2', source_ref: { heading: 'H', pages: 'p5–7' } };
      const store = {}; let storeBroken = false, listeners = [];
      const mq = { matches: false, addEventListener: (t, f) => { if (t === 'change') listeners.push(f); }, removeEventListener: (t, f) => { listeners = listeners.filter((g) => g !== f); } };
      const flip = (dark) => { mq.matches = dark; [...listeners].forEach((f) => f({ matches: dark })); };
      const setup = ({ os, saved, matchMedia = true, broken = false }) => {
        mq.matches = os; listeners = []; storeBroken = broken;
        for (const k of Object.keys(store)) delete store[k];
        if (saved !== undefined) store['course-quiz:slides:dark'] = saved;
        window.matchMedia = matchMedia ? (query) => { mq.query = query; return mq; } : undefined;
        window.localStorage = { getItem: (k) => { if (storeBroken) throw new Error('denied'); return k in store ? store[k] : null; },
                                setItem: (k, v) => { if (storeBroken) throw new Error('quota'); store[k] = v; } };
      };
      const view = async (quiz) => {
        const modal = CQ.slides.open({ quiz: { id: quiz }, question: q, explain: true });
        await tick();
        const btn = ROOT.querySelectorAll('.sl-dark-btn').pop();
        return { modal, btn, dark: () => modal.dialog.cls.has('sl-dark'), pressed: () => btn.attrs['aria-pressed'], visible: () => !btn.hidden,
                 click: () => btn.on.click.forEach((f) => f({})) };
      };
    """

    def test_the_button_and_the_class_follow_the_os_the_pref_and_the_clicks(self):
        got = run_node(self.SCENE + """
          (async () => {
            const out = {};
            setup({ os: true });                                                  // OS sombre, rien de mémorisé : pages sombres
            let v = await view('z');
            out.query = mq.query;
            out.initial = [v.dark(), v.visible(), v.pressed(), v.btn.cls.has('sl-dark-btn'), v.btn.tag, v.btn.type, !!v.btn.title, v.btn.text()];
            v.click(); out.off = [v.dark(), v.pressed(), store['course-quiz:slides:dark']];          // pages d'origine, mémorisé
            v.click(); out.on = [v.dark(), v.pressed(), store['course-quiz:slides:dark']];
            v.click(); v.modal.close();                                                               // la fenêtre fermée ne garde pas d'écouteur
            out.listenersAfterClose = listeners.length;
            setup({ os: true, saved: '0' });                                       // choix gardé : pages d'origine à la réouverture
            v = await view('z');
            out.saved = [v.dark(), v.visible(), v.pressed()];
            flip(false); out.osLight = [v.dark(), v.visible(), v.pressed()];       // l'OS passe au clair en direct : bouton caché, pas de filtre
            flip(true); out.osDarkAgain = [v.dark(), v.visible()];                  // et revient : le choix « d'origine » est respecté
            setup({ os: false });                                                  // OS clair : ni filtre ni bouton
            v = await view('z');
            out.light = [v.dark(), v.visible()];
            flip(true); out.lightThenDark = [v.dark(), v.visible(), v.pressed()];   // sombre sans préférence : défaut = sombre
            setup({ os: true, matchMedia: false });                                 // pas de matchMedia : jamais de filtre
            v = await view('z');
            out.noMatchMedia = [v.dark(), v.visible()];
            setup({ os: true, broken: true });                                      // localStorage qui lève : le défaut et le bouton marchent
            v = await view('z');
            out.broken = [v.dark()]; v.click(); out.broken.push(v.dark(), v.pressed());
            delete window.localStorage; setup({ os: true }); delete window.localStorage;   // localStorage absent
            v = await view('z'); out.noStorage = [v.dark()]; v.click(); out.noStorage.push(v.dark());
            console.log(JSON.stringify(out));
          })();""")
        self.assertEqual(got["query"], "(prefers-color-scheme: dark)")
        self.assertEqual(got["initial"], [True, True, "true", True, "button", "button", True, "Dark pages"])
        self.assertEqual(got["off"], [False, "false", "0"])
        self.assertEqual(got["on"], [True, "true", "1"])
        self.assertEqual(got["listenersAfterClose"], 0)
        self.assertEqual(got["saved"], [False, True, "false"])
        self.assertEqual(got["osLight"], [False, False, "false"])
        self.assertEqual(got["osDarkAgain"], [False, True])
        self.assertEqual(got["light"], [False, False])
        self.assertEqual(got["lightThenDark"], [True, True, "true"])
        self.assertEqual(got["noMatchMedia"], [False, False])
        self.assertEqual(got["broken"], [True, False, "false"])
        self.assertEqual(got["noStorage"], [True, False])


class TestDarkPagesCss(unittest.TestCase):
    CSS = (SKILL / "assets" / "slides.css").read_text(encoding="utf-8")

    @staticmethod
    def rules(css):
        """[(sélecteur, déclarations)] des règles à plat ; une règle @media est lue à travers son contenu."""
        return [(" ".join(m.group(1).split()), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
                if not m.group(1).strip().startswith("@keyframes")]

    def test_the_filter_is_set_by_a_class_on_the_pages_only(self):
        with_filter = [(sel, d) for sel, d in self.rules(self.CSS) if re.search(r"(?<![-\w])filter\s*:", d)]
        # deux règles seulement : le filtre sous la classe, et son annulation à l'impression (rules() lit à travers @media)
        self.assertEqual([sel for sel, _ in with_filter], [".slides-modal.sl-dark .sl-page img"] * 2)
        dark = with_filter[0][1]
        self.assertRegex(dark, r"filter:\s*invert\(")
        self.assertIn("hue-rotate(180deg)", dark)
        self.assertIn("drop-shadow(", dark)                                   # l'ombre est dessinée APRÈS l'inversion : elle reste sombre
        self.assertLess(dark.index("invert("), dark.index("drop-shadow("))
        self.assertIn("box-shadow: none", dark)                                # l'ombre d'origine serait inversée en halo clair
        self.assertRegex(with_filter[1][1], r"filter:\s*none")
        self.assertNotIn("prefers-color-scheme", self.CSS)                     # une classe, pas un @media : le bouton peut l'annuler
        for sel, _ in self.rules(self.CSS):
            if re.search(r"\.sl-dark(?![-\w])", sel):                          # la classe de la fenêtre (pas .sl-dark-btn / .sl-dark-ic)
                self.assertTrue(sel.endswith(".sl-page img"), sel)             # ni .sl-ph (chargement) ni .sl-err (erreur) ni le cadre

    def test_nothing_is_inverted_in_print(self):
        self.assertRegex(self.CSS, r"@media print\s*\{\s*\.slides-modal\.sl-dark \.sl-page img\s*\{[^}]*filter:\s*none")
        self.assertGreater(self.CSS.rindex("@media print"), self.CSS.index(".slides-modal.sl-dark .sl-page img {"))

    def test_the_dark_button_is_in_the_tool_row_and_keeps_its_icon_inline(self):
        js = (SKILL / "assets" / "slides.js").read_text(encoding="utf-8")
        self.assertIn("sl-dark-btn", js)
        self.assertRegex(js, r'class: "sl-row" \}, tabBar, el\("span", \{ class: "grow" \}\), darkBtn')   # ligne d'outils : onglets, zoom
        self.assertIn('"aria-pressed"', js)
        self.assertIn("Dark pages", js)
        self.assertIn("course-quiz:slides:dark", js)
        self.assertIn(".sl-dark-btn[aria-pressed=\"true\"]", self.CSS)


class TestSourceLinkCss(unittest.TestCase):
    CSS = TestDarkPagesCss.CSS
    JS = (SKILL / "assets" / "slides.js").read_text(encoding="utf-8")

    def test_no_chip_is_left(self):
        self.assertNotIn("sl-chip", self.CSS)
        self.assertNotIn("sl-chip", self.JS)
        self.assertNotIn(".sl-ic", self.CSS)
        self.assertNotIn(".sl-sep", self.CSS)

    def test_a_link_looks_like_the_theme_link_because_it_adds_no_colour_nor_underline(self):
        """`.src a` (style.css) donne au lien « Theme » sa couleur, son soulignement et son survol : le lien de slides est un <a> dans
        `.src` et ne redéfinit rien de cela (seul l'état inactif, en tirets, a son propre style)."""
        rules = dict(TestDarkPagesCss.rules(self.CSS))
        for sel in (".sl-link", ".sl-link:focus-visible", ".src .reread"):
            decl = rules[sel]
            for prop in ("color", "text-decoration", "font", "border", "background", "padding"):
                self.assertNotRegex(decl, rf"(?<![-\w]){prop}\s*:", f"{sel} {prop}")
        self.assertIn("underline dashed", rules[".sl-link.sl-off"])
        self.assertIn("cursor: default", rules[".sl-link.sl-off"])
        self.assertIn('el("a", { class: "sl-link", role: "button", tabindex: "0"', self.JS)
        style = (SKILL / "assets" / "style.css").read_text(encoding="utf-8")
        self.assertRegex(style, r"\.src a \{[^}]*text-decoration: underline")                     # la règle que le lien hérite

    def test_the_old_flex_row_of_chips_is_gone(self):
        """`display: inline-flex` sur `.reread` retirait/espaçait les « ; » entre les liens : le texte coule maintenant et peut passer à la ligne."""
        decl = dict(TestDarkPagesCss.rules(self.CSS))[".src .reread"]
        self.assertNotIn("flex", decl)


class TestStaticWiring(unittest.TestCase):
    def test_result_card_keeps_a_text_fallback_hook(self):
        app = (SKILL / "assets" / "app.js").read_text(encoding="utf-8")
        self.assertIn('class: "reread"', app)
        self.assertIn("Reread:", app)

    def test_module_files_are_served_and_referenced(self):
        html = (SKILL / "assets" / "app.html").read_text(encoding="utf-8")
        self.assertIn("/assets/slides.js", html)
        self.assertIn("/assets/slides.css", html)
        self.assertRegex("slides.js", serve.ASSET_NAME.pattern)

    def test_route_prefix_is_declared_for_the_broken_module_guard(self):
        self.assertEqual(serve.API_MODULE_ROUTES["slides"], ("quizzes", "*", "slides"))
        self.assertTrue(sl.matches("GET", ["quizzes", "x", "slides"]))
        self.assertTrue(sl.matches("GET", ["quizzes", "x", "slides", "d.pdf"]))
        self.assertFalse(sl.matches("POST", ["quizzes", "x", "slides"]))
        self.assertFalse(sl.matches("GET", ["quizzes", "x"]))
        self.assertFalse(sl.matches("GET", ["courses", "x", "slides"]))
        for parts in (["quizzes", "x", "slides"], ["quizzes", "x", "slides", "d.pdf"]):
            self.assertTrue(serve.route_claimed("slides", parts))


if __name__ == "__main__":
    unittest.main()
