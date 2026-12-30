"""
publish.py — Übernimmt freigegebene Entwürfe nach published/ als Markdown.

Veröffentlicht wird nur, was ALLE Stufen eindeutig bestanden hat
(ampel_final == "gruen" UND freigabe_final is True) — doppelte Absicherung
zusätzlich zum Pipeline-State.
"""
import json
import datetime
import pathlib
import re
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent

UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})


def slugify(text, fallback="artikel"):
    t = unicodedata.normalize("NFKD", str(text or "").translate(UMLAUTE))
    t = t.encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:60].strip("-")
    return t or fallback


def unique_path(base):
    path = base
    n = 2
    while path.exists():
        path = base.with_name(f"{base.stem}-{n}{base.suffix}")
        n += 1
    return path


def quellen_score(cluster, tag):
    """Höchster Vorbewertungs-Score der Quellen (score.py) — wählt u. a. den
    Artikel fürs Tagesvideo."""
    werte = []
    for aid in cluster.get("artikel_ids") or []:
        p = ROOT / "sources" / tag / f"{aid}.json"
        try:
            werte.append(float(json.loads(p.read_text(encoding="utf-8")).get("score") or 0))
        except (OSError, ValueError, AttributeError):
            continue
    return max(werte, default=0)


def main():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from common import run_day, work_days
    from build_site import alle_artikel, knaller_abtrennen, slug_waehlen, slugs_fuer, zerlegen
    today = run_day()  # Veröffentlichungsdatum = heute, auch für Nachzügler von gestern
    (ROOT / "published").mkdir(exist_ok=True)
    count = 0
    # Belegte Adressen (inkl. Altbestand ohne slug:) — neue Artikel nehmen nie eine davon
    belegt = set(slugs_fuer(alle_artikel()).values())
    dpaths = [p for day in work_days() for p in sorted((ROOT / "drafts").glob(f"{day}-draft-*.json"))]
    for dpath in dpaths:
        draft = json.loads(dpath.read_text(encoding="utf-8"))
        if draft.get("stage") != "freigegeben":
            continue  # u. a. "veroeffentlicht" → nie doppelt
        if draft.get("ampel_final") != "gruen" or draft.get("freigabe_final") is not True:
            print(f"::warning::{dpath.name} hat keine vollstaendige Freigabe — NICHT veroeffentlicht")
            continue
        cluster = draft.get("cluster", {})
        out = unique_path(ROOT / "published" / f"{today}-{slugify(cluster.get('thema'))}.md")
        # Nur Originalartikel mit ihrer Original-URL (kein Google-News-Link)
        quellen = [{"titel": q.get("titel"), "url": q.get("url"), "medium": q.get("medium")}
                   for q in draft.get("quellen_meta", [])
                   if str(q.get("url") or "").startswith(("http://", "https://"))
                   and "news.google.com" not in str(q.get("url"))]
        if not quellen:
            print(f"::warning::{dpath.name} hat keine Original-Quelle — NICHT veroeffentlicht")
            continue
        meta = {
            "datum": today,
            "thema": cluster.get("thema"),
            "ressort": cluster.get("ressort"),
            "quellen": quellen,
            "ki2_ampel": draft.get("ki2_endampel"),
            "ki3": (draft.get("ki3_validierung") or {}).get("entscheidung"),
            "ki3_nachbesserung": bool(draft.get("ki3_nachbesserung")),
            "ki_generiert": True,
            "score": quellen_score(cluster, draft.get("tag") or today),
        }
        # Knaller-Zeile (geprüft wie der Titel) aus dem Text in die Metadaten
        body, knaller = knaller_abtrennen(draft["text"].strip())
        if knaller:
            meta["knaller"] = knaller
        # Adresse der Artikelseite: einmal vergeben, danach fest im Frontmatter
        meta["slug"] = slug_waehlen(zerlegen(meta, body)[0], cluster.get("thema"), today, belegt)
        belegt.add(meta["slug"])
        if draft.get("tag") and draft["tag"] != today:
            meta["entstanden"] = draft["tag"]
        # JSON-Werte sind gültiges YAML → keine kaputten Frontmatter durch ':' o. ä.
        frontmatter = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items())
        quellen_md = "\n".join(
            f"- [{q['titel'] or q['url']}]({q['url']})" + (f" — {q['medium']}" if q.get("medium") else "")
            for q in quellen)
        out.write_text(
            f"---\n{frontmatter}\n---\n\n{body}\n\n"
            f"Quellen:\n{quellen_md}\n\n"
            f"_Automatisiert mit KI erstellt und maschinell geprüft (KI-Faktenprüfung, Rechtsprüfung, Zahlen-/Namens-/Plagiatscheck)._\n",
            encoding="utf-8",
        )
        draft["stage"] = "veroeffentlicht"
        draft["published_file"] = out.name
        dpath.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        count += 1
        print(f"veroeffentlicht: {out.name}")
    print(f"publish fertig: {count} Artikel")


if __name__ == "__main__":
    main()
