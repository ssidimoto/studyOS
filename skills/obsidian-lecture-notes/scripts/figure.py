#!/usr/bin/env python3
"""Extrait une figure d'une page de PDF vers un PNG (pour embed Obsidian).

Exemples :
  figure.py cours.pdf --page 17 --trim --out ~/vault/attachments/Micro/Micro-W1-p17.png
  figure.py cours.pdf --page 12 --crop bottom --out .../fig.png
  figure.py cours.pdf --page 12 --crop 0.05,0.30,0.95,0.80 --out .../fig.png
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops

PRESETS = {
    "top": (0.0, 0.0, 1.0, 0.5),
    "bottom": (0.0, 0.5, 1.0, 1.0),
    "left": (0.0, 0.0, 0.5, 1.0),
    "right": (0.5, 0.0, 1.0, 1.0),
    "tl": (0.0, 0.0, 0.5, 0.5),
    "tr": (0.5, 0.0, 1.0, 0.5),
    "bl": (0.0, 0.5, 0.5, 1.0),
    "br": (0.5, 0.5, 1.0, 1.0),
    "center": (0.15, 0.15, 0.85, 0.85),
}


def parse_crop(value):
    if value in PRESETS:
        return PRESETS[value]
    try:
        box = tuple(float(v) for v in value.split(","))
    except ValueError:
        box = ()
    if len(box) != 4 or not all(0.0 <= v <= 1.0 for v in box) or box[0] >= box[2] or box[1] >= box[3]:
        sys.exit(
            f"--crop invalide: {value!r} (attendu: {'|'.join(PRESETS)} ou x0,y0,x1,y1 en fractions 0-1)"
        )
    return box


def render(pdf, page, dpi, workdir):
    prefix = Path(workdir) / "page"
    subprocess.run(
        ["pdftoppm", "-png", "-r", str(dpi), "-f", str(page), "-l", str(page), str(pdf), str(prefix)],
        check=True,
        capture_output=True,
    )
    rendered = sorted(Path(workdir).glob("page*.png"))
    if not rendered:
        sys.exit(f"pdftoppm n'a produit aucune image pour la page {page}")
    return rendered[0]


def trim(img, tolerance=8, margin=12):
    """Supprime les marges uniformes autour du contenu."""
    rgb = img.convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
    diff = ImageChops.difference(rgb, background).convert("L").point(lambda p: 255 if p > tolerance else 0)
    box = diff.getbbox()
    if not box:
        return img
    x0, y0, x1, y1 = box
    return img.crop(
        (
            max(0, x0 - margin),
            max(0, y0 - margin),
            min(img.width, x1 + margin),
            min(img.height, y1 + margin),
        )
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--page", type=int, required=True, help="numéro de page (1-indexé)")
    ap.add_argument("--out", type=Path, required=True, help="chemin du PNG de sortie")
    ap.add_argument("--crop", help=f"{'|'.join(PRESETS)} ou x0,y0,x1,y1 (fractions de page)")
    ap.add_argument("--trim", action="store_true", help="détoure les marges uniformes")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--max-width", type=int, default=1600, help="largeur max du PNG (0 = pas de limite)")
    args = ap.parse_args()

    if not args.pdf.is_file():
        sys.exit(f"PDF introuvable: {args.pdf}")
    if not shutil.which("pdftoppm"):
        sys.exit("pdftoppm manquant (paquet poppler-utils)")

    with tempfile.TemporaryDirectory() as workdir:
        img = Image.open(render(args.pdf, args.page, args.dpi, workdir)).convert("RGB")

        if args.crop:
            x0, y0, x1, y1 = parse_crop(args.crop)
            img = img.crop(
                (int(x0 * img.width), int(y0 * img.height), int(x1 * img.width), int(y1 * img.height))
            )
        if args.trim:
            img = trim(img)
        if args.max_width and img.width > args.max_width:
            ratio = args.max_width / img.width
            img = img.resize((args.max_width, max(1, round(img.height * ratio))), Image.LANCZOS)

        args.out.parent.mkdir(parents=True, exist_ok=True)
        img.save(args.out, optimize=True)

    size_kb = args.out.stat().st_size / 1024
    print(f"{args.out}  ({img.width}x{img.height}px, {size_kb:.0f} KB)")
    print(f"embed : ![[{args.out.name}|550]]")


if __name__ == "__main__":
    main()
