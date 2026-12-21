import json
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import publish  # noqa: E402
import video  # noqa: E402


def art(stem, datum, score=None, slug=None):
    meta = {"datum": datum, "slug": slug or stem}
    if score is not None:
        meta["score"] = score
    return (stem, meta, "Titel\n\nText.")


def test_top_artikel_hoechster_score_des_tages():
    liste = [art("a", "2026-12-21", 5), art("b", "2026-12-21", 9),
             art("c", "2026-12-20", 99), art("d", "2026-12-21")]
    assert video.top_artikel(liste, "2026-12-21")[0] == "b"


def test_top_artikel_gleichstand_erster_und_leer():
    liste = [art("a", "2026-12-21", 3), art("b", "2026-12-21", 3)]
    assert video.top_artikel(liste, "2026-12-21")[0] == "a"
    assert video.top_artikel(liste, "2026-12-22") is None


def test_folien_titel_dann_ein_satz_pro_folie():
    f = video.folien("Große Schlagzeile", ["Erster Satz. Zweiter Satz am 1. Januar.", "Dritter!"])
    assert f == [("titel", "Große Schlagzeile"), ("satz", "Erster Satz."),
                 ("satz", "Zweiter Satz am 1. Januar."), ("satz", "Dritter!")]


def test_sprechtext_ohne_anfuehrungszeichen_und_striche():
    assert video.sprechtext("„Mieten“ – zu hoch / teuer") == "Mieten , zu hoch teuer"


def test_beschreibung_mit_link_quellen_ki_hinweis():
    meta = {"slug": "x-y", "ressort": "alle-gleich",
            "quellen": [{"medium": "Taz"}, {"medium": "Taz"}, {"medium": "ND"}]}
    t = video.beschreibung("Titel", meta, "https://knall.example/")
    assert "https://knall.example/x-y/" in t
    assert "Quellen: Taz, ND" in t
    assert "KI-generiert" in t and "https://knall.example/ueber/" in t
    assert "#AlleGleich" in t


def test_ffmpeg_ueberblendungen_und_laenge():
    cmd = video.ffmpeg_befehl(["a.txt", "b.txt", "c.txt"], [2.0, 3.0, 4.0], "t.wav", "o.mp4")
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "offset=2.000" in graph and "offset=5.000" in graph
    assert cmd[cmd.index("-t") + 1] == "9.000"
    # jede Folie außer der letzten läuft um die Überblendung länger
    assert f"trim=duration={2.0 + video.UEBERGANG:.3f}" in graph
    assert "trim=duration=4.000" in graph


def test_wort_dauern_verteilt_sprechzeit():
    z = video.wort_dauern([2, 0, 6], 0.5, 4.5, 5.0)
    assert z == [1.5, 0.0, 3.5]
    assert sum(z) == 5.0
    assert video.wort_dauern([0, 0], 0, 1, 2.0) == [2.0, 0.0]


def test_bildliste_letztes_bild_doppelt(tmp_path):
    p = video.bildliste([("a.png", 1.0), ("b.png", 0.5)], tmp_path / "l.txt")
    zeilen = p.read_text().splitlines()
    assert zeilen == ["file 'a.png'", "duration 1.000", "file 'b.png'", "duration 0.500", "file 'b.png'"]


def test_folien_zeichnen(tmp_path):
    p = tmp_path / "f.png"
    video.folie_zeichnen("satz", "Ein ziemlich langer Satz " * 12, "Kohle", "KI-generiert", 1, 3, p, aktiv=5)
    video.outro_zeichnen("Kohle", "KI-generiert", "knall.example", ["Taz"], tmp_path / "o.png")
    from PIL import Image
    assert Image.open(p).size == (1080, 1920)


def test_ueberspringt_ohne_ffmpeg(monkeypatch, capsys):
    monkeypatch.setattr(video.shutil, "which", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["video.py"])
    video.main()
    assert "übersprungen" in capsys.readouterr().out


def test_quellen_score(tmp_path, monkeypatch):
    monkeypatch.setattr(publish, "ROOT", tmp_path)
    d = tmp_path / "sources" / "2026-12-21"
    d.mkdir(parents=True)
    (d / "a.json").write_text(json.dumps({"score": 4}))
    (d / "b.json").write_text(json.dumps({"score": 7.5}))
    assert publish.quellen_score({"artikel_ids": ["a", "b", "fehlt"]}, "2026-12-21") == 7.5
    assert publish.quellen_score({}, "2026-12-21") == 0
