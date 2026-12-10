"""
infokarte.py — Infokarte je Artikel (1200×630 PNG): Linkvorschau (og:image),
Bild zum Teilen und Kasten auf der Artikelseite.

Ohne KI: Die Karte nutzt nur Text, der schon alle Prüfungen bestanden hat.
- Kernzahl: erste Zahl mit Einheit ("20 Kilogramm", "4,3 %") aus dem Titel,
  sonst aus dem Text; darunter der Satz, aus dem sie stammt.
- Ohne Zahl: Schlagzeile groß, darunter der erste Satz.

Jeder veröffentlichte Artikel bekommt eine Karte (auch der Altbestand). Sie
entsteht wie die Artikelseiten bei jedem Build frisch und liegt nicht im Git.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
FONTS = ROOT / "site" / "fonts"
DATEI = "infokarte.png"              # 1200×630 mit Fußleiste: Artikelseite, og:image
DATEI_QUADRAT = "infokarte-quadrat.png"   # 1080×(1080+Fuß): Startseite (ohne Fuß), og:image
BREITE, HOEHE = 1200, 630
FUSS = 84
QUADRAT = 1080
RAND = 64
LILA, LILA_DUNKEL, GELB, WEISS = "#6d4aff", "#3e1fc2", "#ffe14d", "#ffffff"
SATZ_RX = re.compile(r"([.!?])\s+(?=[A-Za-zÄÖÜäöü0-9„\"])")
# Punkt nach Zahl ("zum 1. Januar") oder Abkürzung beendet keinen Satz
ABKUERZUNGEN = {"abs", "nr", "art", "bzw", "ca", "dr", "prof", "z", "b", "u", "a", "d", "h",
                "vgl", "evtl", "inkl", "bspw", "st", "mio", "mrd", "tsd", "jan", "feb", "okt",
                "nov", "dez", "sept", "aug"}
# Zeichen, die in den Web-Schriften (latin-Teilmenge) fehlen
ERSATZ = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-",
                        "\u00ad": None, "\u200b": None})


def saetze(text):
    text = str(text or "").translate(ERSATZ)
    out, start = [], 0
    for m in SATZ_RX.finditer(text):
        vorher = text[start:m.start()].rsplit(None, 1)
        wort = vorher[-1].lower().strip("(„\"") if vorher else ""
        if m.group(1) == "." and (wort.isdigit() or wort in ABKUERZUNGEN):
            continue
        out.append(text[start:m.end(1)].strip())
        start = m.end()
    out.append(text[start:].strip())
    return [s for s in out if s]


def kernzahl(titel, absaetze):
    """→ (zahl, satz) oder None. Zahl aus dem Titel bevorzugt; der Satz ist
    der erste Textsatz mit genau dieser Zahl (sonst der mit irgendeiner)."""
    from build_site import ZAHL_EINHEIT_RX
    alle = [s for a in absaetze for s in saetze(a)]

    def form(m):
        zahl, einheit = m.group(1), m.group(2)
        return f"{zahl} %" if einheit in ("%", "Prozent") else f"{zahl} {einheit}"

    m = ZAHL_EINHEIT_RX.search(str(titel or ""))
    if m:
        satz = next((s for s in alle
                     if any(t.group(1) == m.group(1) for t in ZAHL_EINHEIT_RX.finditer(s))), "")
        return form(m), satz or (alle[0] if alle else "")
    for s in alle:
        m = ZAHL_EINHEIT_RX.search(s)
        if m:
            return form(m), s
    return None


def inhalt(meta, titel, absaetze):
    """→ dict(gross, klein, zahl: bool) — was auf der Karte steht."""
    titel = str(titel or "").translate(ERSATZ)
    k = kernzahl(titel, absaetze)
    if k:
        return {"gross": k[0], "klein": k[1], "zahl": True}
    erster = (saetze(absaetze[0]) if absaetze else [""])[0]
    return {"gross": titel, "klein": erster, "zahl": False}


def alt_text(karte):
    return f"{karte['gross']}: {karte['klein']}" if karte["zahl"] else karte["gross"]


# --- Zeichnen ----------------------------------------------------------------
def _font(name, groesse, gewicht=None):
    from PIL import ImageFont
    f = ImageFont.truetype(str(FONTS / name), groesse)
    if gewicht:
        try:
            f.set_variation_by_axes([gewicht])
        except (OSError, AttributeError):
            pass
    return f


def _umbrechen(draw, text, font, breite):
    zeilen, zeile = [], ""
    for wort in text.split():
        probe = f"{zeile} {wort}".strip()
        if draw.textlength(probe, font=font) <= breite or not zeile:
            zeile = probe
        else:
            zeilen.append(zeile)
            zeile = wort
    if zeile:
        zeilen.append(zeile)
    return zeilen


def _einpassen(draw, text, name, groessen, breite, max_zeilen, gewicht=None):
    """Größte Schrift, bei der der Text in max_zeilen passt; sonst kürzen."""
    for g in groessen:
        f = _font(name, g, gewicht)
        zeilen = _umbrechen(draw, text, f, breite)
        if len(zeilen) <= max_zeilen and all(draw.textlength(z, font=f) <= breite for z in zeilen):
            return f, zeilen
    zeilen = zeilen[:max_zeilen]
    letzte = zeilen[-1]
    while letzte and draw.textlength(letzte + " …", font=f) > breite:
        letzte = letzte.rsplit(" ", 1)[0] if " " in letzte else letzte[:-1]
    zeilen[-1] = letzte.rstrip(",;:–-") + " …"
    return f, zeilen


def _block(zeilen, font, abstand):
    """Höhe eines Zeilenblocks (Zeilenabstand × Zeilen, letzte nur Versal-/Ziffernhöhe)."""
    return font.size * abstand * (len(zeilen) - 1) + font.getbbox("ÄHg0")[3]


def _zeilen(draw, xy, zeilen, font, farbe, abstand):
    x, y = xy
    for z in zeilen:
        draw.text((x, y), z, font=font, fill=farbe)
        y += font.size * abstand
    return y


def zeichnen(karte, ressort, datum, ziel, quadrat=False):
    """Immer mit Fußleiste (KNALL · Ressort · Datum) unten.
    quadrat=False: 1200×630; quadrat=True: 1080×1080 Inhalt + Fußleiste
    (1080×1164) — die Startseite schneidet die Fußleiste ab → 1:1."""
    from PIL import Image, ImageDraw
    b, h = (QUADRAT, QUADRAT + FUSS) if quadrat else (BREITE, HOEHE)
    img = Image.new("RGB", (b, h), LILA)
    d = ImageDraw.Draw(img)
    breite = b - 2 * RAND
    fuss = FUSS
    if fuss:
        d.rectangle([0, h - fuss, b, h], fill=LILA_DUNKEL)
        logo = _font("anton-latin.woff2", 46)
        d.text((RAND, h - fuss / 2), "KNALL", font=logo, fill=GELB, anchor="lm")
        info = _font("sourcesans3-latin.woff2", 26, 700)
        d.text((b - RAND, h - fuss / 2), f"{ressort.upper()} · {datum}",
               font=info, fill=WEISS, anchor="rm")
    # Inhalt: groß (gelb) + klein (weiß), als Block vertikal zentriert
    flaeche = h - fuss - 2 * RAND
    if karte["zahl"]:
        groessen, text, max_gross = range(400 if quadrat else 200, 80, -10), karte["gross"], 1
        a_gross, max_klein, luecke = 1.05, 6 if quadrat else 3, 48 if quadrat else 36
    else:
        groessen = range(120, 44, -4) if quadrat else range(88, 44, -4)
        text, max_gross = karte["gross"].upper(), 6 if quadrat else 3
        a_gross, max_klein, luecke = 1.12, 4 if quadrat else 2, 28
    klein, h_klein = None, 0
    if karte["klein"]:
        klein = _einpassen(d, karte["klein"], "sourcesans3-latin.woff2",
                           range(58 if quadrat else 40, 25, -2),
                           breite, max_klein, 600)
        h_klein = luecke + _block(klein[1], klein[0], 1.25)
    # größte Schrift, bei der groß + klein zusammen passen; sonst ohne klein
    for g in groessen:
        gross = _einpassen(d, text, "anton-latin.woff2", [g], breite, max_gross)
        h_gross = _block(gross[1], gross[0], a_gross)
        if not gross[1][-1].endswith(" …") and h_gross + h_klein <= flaeche:
            break
    else:
        gross = _einpassen(d, text, "anton-latin.woff2", groessen, breite, max_gross)
        h_gross = _block(gross[1], gross[0], a_gross)
        klein, h_klein = None, 0
    y = RAND + max(0, (flaeche - h_gross - h_klein) / 2)
    _zeilen(d, (RAND, y), gross[1], gross[0], GELB, a_gross)
    if klein:
        _zeilen(d, (RAND, y + h_gross + luecke), klein[1], klein[0], WEISS, 1.25)
    ziel = pathlib.Path(ziel)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    img.save(ziel, "PNG", optimize=True)
    return ziel
