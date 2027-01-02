"""
router.py — Orchestrator: KI1 schreiben → Regex-Gate → Sprachkorrektur → KI2 prüfen →
Sonderprüfungen → Ampel-Route → KI3 legal.

Kernregeln (keine menschliche Freigabe → fail-closed):
- Nur KI2 vergibt grün, und nur wenn safety.ki2_verdict() das Protokoll
  als vollständig und eindeutig "gruen" bestätigt. Alles andere = rot.
- Jede Gelb-Korrektur führt zurück vor KI2 (max. 2 Runden, dann rot).
- Rot mit sauberem Protokoll (einzelne Sätze/Titel beanstandet) bekommt
  bis zu MAX_ROT_ROUNDS Korrekturen durch KI1 mit eigenem, vorsichtigem
  Prompt (prompts/ki1_korrektur.txt): nur die beanstandeten Sätze werden
  ersetzt oder gestrichen, alles andere bleibt technisch unverändert.
  Danach wieder volle KI2-Prüfung und Sonderprüfungen.
- Sonderprüfungen laufen IMMER, auch nach grün.
- Sprachkorrektur (prompts/ki1_sprache.txt): läuft einmal je Artikel VOR KI2
  und sucht nur kaputte oder sinnverdrehte Sätze. Was sie ändert, läuft
  danach durch alle Prüfungen; selbst freigeben kann sie nichts.
- Regex-Gate läuft nach JEDER Textänderung (KI1-Entwurf, Gelb-Korrektur,
  KI3-Ersatzformulierung) — nicht nur nach dem ersten Entwurf.
- Quellen sind ausschließlich Originalartikel (Volltext + Original-URL aus
  fulltext.py); reine Teaser werden nie als Quelle verwendet.
- KI3: nur eindeutige "freigabe" wird veröffentlicht. "stopp" oder
  unklares Urteil → rejected, endgültig, ohne neue Schleife.
  "nachbesserung" → Ersatzformulierungen müssen ALLE greifen; danach
  EINE erneute Prüfung (KI2 + Sonderprüfungen + KI3). Nur wenn alle drei
  bestehen → veröffentlichen, sonst rejected. Kein zweiter Durchlauf.

Fortsetzbar (Resume): Jeder Entwurf drafts/<tag>-draft-<n>.json trägt
seinen Stand im Feld "stage":
  geschrieben → gruen → freigegeben → veroeffentlicht   (Erfolgsweg)
  abgelehnt                                              (endgültig)
  fehler (+ "fehler_in": write|evaluate|legal)            (wird wiederholt)
Ein erneuter Lauf (drafts/ + sources/ kommen aus dem Actions-Cache)
überspringt Erledigtes und wiederholt nur Fehler/Offenes — zuerst die
offenen Entwürfe von GESTERN, dann die von heute (common.work_days()).
Inhaltliche Ablehnungen werden NIE wiederholt.
"""
import os
import json
import re
import sys
import datetime
import pathlib
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
DRAFTS = ROOT / "drafts"
REJECTED = ROOT / "rejected"
# Privates Fehler-Archiv: abgelehnte Artikel VOLLSTÄNDIG (Text, alle Fassungen,
# alle Prüfprotokolle, Quelltexte) — nur im verschlüsselten Actions-Cache,
# nie im Repo. Zum späteren Auswerten (scripts/archiv_auswerten.py).
ARCHIV = ROOT / "archiv" / "abgelehnt"
MAX_GELB_ROUNDS = 2
# Rot von KI2 (Fakt-Verstoß in einzelnen Sätzen/Titel): so viele Korrekturrunden
# durch KI1 mit anschließender voller KI2-Prüfung; 0 = sofort ablehnen
MAX_ROT_ROUNDS = int(os.environ.get("KNALL_MAX_ROT_RUNDEN") or 2)
MAX_REGEX_ROUNDS = 2


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def draft_path(today, idx):
    return DRAFTS / f"{today}-draft-{idx}.json"


def load_drafts():
    """Entwürfe von gestern und heute, gestern zuerst. Rückgabe (tag, pfad, entwurf)."""
    from common import work_days
    out = []
    for day in work_days():
        for p in sorted(DRAFTS.glob(f"{day}-draft-*.json"), key=lambda x: int(x.stem.rsplit("-", 1)[1])):
            out.append((day, p, json.loads(p.read_text(encoding="utf-8"))))
    return out


def needs(draft, stage, fehler_in):
    """Soll diese Stufe den Entwurf (erneut) bearbeiten?"""
    st = draft.get("stage")
    return st == stage or (st == "fehler" and draft.get("fehler_in") == fehler_in)


