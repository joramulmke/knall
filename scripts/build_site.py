"""
build_site.py — Rendert published/*.md in site/index.html im Boulevard-Layout:
Aufmacher (neuester Artikel) + Kachelraster, Laufband, Ressort-Leiste.

Die Vorlage site/index.html enthält Marker-Paare, deren Inhalt ersetzt wird:
  <!-- DATUM -->…<!-- /DATUM -->        Datumszeile im Kopf
  <!-- TICKER -->…<!-- /TICKER -->      Laufband mit Schlagzeilen
  <!-- RESSORTS -->…<!-- /RESSORTS -->  Ressort-Filter
  <!-- ARTIKEL -->…<!-- /ARTIKEL -->    Aufmacher + Raster (Pflicht)
  <!-- META -->…<!-- /META -->          Beschreibung, Vorschaukarte (og:), JSON-LD

Jeder Artikel bekommt zusätzlich eine eigene Seite <slug>/index.html, gebaut
aus DERSELBEN Vorlage (gleicher Kopf, gleiche Farben). Layout ändern =
site/index.html bzw. site/style.css ändern; beim nächsten Lauf werden alle
Artikelseiten neu erzeugt. Die Artikelseiten liegen nicht im Git (siehe
.gitignore) — der Deploy-Schritt baut sie frisch aus published/*.md.

Adresse (Slug): wird beim Veröffentlichen einmal vergeben und steht im
Frontmatter (slug:), damit sie sich nie ändert. Reihenfolge bei Kollisionen:
Titel (vor dem Gedankenstrich) → Thema → zweiter Titelteil → + Tag → + Zahl.

Daneben entstehen feed.xml (Atom), sitemap.xml, news-sitemap.xml (Google
News, letzte 48 h), robots.txt und die Seite ueber/ („So arbeitet Knall“). Absolute
Adressen kommen aus der Umgebungsvariable KNALL_URL (setzt der Workflow);
ohne sie fehlen og:url/canonical und der Feed nutzt relative Links.

Sicherheit: Jeder Text aus LLM/Quellen wird HTML-escaped; Links nur mit
http(s)-Schema. Kein Markdown-Rendering von Rohtext → kein XSS.
"""
import datetime as dt
import html
import json
import os
import pathlib
import hashlib
import re
import shutil
import sys
import unicodedata

import bsky_videos
import infokarte

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX_ARTIKEL = 30
MAX_TICKER = 8
TEASER_ZEICHEN = 220
MAX_FEED = 30
MAX_KARUSSELL = 10       # Videos auf der Startseite
SITE_TITEL = "Knall — Das linke Boulevard"
SITE_BESCHREIBUNG = ("Linke Nachrichten im Boulevard-Format: Arbeit, Miete, Pflege, "
                     "Klima und Ostdeutschland — automatisch aus verlinkten Quellen, "
                     "mehrstufig geprüft.")

RESSORT_NAMEN = {
    "kohle": "Kohle",
    "alle-gleich": "Alle gleich",
    "pflege": "Pflege",
    "klima": "Klima",
    "lokal": "Lokal",
    "woche": "Die Woche",
    "wohnen": "Wohnen",
    "all": "Politik",
}
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
          "August", "September", "Oktober", "November", "Dezember"]
WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag",
              "Samstag", "Sonntag"]
MEHR_KNALL = 3           # weitere Artikel unter dem Text
WOERTER_PRO_MINUTE = 200
SLUG_MAX_WORTE = 6
SLUG_MAX_ZEICHEN = 50
# Namen, die schon Dateien/Ordner der Seite sind (oder werden könnten)
SLUG_RESERVIERT = {"artikel", "fonts", "feed", "sitemap", "robots", "index", "icon", "og",
                   "stats", "style", "assets", "static", "rss", "api", "impressum",
                   "ueber", "news-sitemap", "player", "videos"}
SLUG_RX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
GENERATOR_ARTIKEL = '<meta name="generator" content="knall-artikelseite">'
UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})
# Wörter, die als Riesen-Schlagwort im Typo-Block nichts taugen
FUELLWORTE = {"Bundesgerichtshof", "Pressemitteilung", "Bundesregierung"}
# Bluesky-Konto (Domain-Handle); per Actions-Variable BSKY_HANDLE änderbar
BSKY_STANDARD = "knall.ai.joram.eu"
BSKY_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
# Autor in JSON-LD und Feed: ehrlich als KI-Redaktion benannt
AUTOR = "Knall KI-Redaktion"
HLS = "hls-1.7.5.light.min.js"   # Video-Player (Apache-2.0), liegt in site/player/
UEBER = "ueber"            # Ordner der Seite „So arbeitet Knall“
NEWS_STUNDEN = 48          # Google News nimmt nur Artikel der letzten 2 Tage


def parse(md):
    meta, body = {}, md
    m = re.match(r"---\n(.*?)\n---\n(.*)", md, re.S)
    if m:
        body = m.group(2)
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            try:
                meta[k.strip()] = json.loads(v.strip())
            except json.JSONDecodeError:
                meta[k.strip()] = v.strip()
    # Quellen-/Hinweisblock aus dem Body entfernen — wird aus meta gerendert
    body = body.split("\nQuellen:\n", 1)[0].strip()
    # Ältere/abweichende Dateien: Knaller-Zeile im Text → in die Metadaten
    body, knaller = knaller_abtrennen(body)
    if knaller and not meta.get("knaller"):
        meta["knaller"] = knaller
    return meta, body


def ohne_markdown(t):
    """KI-Ausgaben enthalten mitunter **fett**/__fett__ oder # — als Klartext
    sähe man die Zeichen. Entfernen statt rendern (kein Markdown → kein XSS)."""
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t, flags=re.S)
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)
    return t.replace("**", "")


def safe_url(u):
    u = str(u or "").strip()
    return u if re.match(r"^https?://", u, re.I) else None


def e(t):
    return html.escape(str(t or ""), quote=True)


def extern(url, text, rel="noopener", klasse=""):
    """Link zu einer fremden Seite: öffnet in neuem Tab."""
    k = f' class="{klasse}"' if klasse else ""
    return f'<a{k} href="{e(url)}" target="_blank" rel="{rel}">{e(text)}</a>'


