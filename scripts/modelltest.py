"""
modelltest.py — Deutsch-Test für automatisch gewählte Ersatzmodelle.

Bevor ein Ersatzmodell (siehe ki_client.ersatz_modelle) zum ersten Mal
drankommt, muss es die bekannten Fehlersätze aus
tests/daten/sprachfaelle.json korrigieren und darf beim fehlerfreien Text
nichts melden. Kostet etwa eine Anfrage je Fall.

Ergebnisse stehen in modelltests.json: bestanden gilt 90 Tage, durchgefallen
30 Tage, beides nur, solange die Testfälle unverändert sind. Technische Fehler
(429, Netzwerk, Kontingent) zählen nicht als durchgefallen.
"""
import datetime
import hashlib
import json

import ki_client
from common import run_day
from sprache_testen import FAELLE, bewerten

ERGEBNISSE = ki_client.ROOT / "modelltests.json"
GUELTIG_TAGE = {True: 90, False: 30}
MAX_TESTS_PRO_TAG = 2


def _pruefsumme():
    return hashlib.sha256(FAELLE.read_bytes()).hexdigest()[:16]


def _laden():
    try:
        daten = json.loads(ERGEBNISSE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return daten if isinstance(daten, dict) else {}


def ergebnis(model):
    """True = bestanden, False = durchgefallen, None = kein gültiges Ergebnis."""
    e = _laden().get(model)
    try:
        if e["testfaelle"] != _pruefsumme() or not isinstance(e["bestanden"], bool):
            return None
        alter = datetime.date.fromisoformat(run_day()) - datetime.date.fromisoformat(e["datum"])
    except (TypeError, KeyError, ValueError):
        return None
    return e["bestanden"] if alter.days < GUELTIG_TAGE[e["bestanden"]] else None


def _heute_getestet():
    return ki_client.zaehler().get("modelltests", [])


def test_moeglich():
    """Heute noch ein Test erlaubt und genug Anfragen übrig?"""
    faelle = len(json.loads(FAELLE.read_text(encoding="utf-8")))
    return len(_heute_getestet()) < MAX_TESTS_PRO_TAG and ki_client.budget_rest() > faelle


def _vormerken(model):
    z = ki_client.zaehler()
    z.setdefault("modelltests", []).append(model)
    f = ki_client._zaehler_pfad()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(z, ensure_ascii=False, indent=2), encoding="utf-8")


def pruefe(model):
    """Alle Testfälle nur mit diesem Modell. Rückgabe Ergebnis-Eintrag;
    technische Fehler werden als Ausnahme durchgereicht."""
    from router import sprachkorrektur
    faelle = json.loads(FAELLE.read_text(encoding="utf-8"))
    ok, probleme = 0, []
    with ki_client.nur_modell(model):
        for fall in faelle:
            try:
                text, befunde, _ = sprachkorrektur(fall["artikel"], fall["quelle"])
                p = bewerten(fall, text, befunde)
            except (ki_client.KeinJson, TypeError, AttributeError) as exc:
                probleme.append(f"{fall['name']}: unbrauchbare Antwort ({exc})"[:200])
                break                    # weitere Fälle würden nur Anfragen kosten
            ok += not p
            probleme += [f"{fall['name']}: {x}"[:200] for x in p]
    return {"bestanden": ok == len(faelle), "datum": run_day(), "faelle_ok": ok,
            "faelle_gesamt": len(faelle), "probleme": probleme, "testfaelle": _pruefsumme()}


def zugelassen(model):
    """Darf das Ersatzmodell benutzt werden? Testet es bei Bedarf."""
    bekannt = ergebnis(model)
    if bekannt is not None:
        return bekannt
    if model in _heute_getestet() or not test_moeglich():
        print(f"  {model}: Deutsch-Test heute nicht (mehr) moeglich — uebersprungen")
        return False
    _vormerken(model)
    print(f"  {model}: Deutsch-Test startet")
    try:
        e = pruefe(model)
    except Exception as exc:
        print(f"  {model}: Deutsch-Test technisch gescheitert ({exc}) — uebersprungen")
        return False
    daten = _laden()
    daten[model] = e
    ERGEBNISSE.write_text(json.dumps(daten, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    print(f"  {model}: Deutsch-Test {'bestanden' if e['bestanden'] else 'NICHT bestanden'} "
          f"({e['faelle_ok']}/{e['faelle_gesamt']})")
    return e["bestanden"]
