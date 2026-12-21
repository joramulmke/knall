"""
video.py — Hochkant-Video (1080×1920, 9:16) zum Top-Artikel des Tages.

Ablauf: Text → Sätze (Überschrift zuerst) → je Satz eine Folie (Pillow) und
eine Tonspur (Piper, Stimme thorsten-medium); das gerade gesprochene Wort ist
markiert (Zeit je Wort aus der Zahl seiner Laute geschätzt). FFmpeg setzt alles
mit Überblendungen zusammen; am Ende eine Outro-Folie mit Link und Quellen.
Unten steht dauerhaft „KI-generiert · Quelle: …“.

Ohne KI: Es wird nur Text vorgelesen, der schon alle Prüfungen bestanden hat.
Top-Artikel = höchster `score` unter den Artikeln des Tages (bei Gleichstand
der erste). Fehlen Piper oder FFmpeg, wird ohne Fehler übersprungen.

Aufruf:  python scripts/video.py [--slug SLUG] [--ziel ORDNER]
Ergebnis: <ziel>/<datum>-<slug>.mp4 und .txt (Beschreibung für Uploads).
"""
import argparse
import array
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import wave

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from infokarte import (ERSATZ, GELB, LILA, LILA_DUNKEL, WEISS, _block,  # noqa: E402
                       _einpassen, _font, _zeilen, saetze)

BREITE, HOEHE, FPS = 1080, 1920, 30
RAND = 90
KOPF, FUSS = 230, 110            # Kopfleiste (KNALL, Ressort), Fußzeile (KI-Hinweis)
FUSS_FARBE = "#b3a1ff"           # KI-Hinweis: dezent, kaum heller als der Grund
OBEN, UNTEN = 320, 1560          # Textfläche
SCHWELLE = 500                   # ab dieser Lautstärke (16 bit) gilt ein Ton als Sprache
PAUSE = 0.35                     # Sekunden Stille nach jedem Satz
UEBERGANG = 0.3                  # Überblendung zwischen Folien
OUTRO_SEK = 3.5
OUTRO_TEXT = "Alle Quellen und mehr findest du bei Knall."
STIMME = "de_DE-thorsten-medium"
STIMME_URL = ("https://huggingface.co/rhasspy/piper-voices/resolve/main/"
              "de/de_DE/thorsten/medium/" + STIMME)
STIMMEN_ORDNER = pathlib.Path(os.environ.get("KNALL_PIPER_DIR")
                              or pathlib.Path.home() / ".cache" / "knall-piper")
ANTON, SANS = "anton-latin.woff2", "sourcesans3-latin.woff2"


# --- Auswahl -----------------------------------------------------------------
def top_artikel(artikel, tag):
    """artikel: [(stem, meta, body)] → bester Artikel des Tages oder None."""
    heute = [a for a in artikel if str(a[1].get("datum")) == tag]
    if not heute:
        return None
    return max(heute, key=lambda a: float(a[1].get("score") or 0))  # max → erster bei Gleichstand


def folien(titel, absaetze):
    """→ [(art, text)]: Überschrift, dann ein Satz pro Folie."""
    titel = str(titel or "").translate(ERSATZ).strip()
    out = [("titel", titel)] if titel else []
    out += [("satz", s) for a in absaetze for s in saetze(a)]
    return out


def quellen_namen(meta):
    namen = []
    for q in meta.get("quellen") or []:
        n = str((q or {}).get("medium") or "").strip() if isinstance(q, dict) else ""
        if n and n not in namen:
            namen.append(n)
    return namen


def sprechtext(text):
    """Was Piper vorliest: ohne Zeichen, die es buchstabieren würde."""
    t = str(text).translate(ERSATZ)
    for a, b in (("„", ""), ("“", ""), ("”", ""), ("‚", ""), ("‘", ""), ("’", "'"),
                 ("–", ","), ("—", ","), ("/", " "), ("&", " und ")):
        t = t.replace(a, b)
    return " ".join(t.split())


def beschreibung(titel, meta, base):
    url = f"{base}{meta.get('slug', '')}/"
    from build_site import ressort_name
    ressort = "".join(w for w in ressort_name(meta.get("ressort")).title().split() if w.isalnum())
    hashtags = " ".join(t for t in ("#Knall", "#News", f"#{ressort}" if ressort else "") if t)
    quellen = ", ".join(quellen_namen(meta)) or "siehe Artikel"
    return (f"{titel}\n\nGanzer Artikel: {url}\nQuellen: {quellen}\n\n"
            f"KI-generiert und maschinell geprüft. So arbeitet Knall: {base}ueber/\n\n"
            f"{hashtags}\n")