def redact(draft):
    """Öffentlicher Ablehnungs-Befund OHNE Artikeltext, ohne beanstandete
    Zitate und ohne Namen — abgelehnte Texte dürfen nicht verbreitet werden.
    Der volle Entwurf bleibt nur im (nicht committeten) drafts/ des Laufs."""
    def ki2_kurz(p):
        if not isinstance(p, dict):
            return None
        saetze = []
        for s in p.get("saetze") or []:
            if isinstance(s, dict):
                saetze.append({
                    "satz_nr": s.get("satz_nr"),
                    "befund": s.get("befund"),
                    "pruefposten": [v.get("pruefposten") for v in (s.get("verstoesse") or []) if isinstance(v, dict)],
                })
        return {"ampel": p.get("ampel"), "titel_befund": p.get("titel_befund"), "saetze": saetze}

    def ki3_kurz(r):
        if not isinstance(r, dict):
            return None
        return {"entscheidung": r.get("entscheidung"),
                "risiken": [{"frage": x.get("frage"), "urteil": x.get("urteil")}
                            for x in (r.get("risiken") or []) if isinstance(x, dict)]}

    def special_kurz(s):
        if not isinstance(s, dict):
            return None
        return {"bestaende": s.get("bestaende"),
                "zahlen_fehler": len(s.get("zahlen_fehler") or []),
                "entities_fehler": len(s.get("entities_fehler") or []),
                "plagiat": bool(s.get("plagiat")),
                "injection": bool(s.get("injection")),
                "leer": s.get("leer")}

    def grund_kurz(g):
        g = str(g)
        if g.startswith("systemfehler"):
            return "systemfehler"
        g = re.sub(r"'[^']{0,2000}'", "'…'", g)  # keine LLM-Werte/Zitate
        return g[:200]

    def validierung(v):
        if isinstance(v, list):
            return [validierung(x) for x in v]
        if isinstance(v, dict):
            return {k: ([grund_kurz(g) for g in val] if k == "gruende" and isinstance(val, list) else val)
                    for k, val in v.items()}
        return v

    cluster = draft.get("cluster") or {}
    return {
        "thema": cluster.get("thema"),
        "ressort": cluster.get("ressort"),
        "quellen": [{"titel": q.get("titel"), "url": q.get("url"), "medium": q.get("medium")}
                    for q in draft.get("quellen_meta", [])],
        "quellen_verworfen": len(draft.get("quellen_verworfen") or []),
        "ablehnungsgruende": [grund_kurz(g) for g in draft.get("ablehnungsgruende", [])],
        "abbruch": bool(draft.get("abbruch")),
        "gelb_erschoepft": bool(draft.get("gelb_erschoepft")),
        "rot_korrekturen": len(draft.get("rot_korrekturen") or []),
        "ki2_endampel": draft.get("ki2_endampel"),
        "ki2_validierung": validierung(draft.get("ki2_validierung")),
        "ki2": ki2_kurz(draft.get("ki2_protokoll")),
        "special_checks": special_kurz(draft.get("special_checks")),
        "ki3": ki3_kurz(draft.get("ki3_entscheidung")),
        "ki3_validierung": validierung(draft.get("ki3_validierung")),
        "ki3_nachbesserung": bool(draft.get("ki3_nachbesserung")),
    }


def reject_path(today, name):
    fname = name if name.startswith(today) else f"{today}-{name}"
    return REJECTED / f"{fname}.json"


