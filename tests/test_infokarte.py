"""Infokarte: Auswahl von Kernzahl/Satz ohne KI, Bild und Einbau in die Seite."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import infokarte  # noqa: E402
from build_site import kopf_meta, render, render_seite  # noqa: E402


def test_zahl_aus_titel_mit_passendem_satz():
    k = infokarte.inhalt({}, "20 Kilo für Paketboten",
                         ["Seit 2020 gilt das Gesetz. ver.di will 20 Kilo als Grenze."])
    assert k == {"gross": "20 Kilo", "klein": "ver.di will 20 Kilo als Grenze.", "zahl": True}


def test_zahl_aus_text_wenn_titel_ohne():
    k = infokarte.inhalt({}, "Mieten steigen", ["Die Mieten steigen um 4,3 % im Jahr. Mehr nicht."])
    assert k["zahl"] and k["gross"] == "4,3 %"
    assert k["klein"] == "Die Mieten steigen um 4,3 % im Jahr."


def test_ohne_zahl_schlagzeile():
    k = infokarte.inhalt({}, "Pflege am Limit", ["Ab dem 1. Mai fehlt Personal. Zweiter Satz."])
    assert k == {"gross": "Pflege am Limit", "klein": "Ab dem 1. Mai fehlt Personal.", "zahl": False}


def test_saetze_ordinal_und_abkuerzung():
    assert infokarte.saetze("Nach Abs. 2 gilt ab dem 1. Mai mehr. Gut so!") == [
        "Nach Abs. 2 gilt ab dem 1. Mai mehr.", "Gut so!"]


def test_fehlende_glyphen_ersetzt():
    k = infokarte.inhalt({}, "Amazon‑Streik", ["Ein Satz."])
    assert "‑" not in k["gross"]


def test_bild(tmp_path):
    from PIL import Image
    karte = {"gross": "786 Millionen", "klein": "Ein sehr langer Satz " * 20, "zahl": True}
    f = infokarte.zeichnen(karte, "Kohle", "10. Dezember 2026", tmp_path / "k.png")
    assert Image.open(f).size == (1200, 630)


def test_kopfbild_statt_typo_und_og_image():
    karte = {"gross": "<b>5 Euro</b>", "klein": "x", "zahl": True, "datei": "s/infokarte.png"}
    for html in (render_seite({"datum": "2026-12-10"}, "Titel\n\nText.", karte),
                 render({"datum": "2026-12-10"}, "Titel\n\nText.", link="s/", karte=karte)):
        assert '<img src="s/infokarte.png"' in html and 'alt="&lt;b&gt;5 Euro' in html
        assert "<span style=" not in html   # kein Typo-Block
    assert "<span style=" in render({"datum": "2026-12-10"}, "Titel\n\nText.")   # ohne Karte wie bisher
    meta = kopf_meta("https://x.org/", "d", [], {"titel": "T", "url": "u", "zeit": "z", "ressort": "r",
                                                  "bild": "https://x.org/s/infokarte.png", "bild_alt": "a"})
    assert 'og:image" content="https://x.org/s/infokarte.png"' in meta
    alt = kopf_meta("https://x.org/", "d", [], {"titel": "T", "url": "u", "zeit": "z", "ressort": "r"})
    assert 'og:image" content="https://x.org/og.png"' in alt


def test_bild_quadrat(tmp_path):
    from PIL import Image
    karte = {"gross": "Eine sehr lange Schlagzeile " * 4, "klein": "Satz. " * 30, "zahl": False}
    f = infokarte.zeichnen(karte, "", "", tmp_path / "q.png", quadrat=True)
    assert Image.open(f).size == (infokarte.QUADRAT, infokarte.QUADRAT + infokarte.FUSS)


def test_startseite_quadrat_artikelseite_quer():
    karte = {"gross": "5 Euro", "klein": "x", "zahl": True, "datei": "s/infokarte.png",
             "quadrat": "s/infokarte-quadrat.png"}
    start = render({"datum": "2026-12-10"}, "Titel\n\nText.", link="s/", karte=karte)
    seite = render_seite({"datum": "2026-12-10"}, "Titel\n\nText.", karte)
    assert 'class="typo bild quadrat' in start and 'src="s/infokarte-quadrat.png"' in start
    assert 'src="s/infokarte.png"' in seite and "quadrat" not in seite
    assert 'class="typo bild quer' in seite