def ressort_name(r):
    r = str(r or "").strip()
    return RESSORT_NAMEN.get(r, r.replace("-", " ").title() or "Politik")


def ressort_slug(r):
    r = str(r or "all").strip().lower() or "all"
    return re.sub(r"[^a-z0-9-]", "", r) or "all"


def datum_lang(iso):
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso or "")
    return f"{d.day}. {MONATE[d.month - 1]} {d.year}"


# Satzanfänge, die als Schlagwort nichts taugen (am Titelanfang groß geschrieben)
STARTWORTE = {
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer", "eines", "einen", "einem",
    "im", "in", "am", "an", "auf", "nach", "vor", "trotz", "wegen", "bei", "mit", "für", "über",
    "unter", "aus", "zum", "zur", "vom", "so", "wie", "wer", "was", "wo", "warum", "jetzt", "heute",
    "neue", "neuer", "neues", "neuen", "mehr", "alle", "kein", "keine", "weil", "wenn", "und",
    "oder", "doch", "aber", "statt", "gegen", "seit", "bis", "ohne", "um", "hunderte", "tausende",
    "dutzende", "erst", "noch", "schon", "wieder",
}
EINHEITEN = (r"%|Prozent|Kilogramm|Kilo|Jahren|Jahre|Euro|Millionen|Milliarden|Stunden|Tagen|Tage|"
             r"Wochen|Monaten|Monate|Cent|Grad|Kilometer|Meter")
ZAHL_EINHEIT_RX = re.compile(
    r"(?<![\w,.])(\d{1,3}(?:[.\u00a0\u202f ]\d{3})*(?:,\d+)?)[\s\u00a0\u202f\u2010\u2011-]*(" + EINHEITEN + r")(?![\wäöüß])")
# "Knaller: …" — Schlagwort-Zeile von KI1 (zweite Zeile nach dem Titel),
# läuft wie der Titel durch alle Prüfungen; hier wird sie abgetrennt.
KNALLER_RX = re.compile(r"(?mi)^[ \t]*(?:\*\*|__)?knaller(?:\*\*|__)?[ \t]*:[ \t]*(.*?)[ \t]*(?:\n|$)")
KNALLER_MAX_WORTE = 3
KNALLER_MAX_ZEICHEN = 24


def knaller_abtrennen(text):
    """→ (text ohne Knaller-Zeile, knaller oder ""). Eine zu lange oder leere
    Zeile wird trotzdem entfernt, der Wert dann verworfen (→ Heuristik)."""
    text = str(text or "")
    m = KNALLER_RX.search(text)
    if not m:
        return text, ""
    wert = ohne_markdown(m.group(1)).strip().strip("*_\"'„“”‚‘’«»").strip().rstrip(".!").strip()
    rest = re.sub(r"\n{3,}", "\n\n", text[: m.start()] + text[m.end():]).strip()
    worte = [w for w in wert.split() if w not in ("%", "–", "-")]
    if not worte or len(worte) > KNALLER_MAX_WORTE or len(wert) > KNALLER_MAX_ZEICHEN:
        wert = ""
    return rest, wert


def schlagwort(titel):
    """Schlagwort für den Typo-Block, wenn KI1 keinen Knaller geliefert hat:
    1. harte Zahl mit Einheit aus dem Titel ("4,3 %", "20 Kilo", "10 Jahre"),
    2. sonst das Subjekt am Titelanfang; bei Bindestrich-Wörtern der erste
       Teil ("Amazon-Beschäftigte" → "Amazon"),
    3. sonst wie früher das längste großgeschriebene Wort."""
    titel = str(titel or "")
    m = ZAHL_EINHEIT_RX.search(titel)
    if m:
        zahl, einheit = m.group(1), m.group(2)
        return f"{zahl}\u202f%" if einheit in ("%", "Prozent") else f"{zahl} {einheit}"
    for tok in re.findall(r"[\wÄÖÜäöüß][\wÄÖÜäöüß.\u2010\u2011-]*", titel):
        tok = tok.strip(".-")
        if tok.lower() in STARTWORTE or tok in FUELLWORTE or not tok[:1].isupper():
            continue
        teile = [t for t in re.split(r"[-\u2010\u2011]", tok) if len(t) >= 3 and t[:1].isupper()]
        if teile:
            return teile[0]
        if len(tok) >= 3:
            return tok
    worte = re.findall(r"[A-ZÄÖÜ][\wÄÖÜäöüß-]{2,}", titel)
    worte = [w.strip("-") for w in worte if w not in FUELLWORTE]
    if not worte:
        worte = re.findall(r"[\wÄÖÜäöüß-]{3,}", titel) or ["Knall"]
    return max(worte, key=len)


def zerlegen(meta, body):
    """→ (titel, absätze, quellen-html)"""
    lines = body.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    titel = ohne_markdown(lines[0]).strip().strip("*_ ") if lines else str(meta.get("thema") or "")
    if titel.lower().startswith("titel:"):
        titel = titel[6:].strip()
    text = ohne_markdown("\n".join(lines[1:]).strip())
    absaetze = [a.strip() for a in re.split(r"\n\s*\n", text) if a.strip()]
    quellen = []
    for q in meta.get("quellen") or []:
        if isinstance(q, dict) and safe_url(q.get("url")):
            quellen.append(
                "<li>" + extern(safe_url(q["url"]), q.get("titel") or q["url"], "nofollow noopener")
                + (f' <span class="medium">{e(q["medium"])}</span>' if q.get("medium") else "")
                + "</li>"
            )
    return titel or str(meta.get("thema") or ""), absaetze, quellen