# --- Folien zeichnen ---------------------------------------------------------
def _rahmen(ressort, hinweis):
    """Kopf (KNALL, Ressort) und Fuß (KI-Hinweis mit Quelle)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (BREITE, HOEHE), LILA)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, BREITE, KOPF], fill=LILA_DUNKEL)
    d.text((RAND, KOPF / 2 + 15), "KNALL", font=_font(ANTON, 96), fill=GELB, anchor="lm")
    d.text((BREITE - RAND, KOPF / 2 + 15), str(ressort or "").upper(), font=_font(SANS, 40, 800),
           fill=WEISS, anchor="rm")
    # Fuß unauffällig: keine eigene Fläche, Schrift nur etwas heller als der Grund
    f, zeilen = _einpassen(d, hinweis, SANS, range(28, 20, -2), BREITE - 2 * RAND, 1, 600)
    d.text((BREITE / 2, HOEHE - FUSS / 2), zeilen[0], font=f, fill=FUSS_FARBE, anchor="mm")
    return img, d


def folie_zeichnen(art, text, ressort, hinweis, nr, gesamt, ziel, aktiv=None):
    """aktiv: Index des gerade gesprochenen Worts (text.split()) → markiert."""
    img, d = _rahmen(ressort, hinweis)
    breite, flaeche = BREITE - 2 * RAND, UNTEN - OBEN
    if art == "titel":
        f, zeilen = _einpassen(d, text.upper(), ANTON, range(150, 60, -6), breite, 7)
        farbe, abstand, mark_farbe = GELB, 1.12, WEISS
    else:
        f, zeilen = _einpassen(d, text, SANS, range(84, 40, -2), breite, 11, 800)
        farbe, abstand, mark_farbe = WEISS, 1.22, GELB
    h = _block(zeilen, f, abstand)
    y = OBEN + max(0, (flaeche - h) / 2)
    k = 0
    for zeile in zeilen:
        x = RAND
        for wort in zeile.split(" "):
            if k == aktiv:
                b = d.textbbox((x, y), wort, font=f)
                px, py = f.size * 0.07, f.size * 0.12
                d.rounded_rectangle([b[0] - px, b[1] - py, b[2] + px, b[3] + py],
                                    radius=py, fill=mark_farbe)
                d.text((x, y), wort, font=f, fill=LILA_DUNKEL)
            else:
                d.text((x, y), wort, font=f, fill=farbe)
            x += d.textlength(wort + " ", font=f)
            k += 1
        y += f.size * abstand
    # Fortschritt: gelber Balken unter dem Kopf
    d.rectangle([0, KOPF, int(BREITE * nr / gesamt), KOPF + 12], fill=GELB)
    img.save(ziel, "PNG")


def outro_zeichnen(ressort, hinweis, adresse, quellen, ziel):
    img, d = _rahmen(ressort, hinweis)
    breite = BREITE - 2 * RAND
    y = OBEN + 160
    d.text((RAND, y), "Mehr auf", font=_font(SANS, 70, 800), fill=WEISS)
    f, zeilen = _einpassen(d, adresse, ANTON, range(130, 50, -4), breite, 2)
    y = _zeilen(d, (RAND, y + 110), zeilen, f, GELB, 1.1) + 80
    if quellen:
        fq, zq = _einpassen(d, "Quellen: " + ", ".join(quellen), SANS, range(46, 28, -2), breite, 5, 600)
        _zeilen(d, (RAND, y), zq, fq, WEISS, 1.3)
    img.save(ziel, "PNG")


# --- Ton ---------------------------------------------------------------------
def stimme_laden():
    """Piper-Stimme (onnx + json) aus dem Cache, sonst herunterladen."""
    STIMMEN_ORDNER.mkdir(parents=True, exist_ok=True)
    modell = STIMMEN_ORDNER / f"{STIMME}.onnx"
    for endung in (".onnx", ".onnx.json"):
        p = STIMMEN_ORDNER / f"{STIMME}{endung}"
        if not p.exists():
            print(f"lade Stimme {p.name} ...")
            tmp = p.with_suffix(p.suffix + ".part")
            urllib.request.urlretrieve(STIMME_URL + endung, tmp)
            tmp.rename(p)
    try:
        from piper_tts import PiperVoice
    except ImportError:
        from piper import PiperVoice
    return PiperVoice.load(str(modell))


def sprechen(voice, text, ziel):
    """→ (Länge, Beginn, Ende der Sprache) in Sekunden."""
    with wave.open(str(ziel), "wb") as wf:
        voice.synthesize_wav(sprechtext(text), wf)
    with wave.open(str(ziel), "rb") as wf:
        rate, roh = wf.getframerate(), wf.readframes(wf.getnframes())
    werte = array.array("h", roh)
    laut = [i for i in range(0, len(werte), rate // 100) if abs(werte[i]) > SCHWELLE]
    sek = len(werte) / rate
    if not laut:
        return sek, 0.0, sek
    return sek, laut[0] / rate, min(sek, laut[-1] / rate + 0.01)


def wort_gewicht(voice, wort):
    """Ungefähre Sprechdauer eines Worts: Zahl der Laute, Satzzeichen = Pause.
    Piper liefert für diese Stimme keine Zeitmarken je Laut."""
    laute = sum(len([p for p in satz if p not in ("ˈ", "ˌ", "ː", " ")])
                for satz in voice.phonemize(sprechtext(wort))) if any(c.isalnum() for c in wort) else 0
    if laute and wort.rstrip("“”\"'»«)").endswith((",", ";", ":")):
        laute += 3
    elif laute and wort.rstrip("“”\"'»«)").endswith((".", "!", "?")):
        laute += 4
    return laute


def wort_dauern(gewichte, beginn, ende, gesamt):
    """Standzeit je Wort: Sprechzeit nach Gewicht verteilt; die Stille davor
    zählt zum ersten, die danach zum letzten Wort mit Gewicht."""
    summe = sum(gewichte)
    if not summe:
        return [gesamt] + [0.0] * (len(gewichte) - 1)
    dauern = [(ende - beginn) * g / summe for g in gewichte]
    mit = [i for i, g in enumerate(gewichte) if g]
    dauern[mit[0]] += beginn
    dauern[mit[-1]] += gesamt - ende
    return dauern


def ton_zusammenfuegen(dateien, pausen, ziel):
    """WAVs mit Stille dazwischen zu einer Datei (gleiches Format wie Piper)."""
    with wave.open(str(dateien[0]), "rb") as w:
        params = w.getparams()
    with wave.open(str(ziel), "wb") as out:
        out.setparams(params)
        for datei, pause in zip(dateien, pausen):
            with wave.open(str(datei), "rb") as w:
                out.writeframes(w.readframes(w.getnframes()))
            out.writeframes(b"\0" * (int(pause * params.framerate) * params.sampwidth * params.nchannels))


# --- Video -------------------------------------------------------------------
def bildliste(bilder, ziel):
    """Concat-Liste für FFmpeg: [(png, sekunden)] → Datei (letztes Bild doppelt,
    sonst gilt seine Dauer nicht)."""
    zeilen = []
    for png, sek in bilder:
        zeilen += [f"file '{pathlib.Path(png).as_posix()}'", f"duration {sek:.3f}"]
    zeilen.append(f"file '{pathlib.Path(bilder[-1][0]).as_posix()}'")
    pathlib.Path(ziel).write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return ziel


def ffmpeg_befehl(listen, dauern, ton, ziel):
    """Ein FFmpeg-Aufruf: je Folie eine Bildliste (Wortmarkierung), dazwischen
    Überblendungen (xfade), dazu der Ton. dauern[i] = Standzeit der Folie i
    ohne Überblendung; jede Folie außer der letzten läuft UEBERGANG länger
    (letztes Bild verlängert), damit die Überblendung nichts abschneidet."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for liste in listen:
        cmd += ["-f", "concat", "-safe", "0", "-i", str(liste)]
    cmd += ["-i", str(ton)]
    teile, n = [], len(listen)
    for i, dauer in enumerate(dauern):
        lang = dauer + (UEBERGANG if i < n - 1 else 0)
        teile.append(f"[{i}:v]fps={FPS},tpad=stop_mode=clone:stop_duration={UEBERGANG + 1},"
                     f"trim=duration={lang:.3f},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{i}]")
    letzte, offset = "v0", 0.0
    for i in range(1, n):
        offset += dauern[i - 1]
        teile.append(f"[{letzte}][v{i}]xfade=transition=fade:duration={UEBERGANG}:"
                     f"offset={offset:.3f}[x{i}]")
        letzte = f"x{i}"
    gesamt = sum(dauern)
    teile.append(f"[{n}:a]apad,atrim=0:{gesamt:.3f}[a]")
    cmd += ["-filter_complex", ";".join(teile), "-map", f"[{letzte}]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-movflags", "+faststart",
            "-t", f"{gesamt:.3f}", str(ziel)]
    return cmd


