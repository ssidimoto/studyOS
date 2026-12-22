#!/usr/bin/env python3
"""Vérifie une note Obsidian générée : embeds, math, titres, placeholders, callouts.

Usage: check.py <note.md> [--vault <dossier>]
Sort en code 1 si des erreurs sont trouvées (les avertissements n'échouent pas).
"""
import argparse
import re
import sys
from pathlib import Path

EMBED = re.compile(r"!\[\[([^\]|#]+?)(?:\|[^\]]*)?\]\]")
LINK = re.compile(r"(?<!!)\[\[([^\]|#]+?)(?:\|[^\]]*)?\]\]")
PLACEHOLDER = re.compile(r"\b(TODO|TBD|FIXME|XXX|lorem ipsum|à compléter)\b", re.IGNORECASE)
SKIP_DIRS = {".obsidian", ".git", ".trash", "node_modules"}
CALLOUT = re.compile(r"^>\s*\[!([\w-]+)\][+-]?\s*(.*)$")


def find_vault(start: Path):
    """Vault le plus externe contenant la note : les pièces jointes vivent à la racine,
    et un sous-dossier peut lui-même contenir un .obsidian (vault imbriqué)."""
    found = None
    for parent in [start.resolve()] + list(start.resolve().parents):
        if (parent / ".obsidian").is_dir():
            found = parent
    return found


def vault_files(vault: Path):
    names, stems = set(), set()
    for path in vault.rglob("*"):
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(vault).parts):
            continue
        names.add(path.name)
        if path.suffix == ".md":
            stems.add(path.stem)
    return names, stems


def callout_blocks(lines):
    """Callouts hors blocs de code : liste de (début, fin, type, titre), indices 0-based."""
    blocks, fenced, i = [], False, 0
    while i < len(lines):
        if lines[i].lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else CALLOUT.match(lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and lines[j].startswith(">") and not CALLOUT.match(lines[j]):
            j += 1
        blocks.append((i, j - 1, m.group(1).lower(), m.group(2).strip()))
        i = j
    return blocks


def is_intuition(block):
    return block[2] == "example" and block[3].lower().startswith("intuition")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("note", type=Path)
    ap.add_argument("--vault", type=Path, help="racine du vault (déduite sinon)")
    args = ap.parse_args()

    if not args.note.is_file():
        sys.exit(f"Note introuvable: {args.note}")

    text = args.note.read_text(encoding="utf-8")
    lines = text.splitlines()
    errors, warnings = [], []

    vault = args.vault or find_vault(args.note.parent)
    if vault:
        names, stems = vault_files(vault)
        for i, line in enumerate(lines, 1):
            for target in EMBED.findall(line):
                if target.strip() not in names and Path(target.strip()).name not in names:
                    errors.append(f"l.{i}: embed introuvable dans le vault : ![[{target}]]")
            for target in LINK.findall(line):
                target = target.strip()
                if target not in stems and Path(target).stem not in stems:
                    warnings.append(f"l.{i}: lien vers une note inexistante : [[{target}]]")
    else:
        warnings.append("Vault non trouvé (.obsidian absent des dossiers parents) : embeds non vérifiés.")

    # --- math ---
    if text.count("$$") % 2:
        errors.append("Nombre impair de délimiteurs $$ : un bloc math n'est pas fermé.")
    for i, line in enumerate(lines, 1):
        if r"\(" in line or r"\[" in line:
            errors.append(rf"l.{i}: délimiteur LaTeX non supporté par Obsidian (\( ou \[)")
        if line.strip().startswith("$$") and line.strip() not in ("$$",) and not line.strip().endswith("$$"):
            warnings.append(f"l.{i}: $$ doit être seul sur sa ligne pour un rendu fiable.")
        inline = re.sub(r"\$\$.*?\$\$", "", line)
        inline = re.sub(r"\\\$", "", inline)
        if inline.count("$") % 2 and "$$" not in line:
            warnings.append(f"l.{i}: nombre impair de $ (math inline non fermé, ou montant en dollars).")

    # --- structure ---
    weeks, seen_h2 = [], False
    for i, line in enumerate(lines, 1):
        if line.startswith("#### "):
            warnings.append(f"l.{i}: titre de niveau 4 (préférer ### au maximum).")
        if line.startswith("# "):
            seen_h2 = False
            m = re.match(r"#\s+(?:Week|Semaine|Séance)\s+(\d+)", line, re.IGNORECASE)
            if m:
                weeks.append((int(m.group(1)), i))
        elif line.startswith("## "):
            seen_h2 = True
        elif line.startswith("### ") and not seen_h2:
            warnings.append(f"l.{i}: ### sans ## parent au-dessus.")
    numbers = [n for n, _ in weeks]
    for n in sorted(set(numbers)):
        if numbers.count(n) > 1:
            errors.append(f"Section 'Week {n}' présente {numbers.count(n)} fois.")

    # --- callouts ---
    blocks = callout_blocks(lines)
    for prev, cur in zip(blocks, blocks[1:]):
        if all(not line.strip() for line in lines[prev[1] + 1:cur[0]]):
            warnings.append(f"l.{cur[0] + 1}: deux callouts consécutifs (l.{prev[0] + 1} et l.{cur[0] + 1}).")
    intuitions = [b for b in blocks if is_intuition(b)]
    for start, end, _, _ in intuitions:
        if any("==" in line for line in lines[start:end + 1]):
            warnings.append(f"l.{start + 1}: surlignage dans un callout Intuition (réservé au contenu du cours).")

    for i, line in enumerate(lines, 1):
        if PLACEHOLDER.search(line):
            errors.append(f"l.{i}: placeholder laissé dans la note : {line.strip()[:60]}")

    for label, items in (("ERREUR", errors), ("ATTENTION", warnings)):
        for item in items:
            print(f"{label}: {item}")

    weeks_desc = ", ".join(f"Week {n}" for n, _ in weeks) or "aucune"
    print(f"\n{args.note.name} : {len(lines)} lignes, sections = {weeks_desc}, "
          f"{len(EMBED.findall(text))} figure(s), {len(intuitions)} bloc(s) Intuition, "
          f"{len(errors)} erreur(s), {len(warnings)} avertissement(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