# --- Adressen (Slugs) --------------------------------------------------------
def slugify(text, fallback="artikel", max_worte=None, max_zeichen=60):
    """Lesbare Adresse: Umlaute → ae/oe/ue, Bindestriche aller Art → "-",
    "4,3 %" → "4-3-prozent", "ver.di" → "verdi", "1.200" → "1200"."""
    t = str(text or "")
    t = re.sub(r"(?<=\d)[.\u00a0\u202f ](?=\d{3}\b)", "", t)      # Tausenderpunkt
    t = re.sub(r"(?<=[A-Za-zÄÖÜäöüß])\.(?=[A-Za-zäöüß])", "", t)     # ver.di
    t = re.sub(r"\s*%", " prozent", t)
    t = re.sub(r"[\u2010-\u2015\u2212/]", "-", t)
    t = unicodedata.normalize("NFKD", t.translate(UMLAUTE))
    t = t.encode("ascii", "ignore").decode().lower()
    worte = [w for w in re.split(r"[^a-z0-9]+", t) if w]
    if max_worte:
        worte = worte[:max_worte]
    s = ""
    for w in worte:          # an Wortgrenze kürzen, nie mitten im Wort
        kandidat = f"{s}-{w}" if s else w
        if len(kandidat) > max_zeichen:
            break
        s = kandidat
    if not s and worte:
        s = worte[0][:max_zeichen]
    return s or fallback


def titel_teile(titel):
    """"Vorne – hinten" → ("Vorne", "hinten") (Gedanken-/Halbgeviertstrich)."""
    teile = re.split(r"\s+[–—]\s+|\s+-\s+", str(titel or ""), maxsplit=1)
    return teile[0].strip(), (teile[1].strip() if len(teile) > 1 else "")


def slug_kandidaten(titel, thema=None):
    vorne, hinten = titel_teile(titel)
    roh = [vorne or titel, thema, hinten]
    out = []
    for r in roh:
        s = slugify(r, fallback="", max_worte=SLUG_MAX_WORTE, max_zeichen=SLUG_MAX_ZEICHEN)
        if s and s not in out:
            out.append(s)
    return out


def slug_waehlen(titel, thema, datum, belegt):
    """Erster freier Kandidat: Titel → Thema → zweiter Titelteil → + Tag → + Zahl."""
    def frei(s):
        return s and s not in belegt and s not in SLUG_RESERVIERT
    kandidaten = slug_kandidaten(titel, thema) or ["meldung"]
    for s in kandidaten:
        if frei(s):
            return s
    grund = kandidaten[0]
    try:
        d = dt.date.fromisoformat(str(datum)[:10])
        tag = slugify(f"{d.day} {MONATE[d.month - 1]}")
    except ValueError:
        tag = ""
    if tag and frei(f"{grund}-{tag}"):
        return f"{grund}-{tag}"
    n = 2
    while not frei(f"{grund}-{n}"):
        n += 1
    return f"{grund}-{n}"


def gueltiger_slug(s):
    s = str(s or "").strip()
    return s if SLUG_RX.match(s) and len(s) <= 80 and s not in SLUG_RESERVIERT else ""


def slugs_zuweisen(artikel):
    """artikel: [(stem, meta, titel)] → {stem: slug}. Slugs aus dem Frontmatter
    zuerst (die sind fest); Artikel ohne slug (Altbestand) danach, ältester
    zuerst — so bleibt die Zuordnung bei neuen Artikeln stabil."""
    zuordnung, belegt = {}, set()
    for stem, meta, _ in sorted(artikel, key=lambda a: a[0]):
        s = gueltiger_slug(meta.get("slug"))
        if s and s not in belegt:
            zuordnung[stem] = s
            belegt.add(s)
    for stem, meta, titel in sorted(artikel, key=lambda a: a[0]):
        if stem not in zuordnung:
            s = slug_waehlen(titel, meta.get("thema"), meta.get("datum"), belegt)
            zuordnung[stem] = s
            belegt.add(s)
    return zuordnung


def alle_artikel(ordner=None):
    """[(stem, meta, body)] aller veröffentlichten Artikel, neueste zuerst."""
    ordner = ordner or ROOT / "published"
    files = sorted(pathlib.Path(ordner).glob("*.md"), reverse=True)
    return [(p.stem, *parse(p.read_text(encoding="utf-8"))) for p in files]


def slugs_fuer(artikel):
    return slugs_zuweisen([(stem, meta, zerlegen(meta, body)[0]) for stem, meta, body in artikel])


def lesezeit(absaetze):
    worte = sum(len(a.split()) for a in absaetze)
    return max(1, round(worte / WOERTER_PRO_MINUTE))


def teaser(absaetze):
    t = absaetze[0] if absaetze else ""
    if len(t) <= TEASER_ZEICHEN:
        return t
    cut = t[:TEASER_ZEICHEN].rsplit(" ", 1)[0]
    return cut.rstrip(",;:–-") + " …"


def anker(stem):
    """Stabile Sprungmarke je Artikel (aus dem Dateinamen) — für Feed-Links."""
    return "a-" + (re.sub(r"[^a-z0-9-]", "", str(stem).lower()) or "artikel")


def kopf_bild(karte, slug, gross=False, startseite=False):
    """Infokarte als Kopfbild statt des Typo-Blocks.
    Startseite: quadratische Fassung (1:1); Artikelseite: Querformat. Die
    Fußleiste ist nie zu sehen (per CSS abgeschnitten) — nur in der Datei
    (Speichern, Download, og:image).
    Pfad relativ zur Startseite — Artikelseiten haben <base href="../">."""
    laden = "eager" if gross else "lazy"
    if startseite and karte.get("quadrat"):
        src, b, h, klasse = karte["quadrat"], infokarte.QUADRAT, infokarte.QUADRAT + infokarte.FUSS, " quadrat"
    else:
        src, b, h, klasse = karte["datei"], infokarte.BREITE, infokarte.HOEHE, " quer"
    return (f'<div class="typo bild{klasse} r-{e(slug)}">'
            f'<img src="{e(src)}" width="{b}" height="{h}" loading="{laden}" '
            f'alt="{e(infokarte.alt_text(karte))}"></div>\n')


def typo_block(meta, titel, slug):
    wort = str(meta.get("knaller") or "").strip()[:KNALLER_MAX_ZEICHEN] or schlagwort(titel)
    return (f'<div class="typo r-{e(slug)}" aria-hidden="true">'
            f'<span style="--n:{max(len(wort), 5)}">{e(wort)}</span></div>\n')


