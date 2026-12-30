"""Bluesky-Posts und Google-News-Teile von build_site — offline geprüft."""
import datetime as dt
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import bluesky  # noqa: E402
import build_site  # noqa: E402


def test_hashtags():
    assert bluesky.hashtags("Alle gleich") == ["#Knall", "#AlleGleich"]
    assert bluesky.hashtags("Die Woche") == ["#Knall", "#DieWoche"]
    assert bluesky.hashtags("") == ["#Knall"]


def test_text_laenge_und_facetten():
    tags = bluesky.hashtags("Wohnen")
    lang = "Mieterinnen protestieren vor dem Neuen Rathaus gegen Mietwucher. " * 10
    t = bluesky.post_text("Stadtrat lehnt 30 Stellen ab – Mieter bleiben allein", lang, tags)
    assert len(t) <= bluesky.MAX_ZEICHEN
    assert t.endswith("#Knall #Wohnen") and " …" in t
    f = bluesky.facetten(t, tags)
    roh = t.encode()
    assert [roh[x["index"]["byteStart"]:x["index"]["byteEnd"]].decode() for x in f] == tags
    assert f[1]["features"][0]["tag"] == "Wohnen"


def test_record():
    a = {"slug": "x", "titel": "Titel", "teaser": "Teaser.", "url": "https://k.example/x/",
         "ressort": "Kohle"}
    r = bluesky.record_fuer(a, thumb={"$type": "blob"}, jetzt=dt.datetime(2026, 1, 2, 3, 4, 5, 6000))
    assert r["langs"] == ["de"] and r["createdAt"] == "2026-01-02T03:04:05.006Z"
    assert r["embed"]["external"]["uri"] == "https://k.example/x/"
    assert r["embed"]["external"]["thumb"] == {"$type": "blob"}


def test_bild_gross_wird_jpeg(tmp_path):
    from PIL import Image
    import os
    p = tmp_path / "k.png"
    Image.frombytes("RGB", (1200, 900), os.urandom(1200 * 900 * 3)).save(p)
    assert p.stat().st_size > bluesky.MAX_BILD
    daten, typ = bluesky.bild_bytes(p)
    assert typ == "image/jpeg" and len(daten) <= bluesky.MAX_BILD
    assert bluesky.bild_bytes(tmp_path / "fehlt.png") == (None, None)


def test_ohne_einrichtung_still(monkeypatch, capsys):
    monkeypatch.delenv("BSKY_APP_PASSWORD", raising=False)
    assert bluesky.main() == 0
    assert "übersprungen" in capsys.readouterr().out


def test_bsky_handle(monkeypatch):
    monkeypatch.delenv("BSKY_HANDLE", raising=False)
    assert build_site.bsky_handle() == "knall.ai.joram.eu"
    monkeypatch.setenv("BSKY_HANDLE", "@Knall-News.bsky.social")
    assert build_site.bsky_handle() == "knall-news.bsky.social"
    monkeypatch.setenv("BSKY_HANDLE", "kein handle<>")
    assert build_site.bsky_handle() == ""
    block = build_site.mastodon_block("x.example")
    assert "bsky.app/profile/x.example" in block and "@x.example@bsky.brid.gy" in block
    assert build_site.mastodon_block("") == ""


def test_news_sitemap_nur_48_stunden():
    jetzt = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.timezone.utc)
    artikel = [("neu", {"datum": "2026-12-21"}, "Neu & <frisch>"),
               ("gestern", {"datum": "2026-12-20"}, "Gestern"),
               ("alt", {"datum": "2026-12-18"}, "Alt")]
    x = build_site.news_sitemap("https://k.example/", artikel, jetzt)
    assert "https://k.example/neu/" in x and "https://k.example/gestern/" in x
    assert "/alt/" not in x
    assert "Neu &amp; &lt;frisch&gt;" in x
    assert 'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"' in x


def test_ueber_reserviert():
    assert "ueber" in build_site.SLUG_RESERVIERT
    assert build_site.gueltiger_slug("ueber") == ""


def _artikel(slug, datum="2026-12-21", score=0):
    return {"slug": slug, "titel": "Leipzig streicht 300 Stellen", "teaser": "Der Stadtrat " * 20,
            "url": f"https://knall.example/{slug}/", "ressort": "Kohle", "datum": datum, "score": score}


def test_video_record_link_im_text():
    a = _artikel("leipzig")
    blob = {"$type": "blob", "ref": {"$link": "x"}, "mimeType": "video/mp4", "size": 1}
    r = bluesky.record_fuer(a, video=blob, jetzt=dt.datetime(2026, 12, 21, tzinfo=dt.timezone.utc))
    assert r["embed"]["$type"] == "app.bsky.embed.video"
    assert r["embed"]["video"] is blob and r["embed"]["aspectRatio"] == {"width": 1080, "height": 1920}
    assert len(r["text"]) <= bluesky.MAX_ZEICHEN and a["url"] in r["text"]
    roh = r["text"].encode("utf-8")
    link = [f for f in r["facets"] if f["features"][0]["$type"].endswith("#link")][0]
    assert roh[link["index"]["byteStart"]:link["index"]["byteEnd"]].decode() == a["url"]
    tags = [f for f in r["facets"] if f["features"][0]["$type"].endswith("#tag")]
    assert [roh[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode() for f in tags] == ["#Knall", "#Kohle"]


def test_video_artikel_bester_neuer_von_heute():
    neu = [_artikel("a", score=3), _artikel("b", score=8), _artikel("c", "2026-12-20", 99)]
    assert bluesky.video_artikel(neu, "2026-12-21")["slug"] == "b"
    assert bluesky.video_artikel(neu, "2026-12-22") is None


def test_gepostete_links_auch_aus_video_posts(monkeypatch):
    feed = {"feed": [
        {"post": {"record": {"embed": {"external": {"uri": "https://k/a/"}}}}},
        {"post": {"record": {"embed": {"$type": "app.bsky.embed.video"}, "facets": [
            {"features": [{"$type": "app.bsky.richtext.facet#link", "uri": "https://k/b/"}]},
            {"features": [{"$type": "app.bsky.richtext.facet#tag", "tag": "Knall"}]}]}}}]}

    class Antwort:
        def raise_for_status(self):
            pass

        def json(self):
            return feed
    monkeypatch.setattr(bluesky.requests, "get", lambda *a, **k: Antwort())
    bs = object.__new__(bluesky.Bluesky)
    bs.pds, bs.did, bs.kopf = "https://pds", "did:x", {}
    assert bs.gepostete_links() == {"https://k/a/", "https://k/b/"}