def verlauf(draft, stufe, **daten):
    """Jede Textfassung und jedes Prüfprotokoll mitschreiben (nur privat:
    redact() übernimmt das Feld nicht)."""
    import datetime as _dt
    eintrag = {"stufe": stufe, "zeit": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
    eintrag.update(daten)
    draft.setdefault("verlauf", []).append(eintrag)


def archivieren(today, name, draft):
    """Abgelehnten Entwurf vollständig ins private Archiv legen — inkl. der
    Quelltexte, damit sich Fehler später nachvollziehen lassen."""
    try:
        rec = dict(draft)
        try:
            rec["quellen_text"], _, _ = sources_from_cluster(draft.get("cluster") or {}, draft.get("tag") or today,
                                                             alt_verwerfen=False)
        except Exception as exc:  # Quellen fehlen (z. B. schon aufgeräumt)
            rec["quellen_text"] = f"(nicht verfuegbar: {exc})"
        rec["archiviert_am"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        fname = name if name.startswith(today) else f"{today}-{name}"
        write_json(ARCHIV / f"{fname}.json", rec)
    except Exception as exc:  # Archiv darf die Pipeline nie aufhalten
        print(f"::warning::Archivieren von {name} fehlgeschlagen: {exc}")


def reject(today, name, draft, grund):
    """Inhaltliche Ablehnung — endgültig. Öffentlich nur der Befund ohne Text,
    privat (Archiv) der vollständige Entwurf."""
    draft["stage"] = "abgelehnt"
    draft["ampel_final"] = "rot"
    draft.setdefault("ablehnungsgruende", []).append(grund)
    write_json(reject_path(today, name), redact(draft))
    archivieren(today, name, draft)
    print(f"  → rejected: {grund}")


def fail(today, name, draft, wo, exc):
    """Technischer Fehler/Tageslimit — wird beim nächsten Lauf wiederholt.
    Öffentlicher Befund wird angelegt und bei späterem Erfolg wieder entfernt."""
    draft["stage"] = "fehler"
    draft["fehler_in"] = wo
    draft["abbruch"] = f"{wo}: {exc}"
    rec = redact(dict(draft, ablehnungsgruende=[f"technischer Fehler in {wo} (wird wiederholt): {exc}"]))
    write_json(reject_path(today, name), rec)
    print(f"  → Fehler in {wo}, wird beim naechsten Lauf wiederholt: {exc}")


def clear_fail(today, name, draft):
    draft.pop("fehler_in", None)
    draft.pop("abbruch", None)
    rp = reject_path(today, name)
    if rp.exists():
        rp.unlink()


def sources_from_cluster(cluster, today, alt_verwerfen=True):
    """Liest die Quelldateien eines Clusters als bereinigten, klar begrenzten
    Quelltext. Nur Originalartikel (Volltext + Original-URL); Teaser ohne
    Original, zu alte Quellen (KNALL_MAX_ALTER_TAGE) und Quellen mit
    Prompt-Injection-Mustern werden verworfen.
    Rückgabe: (quelltext, verworfene_ids, quellen_meta)."""
    from safety import clean_text, injection_hits
    from common import zu_alt, MAX_ALTER_TAGE, medium_kurz
    src_dir = ROOT / "sources" / today
    texts, dropped, meta = [], [], []
    for n, aid in enumerate(cluster.get("artikel_ids", []), start=1):
        path = src_dir / f"{aid}.json"
        if not path.exists():
            continue
        item = json.loads(path.read_text(encoding="utf-8"))
        url = item.get("url_original") or ""
        if not item.get("volltext") or not url:
            print(f"  Quelle {aid} verworfen: kein Originalartikel (nur Teaser)")
            dropped.append(aid)
            continue
        if alt_verwerfen and zu_alt(item, today):
            print(f"  Quelle {aid} verworfen: aelter als {MAX_ALTER_TAGE} Tage")
            dropped.append(aid)
            continue
        title = clean_text(item.get("title", ""))
        body = clean_text(item.get("volltext", ""))
        medium = medium_kurz(clean_text(item.get("medium") or item.get("source_key", "")))
        if injection_hits(title + "\n" + body):
            print(f"  Quelle {aid} verworfen: Anweisungs-Text erkannt (Prompt-Injection?)")
            dropped.append(aid)
            continue
        texts.append(
            f"<quelle nr=\"{n}\">\nTitel: {title}\nMedium: {medium}\n"
            f"URL: {clean_text(url)}\nInhalt: {body}\n</quelle>"
        )
        meta.append({"id": aid, "titel": title, "url": url, "medium": medium,
                     "quelle": item.get("source_key", "")})
    return "\n\n".join(texts), dropped, meta


def fill(template, **kw):
    out = template
    for k, v in kw.items():
        out = out.replace("{{" + k + "}}", v)
    return out


def regex_runden(text, base_prompt, quellen, draft=None, stufe="regex"):
    """Regex-Gate + bis zu MAX_REGEX_ROUNDS billige KI1-Korrekturen.
    Rückgabe (text, rest_findings, runden). Läuft nach JEDER Textänderung."""
    from ki_client import llm_call
    from regex_gate import check
    findings = check(text, quellen)
    rounds = 0
    while findings and rounds < MAX_REGEX_ROUNDS:
        repair_prompt = (
            base_prompt
            + "\n\nDein bisheriger Text:\n<artikel>\n" + text + "\n</artikel>\n\n"
            + "Er enthält Stil- und Formfehler. Korrigiere NUR diese Stellen und antworte mit dem kompletten korrigierten Artikel:\n"
            + "\n".join(f"- {f['regel']}: {f['stelle']}" for f in findings)
        )
        befunde_vorher = findings
        text = llm_call(repair_prompt, model="LARGE").strip()
        findings = check(text, quellen)
        rounds += 1
        if draft is not None:
            verlauf(draft, f"{stufe}-korrektur", runde=rounds, befunde=befunde_vorher, text=text)
    return text, findings, rounds


def write_stage():
    """KI1 schreibt pro Cluster; danach Regex-Gate mit bis zu 2 billigen Korrekturrunden.
    Bereits geschriebene/entschiedene Entwürfe werden übersprungen."""
    from ki_client import llm_call, QuotaExhausted, budget_verfuegbar, MIN_BUDGET_NEUER_ARTIKEL
    from common import work_days
    ki1_tpl = (ROOT / "prompts" / "ki1.txt").read_text(encoding="utf-8")
    jobs = []
    for day in work_days():  # gestern zuerst
        cfile = DRAFTS / f"{day}-curation.json"
        if cfile.exists():
            for idx, cluster in enumerate(json.loads(cfile.read_text(encoding="utf-8")).get("cluster", [])):
                jobs.append((day, idx, cluster))
    for today, idx, cluster in jobs:
        dpath = draft_path(today, idx)
        name = dpath.stem
        draft = json.loads(dpath.read_text(encoding="utf-8")) if dpath.exists() else {}
        if draft and not needs(draft, None, "write"):
            print(f"{name}: bereits '{draft.get('stage')}' — uebersprungen")
            continue
        if budget_verfuegbar() < MIN_BUDGET_NEUER_ARTIKEL:
            # Nicht anfangen, was das Tageskontingent nicht mehr fertig bekommt.
            # Kein Fehler-Befund: der Cluster bleibt offen für den nächsten Lauf.
            print(f"{name}: nur noch {budget_verfuegbar()} Anfragen im Tageskontingent — "
                  f"neue Artikel erst im naechsten Lauf")
            break
        draft.update({"tag": today, "cluster_idx": idx, "cluster": cluster})
        try:
            quellen, dropped, meta = sources_from_cluster(cluster, today)
            draft["quellen_verworfen"] = dropped
            draft["quellen_meta"] = meta
            if not quellen:
                reject(today, name, draft, "keine verwertbaren Quellen")
                write_json(dpath, draft)
                continue
            base_prompt = fill(ki1_tpl, QUELLEN=quellen)
            raw = llm_call(base_prompt, model="LARGE").strip()
            draft.pop("verlauf", None)  # Neuschreiben (Wiederholung nach Fehler) → frischer Verlauf
            verlauf(draft, "ki1-entwurf", text=raw)
            raw, findings, rounds = regex_runden(raw, base_prompt, quellen, draft, "regex")
            draft.update({"text": raw, "regex_rest_findings": findings, "korrekturrunden_regex": rounds,
                          "stage": "geschrieben"})
            clear_fail(today, name, draft)
            write_json(dpath, draft)
        except QuotaExhausted as exc:
            print(f"::error::Free-Tier-Tageslimit erreicht — restliche Cluster beim naechsten Lauf: {exc}")
            fail(today, name, draft, "write", "Free-Tier-Tageslimit")
            write_json(dpath, draft)
            break
        except Exception as exc:
            traceback.print_exc()
            print(f"::error::Cluster {idx} in write_stage fehlgeschlagen: {exc}")
            fail(today, name, draft, "write", exc)
            write_json(dpath, draft)


def gelb_hinweis(ki2_protokoll):
    """Sammelt alle Gelb-Vorschläge aus dem KI2-Protokoll zu einem Korrekturtext."""
    teile = []
    if ki2_protokoll.get("korrekturhinweis_gesamt"):
        teile.append(str(ki2_protokoll["korrekturhinweis_gesamt"]))
    for satz in ki2_protokoll.get("saetze", []) or []:
        if not isinstance(satz, dict):
            continue
        for v in satz.get("verstoesse", []) or []:
            if isinstance(v, dict) and v.get("vorschlag"):
                teile.append(f"Satz {satz.get('satz_nr')}: {v['vorschlag']}")
    if str(ki2_protokoll.get("titel_befund", "")).lower() == "gelb":
        teile.append("Auch der Titel hat einen Stil-Befund: passe ihn an.")
    return " ".join(teile) if teile else "Stil-Anmerkungen der Prüfung beachten."


def rot_stellen(ki2_protokoll, gruende):
    """Die roten Stellen aus dem KI2-Protokoll als Liste von
    {"nr", "text", "gruende"} — oder None, wenn das Protokoll nicht sauber
    ist (Systemfehler, unvollständig, widersprüchlich). Dann gibt es keine
    Korrektur, sondern die Ablehnung. nr 0 = Titel."""
    if gruende or not isinstance(ki2_protokoll, dict):
        return None
    if ki2_protokoll.get("systemfehler") not in (None, "", "null", False):
        return None
    stellen = []
    for satz in ki2_protokoll.get("saetze", []) or []:
        if not isinstance(satz, dict) or str(satz.get("befund", "")).lower() != "rot":
            continue
        try:
            nr = int(satz.get("satz_nr"))
        except (TypeError, ValueError):
            nr = None
        gruende_satz = []
        for v in satz.get("verstoesse", []) or []:
            if isinstance(v, dict):
                gruende_satz.append(f"{v.get('pruefposten', '?')}: {str(v.get('erklaerung') or '').strip()}")
        stellen.append({"nr": nr, "text": str(satz.get("text") or "").strip(),
                        "gruende": "; ".join(gruende_satz) or "Fakt-Verstoß"})
    titel_rot = str(ki2_protokoll.get("titel_befund", "")).lower() == "rot"
    if titel_rot and not any(s["nr"] == 0 for s in stellen):
        stellen.append({"nr": 0, "text": "", "gruende": "Fakt-Verstoß (P10)"})
    return stellen or None


def rot_hinweis(ki2_protokoll, gruende):
    """Korrekturtext (eine Zeile pro roter Stelle) oder None."""
    stellen = rot_stellen(ki2_protokoll, gruende)
    if not stellen:
        return None
    teile = []
    for s in stellen:
        wo = "Titel" if s["nr"] == 0 else f"Satz {s['nr']}"
        teile.append(f"- [{s['nr']}] {wo}" + (f" „{s['text']}“" if s["text"] else "") + " — " + s["gruende"])
    return "\n".join(teile)


def _aufraeumen(text):
    """Nach dem Streichen von Sätzen: doppelte Leerzeichen, verwaiste Punkte
    und leere Absätze entfernen."""
    text = re.sub(r"(?<=[.!?…])[ \t]+\.(?=\s|$)", "", text)
    text = re.sub(r"(?m)^[ \t]*\.[ \t]*", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(z.strip() if not z.strip() else z.rstrip() for z in text.split("\n")).strip()


KNALLER_ZEILE_RX = re.compile(r"^[ \t]*(?:\*\*|__)?knaller(?:\*\*|__)?[ \t]*:", re.I)


def ist_knaller_stelle(stelle, text=None):
    """Beanstandete Stelle = die Zeile "Knaller: …" (Schlagwort fürs Titelbild).
    KI2 zitiert sie mal mit, mal ohne "Knaller:" — mit `text` wird auch der
    bloße Wert erkannt."""
    zitat = str((stelle or {}).get("text") or "").strip()
    if KNALLER_ZEILE_RX.match(zitat):
        return True
    if text and zitat:
        from build_site import knaller_abtrennen
        _, wert = knaller_abtrennen(text)
        kern = zitat.strip("\"'„“”‚‘’«» .!")
        return bool(wert) and kern == wert
    return False


def ohne_knaller(text):
    """Text ohne die Knaller-Zeile (Seite fällt dann auf die Heuristik zurück)."""
    zeilen = [z for z in str(text or "").split("\n") if not KNALLER_ZEILE_RX.match(z)]
    return _aufraeumen("\n".join(zeilen))


def satzweise_ersetzen(text, stellen, ersetzungen):
    """Ersetzt NUR die beanstandeten Stellen. Titel (erste Zeile) und alle
    übrigen Sätze bleiben technisch unverändert. Rückgabe: neuer Text oder
    None, wenn eine Stelle nicht eindeutig anwendbar ist."""
    neu_von = {}
    for e in ersetzungen or []:
        if isinstance(e, dict):
            try:
                neu_von[int(e.get("nr"))] = str(e.get("neu") or "").strip()
            except (TypeError, ValueError):
                continue
    zeilen = text.strip().split("\n", 1)
    titel, rumpf = zeilen[0], (zeilen[1] if len(zeilen) > 1 else "")
    for s in stellen:
        nr = s["nr"]
        if nr is None or nr not in neu_von:
            return None
        neu = neu_von[nr]
        if nr == 0:
            neu = neu.lstrip("#").strip()
            if not neu or "\n" in neu:
                return None  # Titel wird nie gestrichen
            titel = neu
            continue
        if not s["text"] or "\n" in neu:
            return None
        if KNALLER_ZEILE_RX.match(s["text"]) and neu and not KNALLER_ZEILE_RX.match(neu):
            # Ersatz ohne "Knaller:" würde zu einem Absatz im Text
            neu = "Knaller: " + neu
        ergebnis = _ersetze_tolerant(rumpf, s["text"], neu)
        if ergebnis is None:
            return None
        rumpf = ergebnis
    return _aufraeumen(titel + "\n" + rumpf)


def rot_korrektur(text, stellen, quellen):
    """KI1-Korrektur roter Stellen mit eigenem, vorsichtigem Prompt (ohne den
    Boulevard-Teil des Schreibprompts). Zuerst satzweise; lässt sich das nicht
    sauber anwenden, schreibt KI1 den Artikel mit denselben Regeln komplett
    neu. Rückgabe (neuer_text, modus)."""
    from ki_client import llm_call, llm_json
    tpl = (ROOT / "prompts" / "ki1_korrektur.txt").read_text(encoding="utf-8")
    hinweis = rot_hinweis({"saetze": [
        {"satz_nr": s["nr"], "text": s["text"], "befund": "rot",
         "verstoesse": [{"pruefposten": "", "erklaerung": s["gruende"]}]} for s in stellen]}, [])
    basis = fill(tpl, QUELLEN=quellen, ARTIKEL=text, STELLEN=hinweis)
    satzweise = all(s["nr"] == 0 or s["text"] for s in stellen)
    if satzweise:
        antwort = llm_json(
            basis + "\n\nAntworte AUSSCHLIESSLICH mit diesem JSON. Für jede beanstandete Stelle "
            "genau ein Eintrag mit ihrer Nummer in eckigen Klammern; \"neu\" ist der Ersatz "
            "(ein Satz bzw. der Titel) oder \"\" zum Streichen:\n"
            '{"ersetzungen": [{"nr": 3, "neu": "..."}]}',
            model="LARGE", temperature=0.0)
        if isinstance(antwort, dict):
            neu = satzweise_ersetzen(text, stellen, antwort.get("ersetzungen"))
            if neu:
                return neu, "satzweise"
    neu = llm_call(
        basis + "\n\nÄndere NUR die beanstandeten Stellen nach den Regeln oben. Alle anderen "
        "Sätze bleiben Wort für Wort gleich. Antworte mit dem kompletten Artikel "
        "(Titel als erste Zeile), ohne Vorrede.",
        model="LARGE").strip()
    return neu, "gesamt"


def sprachbefunde_anwenden(text, befunde):
    """Ersetzt gemeldete Sätze im Artikel. Nicht Auffindbares, leerer oder
    mehrzeiliger Ersatz und die Knaller-Zeile werden übergangen.
    Rückgabe (text, angewendete Befunde)."""
    angewendet = []
    for b in befunde if isinstance(befunde, list) else []:
        if not isinstance(b, dict):
            continue
        satz, neu = str(b.get("satz") or "").strip(), str(b.get("neu") or "").strip()
        if not satz or not neu or satz == neu or "\n" in satz + neu \
                or ist_knaller_stelle({"text": satz}, text) or KNALLER_ZEILE_RX.match(neu):
            continue
        ergebnis = _ersetze_tolerant(text, satz, neu)
        if ergebnis is not None and ergebnis != text:
            text = ergebnis
            angewendet.append(b)
    return text, angewendet


def sprachkorrektur(text, quellen):
    """Eigener Durchgang nur für Sinn und Grammatik. Rückgabe (text, befunde, angewendet)."""
    from ki_client import llm_json
    tpl = (ROOT / "prompts" / "ki1_sprache.txt").read_text(encoding="utf-8")
    antwort = llm_json(fill(tpl, ARTIKEL=text, QUELLEN=quellen), model="CHECK", temperature=0.0)
    befunde = antwort.get("befunde") if isinstance(antwort, dict) else None
    neu, angewendet = sprachbefunde_anwenden(text, befunde)
    return neu, befunde or [], angewendet


def ki2_check(text, quellen):
    """Eine KI2-Prüfung + strenge Validierung. Rückgabe (ampel, protokoll, gründe)."""
    from ki_client import llm_json
    from safety import ki2_verdict, injection_hits
    hits = injection_hits(text)
    if hits:
        return "rot", {"systemfehler": "Anweisungs-Text im Artikel"}, [f"Injection-Muster im Artikel: {hits}"]
    tpl = (ROOT / "prompts" / "ki2.txt").read_text(encoding="utf-8")
    protokoll = llm_json(fill(tpl, ARTIKEL=text, QUELLEN=quellen), model="CHECK", temperature=0.0)
    ampel, gruende = ki2_verdict(protokoll, text)
    return ampel, protokoll, gruende


def ersatztitel(draft, stellen):
    """KI0-Thema als Titel, wenn nur noch der Titel (nr 0) rot ist und es
    noch keinen Ersatztitel gab. Sonst None."""
    if draft.get("ersatztitel") or not stellen or any(s.get("nr") != 0 for s in stellen):
        return None
    thema = str((draft.get("cluster") or {}).get("thema") or "").strip()
    if not thema or thema.endswith("?"):
        return None
    return thema


def setze_titel(text, titel):
    """Ersetzt die erste nicht-leere Zeile (Titel); Markdown-# bleibt erhalten."""
    zeilen = text.split("\n")
    for i, z in enumerate(zeilen):
        if z.strip():
            praefix = z[: len(z) - len(z.lstrip("# "))] if z.lstrip().startswith("#") else ""
            zeilen[i] = praefix + titel
            break
    return "\n".join(zeilen)


def evaluate_stage():
    """KI2 prüft → Route. Gelb = KI1-Korrektur, danach IMMER erneute KI2-Prüfung.
    Danach Sonderprüfungen (deterministisch): auch Grün kann dort noch rot werden.
    Ergebnis: stage "gruen" oder "abgelehnt" (bzw. "fehler" → Wiederholung)."""
    from ki_client import llm_call, QuotaExhausted
    from special_checks import run_all
    ki1_tpl = (ROOT / "prompts" / "ki1.txt").read_text(encoding="utf-8")
    for today, dpath, draft in load_drafts():
        if not needs(draft, "geschrieben", "evaluate"):
            continue
        name = dpath.stem
        try:
            cluster = draft["cluster"]
            quellen, _, _ = sources_from_cluster(cluster, today)
            if not quellen:
                reject(today, name, draft, "keine aktuellen Quellen mehr (zu alt oder verworfen)")
                write_json(dpath, draft)
                continue
            ki1_base = fill(ki1_tpl, QUELLEN=quellen)
            draft.pop("ki2_validierung", None)
            draft.pop("gelb_protokoll", None)
            draft.pop("rot_korrekturen", None)

            if not draft.get("sprache_geprueft"):
                neu, befunde, angewendet = sprachkorrektur(draft["text"], quellen)
                print(f"  {name}: Sprachkorrektur — {len(befunde)} gemeldet, {len(angewendet)} ersetzt")
                if angewendet:
                    neu, _, _ = regex_runden(neu, ki1_base, quellen, draft, "regex-nach-sprache")
                verlauf(draft, "sprachkorrektur", befunde=befunde, text=neu)
                draft["text"] = neu
                draft["sprache_geprueft"] = True
                write_json(dpath, draft)  # Zwischenstand sichern

            rounds = 0
            rot_rounds = 0
            while True:
                ampel, protokoll, gruende = ki2_check(draft["text"], quellen)
                verlauf(draft, "ki2", ampel=ampel, gruende=gruende, protokoll=protokoll)
                draft["ki2_protokoll"] = protokoll
                draft.setdefault("ki2_validierung", []).append({"ampel": ampel, "gruende": gruende})
                if ampel == "rot":
                    stellen = rot_stellen(protokoll, gruende)
                    if stellen and rot_rounds >= MAX_ROT_ROUNDS:
                        # Runden aufgebraucht: Ist (neben dem Titel) noch der
                        # Knaller rot, fliegt die Knaller-Zeile einmalig raus —
                        # das Titelbild nimmt dann das Schlagwort aus dem Titel.
                        knaller_rot = [st for st in stellen if ist_knaller_stelle(st, draft["text"])]
                        if knaller_rot and not draft.get("knaller_gestrichen") and all(
                                st["nr"] == 0 or ist_knaller_stelle(st, draft["text"]) for st in stellen):
                            print(f"  {name}: Knaller weiter rot — Knaller-Zeile gestrichen")
                            draft["text"] = ohne_knaller(draft["text"])
                            draft["knaller_gestrichen"] = True
                            verlauf(draft, "knaller-gestrichen", text=draft["text"])
                            write_json(dpath, draft)
                            continue
                        # Ist nur noch der Titel rot, kommt einmalig das
                        # KI0-Thema als nüchterner Ersatztitel.
                        ersatz = ersatztitel(draft, stellen)
                        if ersatz:
                            print(f"  {name}: nur Titel rot — Ersatztitel aus KI0-Thema: {ersatz}")
                            verlauf(draft, "ersatztitel", titel=ersatz)
                            draft["text"] = setze_titel(draft["text"], ersatz)
                            draft["ersatztitel"] = ersatz
                            write_json(dpath, draft)
                            continue
                        stellen = None
                    if not stellen:
                        break
                    rot_rounds += 1
                    hinweis = rot_hinweis(protokoll, gruende)
                    print(f"  {name}: KI2 rot — Korrekturrunde {rot_rounds} durch KI1:\n{hinweis}")
                    neu, modus = rot_korrektur(draft["text"], stellen, quellen)
                    print(f"    Korrektur {modus}")
                    verlauf(draft, "rot-korrektur", runde=rot_rounds, modus=modus, hinweis=hinweis, text=neu)
                    neu, rest, rr = regex_runden(neu, ki1_base, quellen, draft, "regex-nach-rot")
                    draft.setdefault("rot_korrekturen", []).append(
                        {"runde": rot_rounds, "modus": modus, "regex_runden": rr, "regex_rest": len(rest)})
                    draft["text"] = neu
                    write_json(dpath, draft)  # Zwischenstand sichern
                    continue
                if ampel != "gelb":
                    break
                rounds += 1
                if rounds > MAX_GELB_ROUNDS:
                    ampel = "rot"
                    draft["gelb_erschoepft"] = True
                    break
                hinweis = gelb_hinweis(protokoll)
                draft.setdefault("gelb_protokoll", []).append({"runde": rounds, "hinweis": hinweis})
                repair_prompt = (
                    ki1_base
                    + "\n\nDein bisheriger Text:\n<artikel>\n" + draft["text"] + "\n</artikel>\n\n"
                    + f"Die Prüfung hat Stil-Befunde: {hinweis}\n"
                    + "Korrigiere NUR diese Stellen und antworte mit dem kompletten korrigierten Artikel."
                )
                neu = llm_call(repair_prompt, model="LARGE").strip()
                verlauf(draft, "gelb-korrektur", runde=rounds, hinweis=hinweis, text=neu)
                neu, rest, rr = regex_runden(neu, ki1_base, quellen, draft, "regex-nach-gelb")
                draft["gelb_protokoll"][-1].update({"regex_runden": rr, "regex_rest": len(rest)})
                draft["text"] = neu
                write_json(dpath, draft)  # Zwischenstand sichern

            draft["ki2_pruefrunden"] = len(draft.get("ki2_validierung") or [])
            draft["ki2_endampel"] = ampel
            special = run_all(draft["text"], quellen)
            verlauf(draft, "sonderpruefung", ergebnis=special)
            draft["special_checks"] = special
            final = "gruen" if (ampel == "gruen" and special.get("bestaende") is True) else "rot"
            draft["ampel_final"] = final
            clear_fail(today, name, draft)
            if final != "gruen":
                grund = "KI2 rot/gelb-erschoepft" if ampel != "gruen" else "Sonderpruefung nicht bestanden"
                reject(today, name, draft, grund)
            else:
                draft["stage"] = "gruen"
        except QuotaExhausted as exc:
            print(f"::error::Free-Tier-Tageslimit erreicht: {exc}")
            fail(today, name, draft, "evaluate", "Free-Tier-Tageslimit")
            write_json(dpath, draft)
            break
        except Exception as exc:
            traceback.print_exc()
            print(f"::error::{name} in evaluate_stage fehlgeschlagen: {exc}")
            fail(today, name, draft, "evaluate", exc)
        write_json(dpath, draft)


_ANF = "\"'„“”‚‘’«»"
_STRICH = "-–—"


def _ersetze_tolerant(text, stelle, ersatz):
    """Stelle im Text ersetzen. KI3 zitiert oft leicht abweichend (andere
    Anführungszeichen/Striche, Leerzeichen, umschließende Zeichen, "…").
    Toleriert nur solche Typografie — Wörter müssen exakt stimmen. Das
    Ergebnis wird danach ohnehin komplett neu geprüft (KI2 + Sonderprüfung + KI3).
    Rückgabe: neuer Text oder None."""
    if stelle in text:
        return text.replace(stelle, ersatz)
    kern = stelle.strip().strip(_ANF).strip().rstrip("…").rstrip(".").strip()
    if len(kern) < 8:
        return None
    # Ersatz passend zum gekürzten Kern: ohne umschließende Zeichen und ohne
    # Schlusspunkt (der Punkt des Originalsatzes bleibt im Text stehen)
    ersatz_kern = ersatz.strip().strip(_ANF).strip().rstrip("…").rstrip(".").strip()
    if kern in text:
        return text.replace(kern, ersatz_kern)
    teile = []
    for ch in kern:
        if ch.isspace():
            if not teile or teile[-1] != r"\s+":
                teile.append(r"\s+")
        elif ch in _ANF:
            teile.append("[" + re.escape(_ANF) + "]")
        elif ch in _STRICH:
            teile.append("[" + re.escape(_STRICH) + "]")
        else:
            teile.append(re.escape(ch))
    rx = re.compile("".join(teile))
    if not rx.search(text):
        return None
    return rx.sub(lambda _m: ersatz_kern, text)


def apply_replacements(text, risiken):
    """KI3-Ersatzformulierungen anwenden. Rückgabe (neuer_text, fehlgeschlagen).
    Jede beanstandete Stelle (grenzwertig/kritisch mit Ersatz) MUSS wörtlich
    gefunden werden — sonst gilt die Nachbesserung als gescheitert."""
    fehlgeschlagen = []
    angewendet = 0
    for r in risiken or []:
        if not isinstance(r, dict):
            continue
        urteil = str(r.get("urteil", "")).lower()
        stelle = str(r.get("stelle") or "").strip()
        ersatz = str(r.get("ersatzformulierung") or "").strip()
        if urteil.startswith("unauff") or not stelle or stelle.lower() == "null":
            continue
        if not ersatz:
            if urteil == "kritisch":
                fehlgeschlagen.append(stelle)
            continue
        neu = _ersetze_tolerant(text, stelle, ersatz)
        if neu is None:
            fehlgeschlagen.append(stelle)
            continue
        text = neu
        angewendet += 1
    if angewendet == 0 and not fehlgeschlagen:
        fehlgeschlagen.append("nachbesserung ohne anwendbare Ersatzformulierung")
    return text, fehlgeschlagen


def ki3_check(text, quellen):
    from ki_client import llm_json
    from safety import ki3_verdict
    tpl = (ROOT / "prompts" / "ki3.txt").read_text(encoding="utf-8")
    result = llm_json(fill(tpl, ARTIKEL=text, QUELLEN=quellen), model="CHECK", temperature=0.0)
    entscheidung, gruende = ki3_verdict(result)
    return entscheidung, result, gruende


def legal_stage():
    """KI3 Rechtsabnahme. freigabe → stage "freigegeben". stopp/unklar → abgelehnt
    (endgültig). nachbesserung → EINE Nachprüfung (KI2 + Sonderprüfung + KI3),
    nur eindeutiges Bestehen aller drei → "freigegeben"."""
    from ki_client import QuotaExhausted
    from special_checks import run_all
    for today, dpath, draft in load_drafts():
        if not needs(draft, "gruen", "legal"):
            continue
        name = dpath.stem
        # Wiederholung nach Abbruch mitten in einer Nachbesserung: zurück auf
        # den von KI2 geprüften Text — nie ungeprüft nachgebesserten Text nutzen.
        if draft.get("text_vor_ki3"):
            draft["text"] = draft.pop("text_vor_ki3")
            for k in ("ki3_nachbesserung", "ki3_regex", "ki2_nachpruefung", "special_checks_nachpruefung", "ki3_nachpruefung"):
                draft.pop(k, None)
        try:
            cluster = draft["cluster"]
            quellen, _, _ = sources_from_cluster(cluster, today)
            if not quellen:
                reject(today, name, draft, "keine aktuellen Quellen mehr (zu alt oder verworfen)")
                write_json(dpath, draft)
                continue
            entscheidung, result, gruende = ki3_check(draft["text"], quellen)
            verlauf(draft, "ki3", entscheidung=entscheidung, gruende=gruende, urteil=result)
            draft["ki3_entscheidung"] = result
            draft["ki3_validierung"] = {"entscheidung": entscheidung, "gruende": gruende}
            clear_fail(today, name, draft)

            if entscheidung == "freigabe":
                pass
            elif entscheidung == "nachbesserung":
                neu, fehl = apply_replacements(draft["text"], result.get("risiken", []))
                if fehl:
                    # Stellen selbst nicht loggen (Zitat aus abgelehntem Text)
                    reject(today, name, draft, f"KI3-Nachbesserung nicht anwendbar ({len(fehl)} Stelle(n) nicht gefunden)")
                    write_json(dpath, draft)
                    continue
                # Regex-Gate auch nach den Ersatzformulierungen; die anschließende
                # Nachprüfung (KI2 + Sonderprüfung + KI3) sieht den Endtext.
                ki1_base = fill((ROOT / "prompts" / "ki1.txt").read_text(encoding="utf-8"), QUELLEN=quellen)
                verlauf(draft, "ki3-ersatz", text=neu)
                neu, rest, rr = regex_runden(neu, ki1_base, quellen, draft, "regex-nach-ki3")
                draft["text_vor_ki3"] = draft["text"]
                draft["text"] = neu
                draft["ki3_nachbesserung"] = True
                draft["ki3_regex"] = {"runden": rr, "rest": len(rest)}
                # EINE Nachprüfung, keine Schleife
                ampel2, prot2, gr2 = ki2_check(neu, quellen)
                verlauf(draft, "ki2-nachpruefung", ampel=ampel2, gruende=gr2, protokoll=prot2)
                draft["ki2_nachpruefung"] = {"ampel": ampel2, "gruende": gr2, "protokoll": prot2}
                special2 = run_all(neu, quellen)
                verlauf(draft, "sonderpruefung-nachpruefung", ergebnis=special2)
                draft["special_checks_nachpruefung"] = special2
                if ampel2 != "gruen" or special2.get("bestaende") is not True:
                    reject(today, name, draft, "Nachpruefung nach KI3-Nachbesserung nicht bestanden (KI2/Sonderpruefung)")
                    write_json(dpath, draft)
                    continue
                ent2, res2, gr3 = ki3_check(neu, quellen)
                verlauf(draft, "ki3-nachpruefung", entscheidung=ent2, gruende=gr3, urteil=res2)
                draft["ki3_nachpruefung"] = {"entscheidung": ent2, "gruende": gr3, "urteil": res2}
                if ent2 != "freigabe":
                    reject(today, name, draft, f"KI3-Nachpruefung: {ent2}")
                    write_json(dpath, draft)
                    continue
                draft.pop("text_vor_ki3", None)
            else:
                reject(today, name, draft, f"KI3: stopp ({'; '.join(gruende)})")
                write_json(dpath, draft)
                continue

            draft["freigabe_final"] = True
            draft["stage"] = "freigegeben"
        except QuotaExhausted as exc:
            print(f"::error::Free-Tier-Tageslimit erreicht: {exc}")
            fail(today, name, draft, "legal", "Free-Tier-Tageslimit")
            write_json(dpath, draft)
            break
        except Exception as exc:
            traceback.print_exc()
            print(f"::error::{name} in legal_stage fehlgeschlagen: {exc}")
            fail(today, name, draft, "legal", exc)
        write_json(dpath, draft)


if __name__ == "__main__":
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    stages = {"write_stage": write_stage, "evaluate_stage": evaluate_stage, "legal_stage": legal_stage}
    if cmd not in stages:
        raise SystemExit(f"Unbekannter Befehl: {cmd!r}. Erlaubt: {', '.join(stages)}")
    stages[cmd]()
