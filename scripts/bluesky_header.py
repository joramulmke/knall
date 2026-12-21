"""
bluesky_header.py — Zeichnet das Bluesky-Profilbanner (3000×1000, 3:1):
links groß KNALL, rechts untereinander „Das / linke / Boulevard“.
Farben und Schriften wie die Seite. Einmalig von Hand ausführen und das
Bild in der Bluesky-App als Banner hochladen:

  python3 scripts/bluesky_header.py [ziel.png]   (Standard: assets/bluesky-header.png)
"""
import pathlib
import sys

from PIL import Image, ImageDraw

import infokarte

B, H = 3000, 1000
RAND = 170
ABSTAND = 120          # zwischen KNALL und der Unterzeile


def zeichnen(ziel):
    img = Image.new("RGB", (B, H), infokarte.LILA)
    d = ImageDraw.Draw(img)
    # Schwarzer Balken unten wie die Ressort-Leiste der Seite
    d.rectangle([0, H - 70, B, H], fill="#111111")
    logo = infokarte._font("anton-latin.woff2", 640)
    unter = infokarte._font("sourcesans3-latin.woff2", 190, 900)
    worte = ["DAS", "LINKE", "BOULEVARD"]
    breite_logo = d.textlength("KNALL", font=logo)
    breite_unter = max(d.textlength(w, font=unter) for w in worte)
    # Beides zusammen mittig, optisch etwas nach oben (Balken unten)
    x0 = (B - (breite_logo + ABSTAND + breite_unter)) / 2
    mitte = (H - 70) / 2
    d.text((x0, mitte), "KNALL", font=logo, fill=infokarte.GELB, anchor="lm")
    zeile = unter.size * 0.98
    y = mitte - zeile
    for w in worte:
        d.text((x0 + breite_logo + ABSTAND, y), w, font=unter, fill=infokarte.WEISS, anchor="lm")
        y += zeile
    ziel.parent.mkdir(parents=True, exist_ok=True)
    img.save(ziel, optimize=True)
    return ziel


if __name__ == "__main__":
    root = pathlib.Path(__file__).resolve().parent.parent
    ziel = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else root / "assets" / "bluesky-header.png"
    print(zeichnen(ziel), ziel.stat().st_size // 1024, "KB")
