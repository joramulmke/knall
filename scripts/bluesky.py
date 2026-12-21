"""
bluesky.py — Postet neue Artikel auf Bluesky: Schlagzeile, Teaser,
Hashtags und eine Linkkarte mit der Infokarte als Vorschaubild.

Ablauf: Anmelden (App-Passwort) → die letzten eigenen Posts lesen → nur
Artikel posten, deren Link dort noch nicht vorkommt (keine Doppelten, auch
nach Wiederholungsläufen). Älteste zuerst, höchstens MAX_POSTS pro Lauf.

Umgebung (fehlt das Passwort → still überspringen, Pipeline läuft weiter):
  BSKY_APP_PASSWORD  App-Passwort (Secret; Bluesky → Einstellungen → App-Passwörter)
  BSKY_HANDLE        Konto (Variable, Default siehe build_site.BSKY_STANDARD)
  BSKY_PDS           Server des Kontos (Default https://bsky.social)
  KNALL_URL          öffentliche Adresse der Seite
  KNALL_SITE_DIR     gebaute Seite mit den Infokarten (Default _site)
"""
import datetime as dt
import io
import os
import pathlib
import re
import sys

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from build_site import (alle_artikel, bsky_handle, ressort_name, safe_url, site_url,  # noqa: E402
                        slugs_fuer, teaser, zerlegen)
import infokarte  # noqa: E402

TAGE_ZURUECK = 2      # verpasste Läufe nachholen; Doppelte erkennt der Feed-Abgleich
MAX_POSTS = 5
MAX_ZEICHEN = 300     # Bluesky zählt Grapheme; Codepoints ≥ Grapheme → sicher
MAX_BILD = 1_000_000  # Bluesky-Grenze für Vorschaubilder
TIMEOUT = 20


def hashtags(ressort):
    """"Alle gleich" → ["#Knall", "#AlleGleich"]; nur Buchstaben/Ziffern."""
    tags = ["#Knall"]
    wort = "".join(w[:1].upper() + w[1:] for w in re.findall(r"[\wÄÖÜäöüß]+", str(ressort or "")))
    if wort and f"#{wort}" not in tags:
        tags.append(f"#{wort}")
    return tags


def post_text(titel, text, tags):
    """Titel, Teaser, Hashtags — Teaser wird an der Wortgrenze gekürzt."""
    fuss = " ".join(tags)
    rest = MAX_ZEICHEN - len(titel) - len(fuss) - 4
    if rest < 40:
        text = ""
    elif len(text) > rest:
        text = text[: rest - 2].rsplit(" ", 1)[0].rstrip(",;:–-") + " …"
    teile = [titel[: MAX_ZEICHEN - len(fuss) - 2]] + ([text] if text else []) + [fuss]
    return "\n\n".join(teile)


def facetten(text, tags):
    """Hashtag-Facetten mit UTF-8-Byte-Positionen (so verlangt es Bluesky)."""
    roh = text.encode("utf-8")
    out, ab = [], 0
    for tag in tags:
        b = tag.encode("utf-8")
        i = roh.find(b, ab)
        if i < 0:
            continue
        ab = i + len(b)
        out.append({"index": {"byteStart": i, "byteEnd": ab},
                    "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": tag[1:]}]})
    return out


def artikel(base, heute):
    grenze = (heute - dt.timedelta(days=TAGE_ZURUECK)).isoformat()
    alle = alle_artikel()
    slugs = slugs_fuer(alle)
    items = []
    for stem, meta, body in reversed(alle):   # älteste zuerst
        if str(meta.get("datum", ""))[:10] < grenze:
            continue
        titel, absaetze, _ = zerlegen(meta, body)
        items.append({"slug": slugs[stem], "titel": titel, "teaser": teaser(absaetze),
                      "url": f"{base}{slugs[stem]}/", "ressort": ressort_name(meta.get("ressort"))})
    return items