def render(meta, body, aufmacher=False, neu=False, id_=None, link=None, karte=None):
    """Kachel/Aufmacher auf der Startseite — führt zur Artikelseite (link)."""
    titel, absaetze, _ = zerlegen(meta, body)
    slug = ressort_slug(meta.get("ressort"))
    klasse = "aufmacher" if aufmacher else "kachel"
    stoerer = []
    if aufmacher:
        stoerer.append('<span class="stoerer knall">Knall!</span>')
    if neu:
        stoerer.append('<span class="stoerer neu">Neu</span>')
    href = e(link) if link else ""
    kopf = f'<a href="{href}">{e(titel)}</a>' if link else e(titel)
    return (
        f'<article class="{klasse}" data-ressort="{e(slug)}"'
        + (f' id="{e(id_)}"' if id_ else "") + '>\n'
        + (kopf_bild(karte, slug, gross=aufmacher, startseite=True) if karte
           else typo_block(meta, titel, slug))
        + '<div class="inhalt">\n'
        f'<div class="dach">{"".join(stoerer)}<span class="ressort">{e(ressort_name(meta.get("ressort")))}</span></div>\n'
        f"<h2>{kopf}</h2>\n"
        f'<p class="teaser">{e(absaetze[0] if aufmacher and absaetze else teaser(absaetze))}</p>\n'
        + (f'<a class="weiter" href="{href}" aria-label="Weiterlesen: {e(titel)}">Weiterlesen</a>\n' if link else "")
        + f'<div class="meta">{e(datum_lang(meta.get("datum", "")))} · KI-generiert, maschinell geprüft</div>\n'
        "</div>\n</article>"
    )


def video_block(video, titel, karte=None):
    """Vorschau mit Play-Knopf. Der Knopf erscheint nur mit JavaScript
    (player.js); ohne bleibt der Link zu Bluesky."""
    bild = ""
    if karte and karte.get("quadrat"):
        bild = (f'<img src="{e(karte["quadrat"])}" width="{infokarte.QUADRAT}" '
                f'height="{infokarte.QUADRAT + infokarte.FUSS}" loading="lazy" alt="">')
    return (f'<div class="video" data-video="{e(video["playlist"])}" data-titel="Video: {e(titel)}">'
            f'<div class="video-rahmen">{bild}<div class="video-start" hidden>'
            f'<button type="button" class="video-play" aria-label="Video abspielen: {e(titel)}">▶ Video abspielen</button>'
            '<p class="video-hinweis">Beim Abspielen lädt das Video von Bluesky. '
            'Dabei wird deine IP-Adresse übertragen.</p>'
            '<p class="video-status" role="status"></p></div></div>'
            + extern(video["url"], "Auf Bluesky ansehen", klasse="video-link") + "</div>\n")


def karussell(eintraege):
    """Startseite: die neuesten Videos. eintraege = [(video, titel, slug, karte)]"""
    if not eintraege:
        return ""
    punkte = "".join(f'<li>{video_block(v, titel, karte)}'
                     f'<a class="videos-titel" href="{e(slug)}/">{e(titel)}</a></li>\n'
                     for v, titel, slug, karte in eintraege)
    return ('<section class="videos" aria-labelledby="videos-titel">\n'
            '<div class="videos-kopf"><h2 class="mehr-titel" id="videos-titel">Videos</h2>'
            '<div class="videos-knoepfe" hidden>'
            '<button type="button" data-blaettern="-1" aria-label="Vorherige Videos">←</button> '
            '<button type="button" data-blaettern="1" aria-label="Weitere Videos">→</button></div></div>\n'
            f'<ul class="videos-band" tabindex="0" aria-label="Videos">\n{punkte}</ul>\n</section>\n')


def player_skript(ordner):
    """<script> für den Player — nur auf Seiten mit Video."""
    def version(name):
        return f"player/{name}?v={hashlib.sha256((ordner / 'player' / name).read_bytes()).hexdigest()[:10]}"
    return f'<script src="{version("player.js")}" data-hls="{version(HLS)}" defer></script>\n'


def render_seite(meta, body, karte=None, video=None):
    """Der eine Artikel einer Artikelseite, voll ausgeklappt."""
    titel, absaetze, quellen = zerlegen(meta, body)
    slug = ressort_slug(meta.get("ressort"))
    lead = f'<p class="lead">{e(absaetze[0])}</p>\n' if absaetze else ""
    volltext = "".join(f"<p>{e(a)}</p>" for a in absaetze[1:])
    return (
        f'<article class="seite" data-ressort="{e(slug)}">\n'
        + (kopf_bild(karte, slug, True) if karte else typo_block(meta, titel, slug))
        + '<div class="inhalt">\n'
        '<a class="zurueck" href="./">← Zur Übersicht</a>\n'
        f'<div class="dach"><span class="ressort">{e(ressort_name(meta.get("ressort")))}</span></div>\n'
        f"<h1>{e(titel)}</h1>\n"
        f'<div class="zeile"><span>{e(datum_lang(meta.get("datum", "")))} · {lesezeit(absaetze)} Min. Lesezeit · KI-generiert, maschinell geprüft</span>'
        '<button type="button" class="teilen" data-teilen hidden>Teilen</button></div>\n'
        + lead
        + (video_block(video, titel, karte) if video else "")
        + f'<div class="body">{volltext}</div>\n'
        + (f'<div class="quellen-titel">Quellen</div><ul class="quellen">{"".join(quellen)}</ul>\n' if quellen else "")
        + "</div>\n</article>"
    )


def ersetze(page, name, inhalt, pflicht=False):
    start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
    if start not in page or end not in page:
        if pflicht:
            raise SystemExit(f"Marker {name} fehlen in site/index.html")
        return page
    pre, rest = page.split(start, 1)
    _, post = rest.split(end, 1)
    return f"{pre}{start}{inhalt}{end}{post}"


def fedi_handle(bsky):
    """Fediverse-Spiegel des Bluesky-Kontos über Bridgy Fed:
    knall.ai.joram.eu → @knall.ai.joram.eu@bsky.brid.gy"""
    return f"@{bsky}@bsky.brid.gy" if bsky else ""


