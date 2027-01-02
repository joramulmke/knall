"""Externe Links, Bluesky-Videos und Sprachkorrektur."""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import pytest  # noqa: E402
import requests  # noqa: E402
import bsky_videos  # noqa: E402
import build_site  # noqa: E402

BASE = "https://knall.example/"
DID = "did:plc:abc"


def post(slug, rkey="p1", playlist="https://video.bsky.app/watch/did%3Aplc%3Aabc/bafy1/playlist.m3u8", **extra):
    return {"post": {"uri": f"at://{DID}/app.bsky.feed.post/{rkey}",
                     "record": {"facets": [{"features": [
                         {"$type": "app.bsky.richtext.facet#link", "uri": f"{BASE}{slug}/"}]}]},
                     "embed": {"$type": "app.bsky.embed.video#view", "playlist": playlist}}, **extra}


def test_videos_zuordnen_nur_eigene_und_gueltige():
    feed = [post("eins", "neu"), post("eins", "alt"), post("zwei", playlist="https://boese.example/x.m3u8"),
            post("drei", reason={"$type": "repost"})]
    videos = bsky_videos.zuordnen(feed, BASE)
    assert [(v["slug"], v["post"]) for v in videos] == [("eins", "neu"), ("eins", "alt")]
    assert videos[0]["url"] == f"https://bsky.app/profile/{DID}/post/neu"
    assert bsky_videos.je_artikel(videos, {})["eins"]["post"] == "neu"
    assert bsky_videos.je_artikel(videos, {"eins": "neu"})["eins"]["post"] == "alt"
    assert bsky_videos.je_artikel(videos[:1], {"eins": "neu"}) == {}


def test_videos_ohne_bluesky_gilt_letzter_stand(monkeypatch, tmp_path):
    def kaputt(handle):
        raise requests.ConnectionError
    alt = bsky_videos.zuordnen([post("eins")], BASE)
    (tmp_path / bsky_videos.DATEI).write_text(json.dumps(alt), encoding="utf-8")
    monkeypatch.setattr(bsky_videos, "feed_lesen", kaputt)
    assert bsky_videos.laden("h", BASE, tmp_path, tmp_path) == alt
    assert bsky_videos.laden("h", BASE, tmp_path, tmp_path / "fehlt") == []
    assert bsky_videos.laden("h", "", tmp_path, tmp_path) == []


@pytest.fixture(scope="module")
def seite(tmp_path_factory):
    """Ganze Seite mit zwei Videos bauen (ohne Infokarten, ohne Netz)."""
    ziel = tmp_path_factory.mktemp("site")
    alle = build_site.alle_artikel()
    slugs = list(build_site.slugs_fuer(alle).values())
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("KNALL_URL", BASE)
        mp.setattr(build_site, "karte_bauen", lambda *a: None)
        mp.setattr(bsky_videos, "feed_lesen", lambda h: [post(s, f"p{i}") for i, s in enumerate(slugs[2:14])])
        mp.setattr(sys, "argv", ["build_site.py", str(ziel / "index.html")])
        build_site.main()
    return ziel, slugs


def test_externe_links_oeffnen_in_neuem_tab(seite):
    ziel, _ = seite
    for datei in ziel.rglob("*.html"):
        for tag in re.findall(r'<a [^>]*href="https?://[^>]*>', datei.read_text(encoding="utf-8")):
            assert 'target="_blank"' in tag and "noopener" in tag, f"{datei}: {tag}"


def test_video_auf_artikelseite_und_startseite(seite):
    ziel, slugs = seite
    start = (ziel / "index.html").read_text(encoding="utf-8")
    assert start.count('data-video="') == build_site.MAX_KARUSSELL
    mit = (ziel / slugs[2] / "index.html").read_text(encoding="utf-8")
    ohne = (ziel / slugs[0] / "index.html").read_text(encoding="utf-8")
    assert mit.count('data-video="') == 1 and "player/player.js" in mit
    assert "data-video" not in ohne and "player/player.js" not in ohne
    # Vor dem Klick lädt nichts von Bluesky: keine src/href-Einbindung, nur Links
    for html in (start, mit):
        assert not re.search(r'<(?:img|script|link|iframe|video|source)[^>]*bsky\.', html)
    assert (ziel / "player" / build_site.HLS).is_file()


def test_sprachkorrektur_behebt_echten_fehler(monkeypatch):
    import ki_client
    import router
    from sprache_testen import FAELLE, bewerten
    fall = json.loads(FAELLE.read_text(encoding="utf-8"))[0]
    assert bewerten(fall, fall["artikel"], [])        # unkorrigiert: durchgefallen
    alt = "Ab heute zahlen die über 10 000 Beschäftigten beim Deutschen Roten Kreuz in Sachsen 3,5 % mehr Lohn."
    monkeypatch.setattr(ki_client, "llm_json", lambda p, **k: {"befunde": [
        {"satz": alt, "problem": "rollen", "neu": alt.replace("zahlen", "bekommen")}]})
    text, _, angewendet = router.sprachkorrektur(fall["artikel"], fall["quelle"])
    assert len(angewendet) == 1 and not bewerten(fall, text, [])


@pytest.mark.parametrize("befunde", [
    None, "kaputt", ["x"], [{"satz": "Gibt es nicht.", "neu": "Egal."}],
    [{"satz": "Der Satz steht hier.", "neu": ""}], [{"satz": "Der Satz steht hier.", "neu": "A\nB"}],
    [{"satz": "Knaller: 3 Euro", "neu": "Knaller: 4 Euro"}],
])
def test_sprachkorrektur_uebergeht_unbrauchbares(befunde):
    from router import sprachbefunde_anwenden
    text = "Titel\nKnaller: 3 Euro\n\nDer Satz steht hier."
    assert sprachbefunde_anwenden(text, befunde) == (text, [])