def video_bauen(stem, meta, body, base, zielordner):
    from build_site import ressort_name, zerlegen
    titel, absaetze, _ = zerlegen(meta, body)
    slug = meta.get("slug") or stem
    meta = {**meta, "slug": slug}
    adresse = base.split("://", 1)[-1].rstrip("/")
    quellen = quellen_namen(meta)
    hinweis = "KI-generiert · Quelle: " + (", ".join(quellen) or "siehe Artikel")
    ressort = ressort_name(meta.get("ressort"))
    liste = folien(titel, absaetze)
    voice = stimme_laden()
    zielordner = pathlib.Path(zielordner)
    zielordner.mkdir(parents=True, exist_ok=True)
    ziel = zielordner / f"{meta.get('datum')}-{slug}.mp4"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        listen, dauern, wavs, pausen = [], [], [], []
        for i, (art, text) in enumerate(liste):
            wav = tmp / f"f{i:03}.wav"
            sek, beginn, ende = sprechen(voice, text, wav)
            woerter = text.split()
            zeiten = wort_dauern([wort_gewicht(voice, w) for w in woerter], beginn, ende, sek + PAUSE)
            bilder = []
            for k, z in enumerate(zeiten):
                if z <= 0:
                    continue
                png = tmp / f"f{i:03}-{k:03}.png"
                folie_zeichnen(art, text, ressort, hinweis, i + 1, len(liste), png, aktiv=k)
                bilder.append((png, z))
            listen.append(bildliste(bilder, tmp / f"f{i:03}.txt"))
            wavs.append(wav)
            pausen.append(PAUSE)
            dauern.append(sek + PAUSE)
        png, wav = tmp / "outro.png", tmp / "outro.wav"
        outro_zeichnen(ressort, hinweis, adresse, quellen, png)
        sek = sprechen(voice, OUTRO_TEXT, wav)[0]
        wavs.append(wav)
        pausen.append(max(0.0, OUTRO_SEK - sek))
        dauern.append(max(OUTRO_SEK, sek + 0.5))
        listen.append(bildliste([(png, dauern[-1])], tmp / "outro.txt"))
        ton = tmp / "ton.wav"
        ton_zusammenfuegen(wavs, pausen, ton)
        subprocess.run(ffmpeg_befehl(listen, dauern, ton, ziel), check=True)
    ziel.with_suffix(".txt").write_text(beschreibung(titel, meta, base), encoding="utf-8")
    print(f"Video: {ziel} ({sum(dauern):.0f} s, {len(liste)} Folien)")
    return ziel


def main():
    from build_site import alle_artikel
    from common import run_day
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", help="bestimmter Artikel statt Top-Artikel des Tages")
    ap.add_argument("--ziel", default=os.environ.get("KNALL_VIDEO_DIR", "_video"))
    args = ap.parse_args()
    if not shutil.which("ffmpeg"):
        print("Video übersprungen: ffmpeg fehlt")
        return
    import importlib.util
    if not (importlib.util.find_spec("piper_tts") or importlib.util.find_spec("piper")):
        print("Video übersprungen: piper-tts fehlt")
        return
    artikel = alle_artikel()
    if args.slug:
        wahl = next((a for a in artikel if a[1].get("slug") == args.slug or a[0] == args.slug), None)
    else:
        wahl = top_artikel(artikel, run_day())
    if not wahl:
        print("Video übersprungen: kein passender Artikel")
        return
    base = os.environ.get("KNALL_URL") or "https://knall.ai.joram.eu/"
    base = base.rstrip("/") + "/"
    video_bauen(*wahl, base, args.ziel)


if __name__ == "__main__":
    main()