def mastodon_block(bsky=None):
    """Fuß: Fediverse-Handle (über die Brücke) + Bluesky-Link."""
    bsky = bsky_handle() if bsky is None else bsky
    if not bsky:
        return ""
    handle = fedi_handle(bsky)
    teile = ['<div class="mastodon">']
    if handle:
        teile += ['Knall im Fediverse: ',
                  f'<span class="handle">{e(handle)}</span>',
                  f'<button type="button" class="teilen" data-handle="{e(handle)}" hidden>Auf Mastodon folgen</button>',
                  '<span>Handle in der eigenen Instanz suchen und folgen.</span>']
    if bsky:
        teile.append(extern(f"https://bsky.app/profile/{bsky}", f"Auf Bluesky folgen: @{bsky}",
                            "me noopener", "bluesky"))
    return "".join(teile) + "</div>"


def bsky_handle():
    """Eigenes Bluesky-Konto (BSKY_HANDLE, sonst BSKY_STANDARD); "" = keins."""
    h = os.environ.get("BSKY_HANDLE", BSKY_STANDARD).strip().lstrip("@").lower()
    return h if BSKY_RX.match(h) else ""


def site_url():
    u = safe_url(os.environ.get("KNALL_URL"))
    return u.rstrip("/") + "/" if u else ""


def kopf_meta(base, beschreibung, artikel_ld, seite=None):
    """Meta-Tags für Suchmaschinen und Vorschaukarten (Mastodon, Messenger).
    seite = {"titel", "url", "datum", "ressort", "bild"?, "bild_alt"?} für eine
    Artikelseite; "bild" = eigene Infokarte (absolut), sonst og.png."""
    titel = seite["titel"] if seite else SITE_TITEL
    url = seite["url"] if seite else base
    bild = (seite or {}).get("bild") or f"{base}og.png"
    bild_b, bild_h = (seite or {}).get("bild_masse") or (1200, 630)
    bild_alt = (seite or {}).get("bild_alt") or "Schriftzug KNALL — Das linke Boulevard"
    t = []
    if seite:
        # Artikelseiten liegen in <slug>/ — alle relativen Adressen der
        # Vorlage (style.css, icon.png, Links) gelten eine Ebene höher
        t += ['<base href="../">', GENERATOR_ARTIKEL]
    t += [
        f'<meta name="description" content="{e(beschreibung)}">',
        '<meta name="theme-color" content="#6d4aff">',
        '<link rel="icon" href="icon.png" type="image/png">',
        '<link rel="apple-touch-icon" href="icon.png">',
        f'<link rel="alternate" type="application/atom+xml" title="{e(SITE_TITEL)}" href="{e(base)}feed.xml">',
        f'<meta property="og:type" content="{"article" if seite and "zeit" in seite else "website"}">',
        '<meta property="og:locale" content="de_DE">',
        '<meta property="og:site_name" content="Knall">',
        f'<meta property="og:title" content="{e(titel)}">',
        f'<meta property="og:description" content="{e(beschreibung)}">',
        f'<meta property="og:image" content="{e(bild)}">',
        f'<meta property="og:image:width" content="{bild_b}">',
        f'<meta property="og:image:height" content="{bild_h}">',
        f'<meta property="og:image:alt" content="{e(bild_alt)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    if seite and "zeit" in seite:
        t += [f'<meta property="article:published_time" content="{e(seite["zeit"])}">',
              f'<meta property="article:section" content="{e(seite["ressort"])}">']
    if base:
        t += [f'<link rel="canonical" href="{e(url)}">',
              f'<meta property="og:url" content="{e(url)}">']
    if seite and seite.get("typ") == "AboutPage":
        ld = {"@context": "https://schema.org", "@type": "AboutPage", "name": titel,
              "description": beschreibung, "inLanguage": "de", "publisher": herausgeber(base)}
        if base:
            ld["url"] = url
    elif seite:
        ld = {"@context": "https://schema.org", "@type": "NewsArticle", "headline": titel,
              "description": beschreibung, "datePublished": seite["zeit"],
              "dateModified": seite["zeit"], "inLanguage": "de",
              "articleSection": seite["ressort"], "isAccessibleForFree": True,
              "author": autor(base), "publisher": herausgeber(base)}
        if base:
            ld["url"] = url
            ld["image"] = seite.get("bilder") or [bild]
            ld["mainEntityOfPage"] = url
            ld["publishingPrinciples"] = f"{base}{UEBER}/"
    else:
        ld = {"@context": "https://schema.org", "@type": "WebSite", "name": "Knall",
              "alternateName": SITE_TITEL, "description": SITE_BESCHREIBUNG, "inLanguage": "de"}
        if base:
            ld["url"] = base
        if artikel_ld:
            ld = [ld, {"@context": "https://schema.org", "@type": "ItemList",
                       "itemListElement": [dict(a, position=i + 1) for i, a in enumerate(artikel_ld)]}]
    # "<" im JSON escapen, damit kein Text das <script> schließen/öffnen kann
    js = json.dumps(ld, ensure_ascii=False).replace("<", "\\u003c")
    t.append(f'<script type="application/ld+json">{js}</script>')
    return "\n" + "\n".join(t) + "\n"


def herausgeber(base):
    """schema.org-Organisation für publisher (Google News will ein Logo)."""
    org = {"@type": "NewsMediaOrganization", "name": "Knall"}
    if base:
        org.update({"url": base,
                    "logo": {"@type": "ImageObject", "url": f"{base}icon.png", "width": 400, "height": 400},
                    "publishingPrinciples": f"{base}{UEBER}/"})
        profile = [f"https://bsky.app/profile/{h}" for h in [bsky_handle()] if h]
        if profile:
            org["sameAs"] = profile
    return org


def autor(base):
    a = {"@type": "Organization", "name": AUTOR}
    if base:
        a["url"] = f"{base}{UEBER}/"
    return a


def atom_feed(base, eintraege, jetzt):
    """Atom-Feed: Titel, Teaser und Volltext (HTML-escaped) je Artikel."""
    def x(t):
        return html.escape(str(t or ""), quote=False)
    self_url = f"{base}feed.xml" if base else "feed.xml"
    teile = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="de">',
        f"<title>{x(SITE_TITEL)}</title>",
        f"<subtitle>{x(SITE_BESCHREIBUNG)}</subtitle>",
        f'<link rel="alternate" type="text/html" href="{e(base or "./")}"/>',
        f'<link rel="self" type="application/atom+xml" href="{e(self_url)}"/>',
        f"<id>{x(base or 'urn:knall:feed')}</id>",
        f"<updated>{jetzt}</updated>",
        f"<author><name>{x(AUTOR)}</name></author>",
        f'<icon>{x(base)}icon.png</icon>',
        f'<logo>{x(base)}og.png</logo>',
    ]
    for a in eintraege:
        inhalt = "".join(f"<p>{e(p)}</p>" for p in a["absaetze"])
        if a["quellen"]:
            inhalt += "<p>Quellen:</p><ul>" + "".join(a["quellen"]) + "</ul>"
        link = f"{base}{a['slug']}/"
        # id bleibt die alte Sprungmarke: sonst zeigen Feedreader alles doppelt
        alt_id = f"{base}#{a['id']}"
        teile += [
            "<entry>",
            f"<title>{x(a['titel'])}</title>",
            f'<link rel="alternate" type="text/html" href="{e(link)}"/>',
            f"<id>{x(alt_id if base else 'urn:knall:' + a['id'])}</id>",
            f"<published>{a['zeit']}</published>",
            f"<updated>{a['zeit']}</updated>",
            f'<category term="{e(a["ressort"])}"/>',
            f"<summary>{x(a['teaser'])}</summary>",
            f'<content type="html">{x(inhalt)}</content>',
            "</entry>",
        ]
    teile.append("</feed>")
    return "\n".join(teile) + "\n"


