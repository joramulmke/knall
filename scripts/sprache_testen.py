"""
sprache_testen.py — Prüft mit echten KI-Anfragen, ob die Sprachkorrektur
bekannte Fehler findet (tests/daten/sprachfaelle.json).

Braucht OPENROUTER_API_KEY oder GROQ_API_KEY und etwa eine Anfrage je Fall.
Läuft von Hand: Actions → „Sprachkorrektur testen“.
"""
import json
import pathlib
import sys

from router import sprachkorrektur

FAELLE = pathlib.Path(__file__).resolve().parent.parent / "tests" / "daten" / "sprachfaelle.json"


def bewerten(fall, text, befunde):
    """→ Liste der Probleme (leer = bestanden)."""
    if not fall["fehler"]:
        return [f"falscher Alarm: {b}" for b in befunde]
    return [f"nicht korrigiert: {f}" for f in fall["fehler"] if f in text]


def main():
    schlecht = 0
    for fall in json.loads(FAELLE.read_text(encoding="utf-8")):
        text, befunde, _ = sprachkorrektur(fall["artikel"], fall["quelle"])
        probleme = bewerten(fall, text, befunde)
        schlecht += bool(probleme)
        print(f"\n{'FEHLER' if probleme else 'OK'}: {fall['name']}\n{text}")
        for p in probleme:
            print(f"  - {p}")
    return 1 if schlecht else 0


if __name__ == "__main__":
    sys.exit(main())