def bild_bytes(pfad):
    """Infokarte als PNG; zu groß → JPEG (Pillow). None, wenn nichts passt."""
    if not pfad.is_file():
        return None, None
    daten = pfad.read_bytes()
    if len(daten) <= MAX_BILD:
        return daten, "image/png"
    try:
        from PIL import Image
        for q in (85, 70, 55):
            buf = io.BytesIO()
            Image.open(pfad).convert("RGB").save(buf, "JPEG", quality=q, optimize=True)
            if buf.tell() <= MAX_BILD:
                return buf.getvalue(), "image/jpeg"
    except Exception as exc:   # noqa: BLE001 — dann eben ohne Bild
        print(f"Bluesky: Bild {pfad.name} nicht umwandelbar ({type(exc).__name__})")
    return None, None


class Bluesky:
    def __init__(self, pds, handle, passwort):
        self.pds = pds.rstrip("/")
        r = requests.post(f"{self.pds}/xrpc/com.atproto.server.createSession",
                          json={"identifier": handle, "password": passwort}, timeout=TIMEOUT)
        r.raise_for_status()
        s = r.json()
        self.did, self.kopf = s["did"], {"Authorization": f"Bearer {s['accessJwt']}"}

    def gepostete_links(self, limit=100):
        r = requests.get(f"{self.pds}/xrpc/app.bsky.feed.getAuthorFeed", headers=self.kopf,
                         params={"actor": self.did, "limit": limit, "filter": "posts_no_replies"},
                         timeout=TIMEOUT)
        r.raise_for_status()
        links = set()
        for f in r.json().get("feed", []):
            ext = ((f.get("post") or {}).get("record") or {}).get("embed", {}).get("external") or {}
            if ext.get("uri"):
                links.add(ext["uri"])
        return links

    def bild_hochladen(self, daten, typ):
        r = requests.post(f"{self.pds}/xrpc/com.atproto.repo.uploadBlob", data=daten,
                          headers={**self.kopf, "Content-Type": typ}, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()["blob"]

    def posten(self, record):
        r = requests.post(f"{self.pds}/xrpc/com.atproto.repo.createRecord", headers=self.kopf,
                          json={"repo": self.did, "collection": "app.bsky.feed.post", "record": record},
                          timeout=TIMEOUT)
        r.raise_for_status()
        return r.json().get("uri")


def record_fuer(a, thumb=None, jetzt=None):
    tags = hashtags(a["ressort"])
    text = post_text(a["titel"], a["teaser"], tags)
    ext = {"uri": a["url"], "title": a["titel"], "description": a["teaser"]}
    if thumb:
        ext["thumb"] = thumb
    jetzt = jetzt or dt.datetime.now(dt.timezone.utc)
    return {"$type": "app.bsky.feed.post", "text": text, "langs": ["de"],
            "createdAt": jetzt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{jetzt.microsecond // 1000:03d}Z",
            "facets": facetten(text, tags),
            "embed": {"$type": "app.bsky.embed.external", "external": ext}}


def main():
    passwort = os.environ.get("BSKY_APP_PASSWORD", "").strip()
    handle = bsky_handle()
    base = site_url()
    if not (passwort and handle and base):
        print("Bluesky: nicht eingerichtet — übersprungen")
        return 0
    pds = safe_url(os.environ.get("BSKY_PDS")) or "https://bsky.social"
    site_dir = pathlib.Path(os.environ.get("KNALL_SITE_DIR") or ROOT / "_site")
    items = artikel(base, dt.date.today())
    if not items:
        print("Bluesky: keine neuen Artikel")
        return 0
    try:
        bs = Bluesky(pds, handle, passwort)
        schon = bs.gepostete_links()
    except requests.RequestException as exc:
        print(f"::warning::Bluesky: Anmeldung/Feed fehlgeschlagen ({type(exc).__name__})")
        return 1
    neu = [a for a in items if a["url"] not in schon][:MAX_POSTS]
    fehler = 0
    for a in neu:
        try:
            daten, typ = bild_bytes(site_dir / a["slug"] / infokarte.DATEI)
            thumb = bs.bild_hochladen(daten, typ) if daten else None
            print(f"Bluesky: gepostet {a['slug']} → {bs.posten(record_fuer(a, thumb))}")
        except requests.RequestException as exc:
            fehler += 1
            print(f"::warning::Bluesky: {a['slug']} fehlgeschlagen ({type(exc).__name__})")
    print(f"Bluesky: {len(neu) - fehler} neu, {len(items) - len(neu)} übersprungen")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