def zeitstempel(iso):
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        d = dt.date.today()
    return f"{d.isoformat()}T06:00:00Z"


def ressort_knoepfe(ressorts, als_links=False):
    paare = sorted(ressorts.items(), key=lambda x: x[1])
    if als_links:   # Artikelseite: zurück zur Startseite, gefiltert
        return ('<a href="./">Alles</a>'
                + "".join(f'<a href="./#{e(s)}">{e(n)}</a>' for s, n in paare))
    return ('<button type="button" class="aktiv" data-filter="">Alles</button>'
            + "".join(f'<button type="button" data-filter="{e(s)}">{e(n)}</button>' for s, n in paare))


def css_version(page, ordner):
    """style.css?v=<hash>: Browser laden die Datei nach Änderungen neu."""
    css = ordner / "style.css"
    if not css.exists():
        return page
    v = hashlib.sha256(css.read_bytes()).hexdigest()[:10]
    return re.sub(r'href="style\.css[^"]*"', f'href="style.css?v={v}"', page)


def artikelseite(vorlage, base, stem, meta, body, slug, mehr, heute_text, ticker, knoepfe, karte=None,
                 video=None, skript=""):
    titel, absaetze, _ = zerlegen(meta, body)
    page = re.sub(r"<title>.*?</title>", f"<title>{e(titel)} — Knall</title>", vorlage, count=1, flags=re.S)
    inner = render_seite(meta, body, karte, video)
    if mehr:
        inner += ('\n<h2 class="mehr-titel">Mehr Knall</h2>\n<div class="raster">\n'
                  + "\n".join(mehr) + "\n</div>")
    if video:
        inner += "\n" + skript
    page = ersetze(page, "ARTIKEL", f"\n{inner}\n", pflicht=True)
    page = ersetze(page, "TICKER", ticker)
    page = ersetze(page, "RESSORTS", knoepfe)
    page = ersetze(page, "DATUM", heute_text)
    seite = {"titel": titel, "url": f"{base}{slug}/", "zeit": zeitstempel(meta.get("datum")),
             "ressort": ressort_name(meta.get("ressort"))}
    if karte and base:   # og:image braucht eine absolute Adresse
        seite["bilder"] = [f"{base}{karte['datei']}"] + (
            [f"{base}{karte['quadrat']}"] if karte.get("quadrat") else [])
        if karte.get("quadrat"):
            seite["bild"] = f"{base}{karte['quadrat']}"
            seite["bild_masse"] = (infokarte.QUADRAT, infokarte.QUADRAT + infokarte.FUSS)
        else:
            seite["bild"] = f"{base}{slug}/{infokarte.DATEI}"
        seite["bild_alt"] = infokarte.alt_text(karte)
    return ersetze(page, "META", kopf_meta(base, teaser(absaetze) or SITE_BESCHREIBUNG, [], seite))


def alte_artikelseiten_entfernen(ziel, behalten):
    """Nur selbst erzeugte Artikelordner löschen (am Generator-Tag erkennbar)."""
    for d in ziel.iterdir():
        f = d / "index.html"
        if d.is_dir() and d.name not in behalten and f.is_file():
            try:
                if GENERATOR_ARTIKEL in f.read_text(encoding="utf-8")[:4000]:
                    shutil.rmtree(d)
            except OSError:
                pass


def karte_bauen(ziel, slug, meta, titel, absaetze):
    """Infokarte zeichnen → dict für Kasten/og:image, oder None (Pillow
    fehlt, Fehler). Eine fehlende Karte bricht den Build nie ab."""
    karte = infokarte.inhalt(meta, titel, absaetze)
    ressort, datum = ressort_name(meta.get("ressort")), datum_lang(meta.get("datum", ""))
    try:
        infokarte.zeichnen(karte, ressort, datum, ziel / slug / infokarte.DATEI)
    except Exception as exc:   # noqa: BLE001 — Seite lieber ohne Karte als gar nicht
        print(f"Infokarte {slug}: übersprungen ({type(exc).__name__}: {exc})")
        return None
    karte["datei"] = f"{slug}/{infokarte.DATEI}"   # relativ zu <base href="../">
    try:
        infokarte.zeichnen(karte, ressort, datum, ziel / slug / infokarte.DATEI_QUADRAT, quadrat=True)
        karte["quadrat"] = f"{slug}/{infokarte.DATEI_QUADRAT}"
    except Exception as exc:   # noqa: BLE001 — dann eben quer
        print(f"Infokarte quadratisch {slug}: übersprungen ({type(exc).__name__}: {exc})")
    return karte


