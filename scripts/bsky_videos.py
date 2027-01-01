"""
bsky_videos.py — Ordnet die Videos des eigenen Bluesky-Kontos den Artikeln zu.

Der Build liest die öffentlichen Video-Posts (ohne Anmeldung) und merkt sich
je Artikel die Adresse des Videos. Auf der Seite steht nur ein Vorschaubild
von Knall selbst; erst ein Klick lädt das Video von Bluesky (site/player/).

Ist Bluesky beim Build nicht erreichbar, gilt der letzte gespeicherte Stand
(site/videos.json). Gelöschte Posts verschwinden beim nächsten Build.

Einen Post ausblenden: im Frontmatter des Artikels
  video_ausblenden: "<letzter Teil der Post-Adresse>"
"""
import json
import re

import requests

API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
TIMEOUT = 15
VERSUCHE = 2
MAX_SEITEN = 50            # je 100 Posts
DATEI = "videos.json"
# Nur diese Adressen kommen in die Seite (die Antwort der API ist fremder Inhalt)
PLAYLIST_RX = re.compile(r"^https://video\.bsky\.app/watch/[A-Za-z0-9%:._-]+/[a-z0-9]+/playlist\.m3u8$")
URI_RX = re.compile(r"^at://(did:[a-z]+:[A-Za-z0-9._:%-]+)/app\.bsky\.feed\.post/([A-Za-z0-9._~-]+)$")


def _links(record):
    for facet in record.get("facets") or []:
        for feat in facet.get("features") or []:
            if feat.get("$type") == "app.bsky.richtext.facet#link":
                yield str(feat.get("uri") or "")


def zuordnen(feed, base):
    """Feed (neueste zuerst) → [{"slug", "post", "playlist"}], je Artikel der neueste Post."""
    out = []
    for eintrag in feed:
        post = eintrag.get("post") or {}
        embed = post.get("embed") or {}
        uri = URI_RX.match(str(post.get("uri") or ""))
        playlist = str(embed.get("playlist") or "")
        if eintrag.get("reason") or embed.get("$type") != "app.bsky.embed.video#view" \
                or not uri or not PLAYLIST_RX.match(playlist):
            continue
        slug = next((u[len(base):].strip("/") for u in _links(post.get("record") or {})
                     if u.startswith(base)), "")
        if slug:
            out.append({"slug": slug, "post": uri.group(2), "playlist": playlist,
                        "url": f"https://bsky.app/profile/{uri.group(1)}/post/{uri.group(2)}"})
    return out


def feed_lesen(handle):
    """Alle eigenen Video-Posts, neueste zuerst."""
    feed, cursor = [], None
    for _ in range(MAX_SEITEN):
        params = {"actor": handle, "limit": 100, "filter": "posts_with_video"}
        if cursor:
            params["cursor"] = cursor
        r = requests.get(API, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        daten = r.json()
        feed += daten["feed"]
        cursor = daten.get("cursor")
        if not cursor:
            break
    return feed


def laden(handle, base, ziel, reserve):
    """Liste wie zuordnen(); schreibt sie nach ziel/videos.json. Ohne Konto
    oder öffentliche Adresse: keine Videos (lokale Vorschau)."""
    if not (handle and base):
        return []
    for versuch in range(1, VERSUCHE + 1):
        try:
            videos = zuordnen(feed_lesen(handle), base)
            (ziel / DATEI).write_text(json.dumps(videos, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            return videos
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"::warning::Bluesky-Videos: Versuch {versuch} fehlgeschlagen ({type(exc).__name__})")
    try:
        return json.loads((reserve / DATEI).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def je_artikel(videos, ausgeblendet):
    """→ {slug: video}, Reihenfolge wie im Feed. ausgeblendet = {slug: post}."""
    out = {}
    for v in videos:
        if ausgeblendet.get(v["slug"]) != v["post"]:
            out.setdefault(v["slug"], v)
    return out