def news_sitemap(base, artikel, jetzt):
    """Google-News-Sitemap: nur Artikel der letzten NEWS_STUNDEN Stunden.
    artikel = [(slug, meta, titel)]; Zeit wie im JSON-LD (zeitstempel)."""
    grenze = jetzt - dt.timedelta(hours=NEWS_STUNDEN)
    urls = []
    for slug, meta, titel in artikel:
        zeit = zeitstempel(meta.get("datum"))
        try:
            z = dt.datetime.strptime(zeit, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        if not grenze <= z <= jetzt + dt.timedelta(hours=1):
            continue
        urls.append(f"<url><loc>{e(base)}{e(slug)}/</loc><news:news>"
                    "<news:publication><news:name>Knall</news:name><news:language>de</news:language>"
                    f"</news:publication><news:publication_date>{zeit}</news:publication_date>"
                    f"<news:title>{e(titel)}</news:title></news:news></url>")
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
            + "".join(u + "\n" for u in urls) + "</urlset>\n")


UEBER_TITEL = "So arbeitet Knall"
UEBER_BESCHREIBUNG = ("Wie Knall entsteht: Eine KI-Redaktion schreibt aus verlinkten Originalquellen, "
                      "mehrere Prüfstufen und maschinelle Checks entscheiden über die Veröffentlichung.")
UEBER_ABSCHNITTE = [
    ("Wer schreibt hier?",
     ["Knall wird von einer KI-Redaktion geschrieben: Sprachmodelle verfassen jeden Text. "
      "Ein Mensch hat die Pipeline gebaut, legt die Regeln fest und verantwortet die Seite "
      "(siehe Impressum). Einzelne Artikel liest vor der Veröffentlichung kein Mensch gegen. "
      "Jeder Artikel trägt deshalb den Hinweis „KI-generiert, maschinell geprüft“."]),
    ("Haltung",
     ["Knall ist parteiisch und sagt das offen: für Beschäftigte, Mieterinnen und Mieter, "
      "Pflege, Klima und den Osten, gegen Rassismus. Der Ton ist Boulevard, die Fakten "
      "nicht: Was im Text steht, muss in den verlinkten Quellen stehen."]),
    ("Woher die Nachrichten kommen",
     ["Mehrmals täglich liest Knall die Feeds von Zeitungen, Rundfunk, Behörden, Gerichten "
      "und Gewerkschaften. Geschrieben wird nur aus frei lesbaren Originalartikeln; "
      "Bezahlschranken und robots.txt werden respektiert. Unter jedem Artikel stehen alle "
      "Quellen mit Link und Medium."]),
    ("Wie geprüft wird",
     ["Eine KI wählt die Themen, eine zweite schreibt. Ein Korrekturschritt sucht nach "
      "unvollständigen und sinnverdrehten Sätzen. Eine dritte KI aus einer anderen "
      "Modellfamilie prüft jeden Satz gegen die Quellen. Eine vierte prüft Persönlichkeitsrechte "
      "und üble Nachrede.",
      "Daneben laufen Prüfungen ohne KI: Jede Zahl wird mit den Quellen abgeglichen, Namen und "
      "Kürzel ebenso; ein Plagiatscheck verhindert abgeschriebene Passagen. Im Zweifel wird "
      "nicht veröffentlicht. Die Gründe abgelehnter Texte (ohne Text) liegen offen im Repository."]),
    ("Fehler und Korrekturen",
     ["Fehler kommen trotzdem vor. Hinweise bitte über die Kontaktdaten im Impressum oder als "
      "Issue im Repository. Falsches wird korrigiert oder entfernt."]),
]


def ueber_seite(vorlage, base, heute_text, ticker, knoepfe):
    """Seite ueber/ — Transparenz für Leserinnen, Google News und Suchmaschinen."""
    page = re.sub(r"<title>.*?</title>", f"<title>{e(UEBER_TITEL)} — Knall</title>", vorlage,
                  count=1, flags=re.S)
    teile = ['<article class="seite ueber">', '<div class="inhalt">',
             '<a class="zurueck" href="./">← Zur Übersicht</a>', f"<h1>{e(UEBER_TITEL)}</h1>",
             f'<p class="lead">{e(UEBER_BESCHREIBUNG)}</p>', '<div class="body">']
    for kopf, absaetze in UEBER_ABSCHNITTE:
        teile.append(f"<h2>{e(kopf)}</h2>")
        teile += [f"<p>{e(a)}</p>" for a in absaetze]
    teile += ["<p>" + extern("https://github.com/joramulmke/knall", "Quellcode und Prüfregeln") + " · "
              + extern("https://joram.eu/imp", "Impressum") + "</p>", "</div>", "</div>", "</article>"]
    page = ersetze(page, "ARTIKEL", "\n" + "\n".join(teile) + "\n", pflicht=True)
    page = ersetze(page, "TICKER", ticker)
    page = ersetze(page, "RESSORTS", knoepfe)
    page = ersetze(page, "DATUM", heute_text)
    seite = {"titel": UEBER_TITEL, "url": f"{base}{UEBER}/", "typ": "AboutPage"}
    return ersetze(page, "META", kopf_meta(base, UEBER_BESCHREIBUNG, [], seite))


def main():
    target = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "site" / "index.html"
    vorlage = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    vorlage = ersetze(vorlage, "MASTODON", mastodon_block())
    alle = alle_artikel()
    slugs = slugs_fuer(alle)
    artikel = alle[:MAX_ARTIKEL]
    heute = dt.date.today()
    base = site_url()
    ziel = target.parent

    # Infokarten zuerst: Startseite und Artikelseiten zeigen sie als Kopfbild
    ziel.mkdir(parents=True, exist_ok=True)
    alte_artikelseiten_entfernen(ziel, set(slugs.values()) | {UEBER})
    karten = {}
    for stem, meta, body in alle:
        titel, absaetze, _ = zerlegen(meta, body)
        karten[stem] = karte_bauen(ziel, slugs[stem], meta, titel, absaetze)

    for quelle in (ROOT / "site" / "player").iterdir():   # Ziel außerhalb von site/
        if ziel.resolve() != (ROOT / "site").resolve():
            (ziel / "player").mkdir(exist_ok=True)
            shutil.copyfile(quelle, ziel / "player" / quelle.name)
    skript = player_skript(ziel)
    videos = bsky_videos.je_artikel(
        bsky_videos.laden(bsky_handle(), base, ziel, ROOT / "site"),
        {slugs[stem]: str(meta.get("video_ausblenden") or "") for stem, meta, _ in alle})
    nach_slug = {slugs[stem]: (zerlegen(meta, body)[0], karten[stem]) for stem, meta, body in alle}
    band = karussell([(v, nach_slug[s][0], s, nach_slug[s][1])
                      for s, v in videos.items() if s in nach_slug][:MAX_KARUSSELL])

    blocks, ticker, ressorts, feed, artikel_ld = [], [], {}, [], []
    for i, (stem, meta, body) in enumerate(artikel):
        neu = str(meta.get("datum", ""))[:10] == heute.isoformat()
        id_ = anker(stem)
        slug = slugs[stem]
        blocks.append(render(meta, body, aufmacher=(i == 0), neu=neu, id_=id_, link=f"{slug}/",
                             karte=karten[stem]))
        titel, absaetze, quellen = zerlegen(meta, body)
        if len(feed) < MAX_FEED:
            feed.append({"id": id_, "slug": slug, "titel": titel, "absaetze": absaetze, "quellen": quellen,
                         "teaser": teaser(absaetze), "zeit": zeitstempel(meta.get("datum")),
                         "ressort": ressort_name(meta.get("ressort"))})
            ld = {"@type": "ListItem", "name": titel}
            if base:
                ld["url"] = f"{base}{slug}/"
            artikel_ld.append(ld)
        if len(ticker) < MAX_TICKER:
            ticker.append(f"<span>{e(titel)}</span>")
    for _, meta, _ in alle:
        ressorts.setdefault(ressort_slug(meta.get("ressort")), ressort_name(meta.get("ressort")))

    if blocks:
        inner = (blocks[0] + "\n" + band + '<div class="raster">\n' + "\n".join(blocks[1:]) + "\n</div>"
                 + ("\n" + skript if band else ""))
    else:
        inner = ('<p class="leer">Noch keine Artikel. Die Pipeline läuft täglich '
                 'um 06:00 — morgen knallt’s.</p>')
    page = ersetze(vorlage, "ARTIKEL", f"\n{inner}\n", pflicht=True)

    tick = "".join(ticker) or "<span>Knall — das linke Boulevard</span>"
    # Laufband doppelt, damit die Animation nahtlos durchläuft
    ticker_html = f'<div class="lauf">{tick}{tick}</div>'
    heute_text = e(f"{WOCHENTAGE[heute.weekday()]}, {datum_lang(heute.isoformat())}")
    page = ersetze(page, "TICKER", ticker_html)
    page = ersetze(page, "RESSORTS", ressort_knoepfe(ressorts))
    page = ersetze(page, "DATUM", heute_text)
    page = ersetze(page, "META", kopf_meta(base, SITE_BESCHREIBUNG, artikel_ld))
    ziel.mkdir(parents=True, exist_ok=True)
    target.write_text(css_version(page, ziel), encoding="utf-8")

    # Eine Seite je Artikel — für ALLE veröffentlichten, damit Links nie sterben
    vorlage_seite = css_version(vorlage, ziel)
    knoepfe_links = ressort_knoepfe(ressorts, als_links=True)
    neueste = [(stem, meta, body) for stem, meta, body in alle[:MEHR_KNALL + 1]]
    for stem, meta, body in alle:
        slug = slugs[stem]
        mehr = [render(m, b, id_=None, link=f"{slugs[s]}/", karte=karten[s])
                for s, m, b in neueste if s != stem][:MEHR_KNALL]
        (ziel / slug).mkdir(exist_ok=True)
        html_seite = artikelseite(vorlage_seite, base, stem, meta, body, slug, mehr,
                                  heute_text, ticker_html, knoepfe_links, karten[stem],
                                  videos.get(slug), skript)
        (ziel / slug / "index.html").write_text(html_seite, encoding="utf-8")

    (ziel / UEBER).mkdir(exist_ok=True)
    (ziel / UEBER / "index.html").write_text(
        ueber_seite(vorlage_seite, base, heute_text, ticker_html, knoepfe_links), encoding="utf-8")

    jetzt = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (ziel / "feed.xml").write_text(atom_feed(base, feed, jetzt), encoding="utf-8")
    robots = "User-agent: *\nAllow: /\n"
    if base:
        robots += f"Sitemap: {base}sitemap.xml\nSitemap: {base}news-sitemap.xml\n"
        urls = [f"<url><loc>{e(base)}</loc><lastmod>{heute.isoformat()}</lastmod>"
                "<changefreq>hourly</changefreq></url>",
                f"<url><loc>{e(base)}{UEBER}/</loc></url>"]
        for stem, meta, _ in alle:
            datum = str(meta.get("datum", ""))[:10]
            urls.append(f"<url><loc>{e(base)}{e(slugs[stem])}/</loc>"
                        + (f"<lastmod>{e(datum)}</lastmod>" if datum else "") + "</url>")
        (ziel / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(urls) + "\n</urlset>\n", encoding="utf-8")
        jetzt_dt = dt.datetime.now(dt.timezone.utc)
        (ziel / "news-sitemap.xml").write_text(
            news_sitemap(base, [(slugs[s], m, zerlegen(m, b)[0]) for s, m, b in alle], jetzt_dt),
            encoding="utf-8")
    (ziel / "robots.txt").write_text(robots, encoding="utf-8")
    print(f"Seite gebaut: {len(blocks)} Artikel auf der Startseite, {len(alle)} Artikelseiten, "
          f"Feed {len(feed)} Einträge → {ziel}")


if __name__ == "__main__":
    main()
