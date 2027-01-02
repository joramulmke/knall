# Knall — Das linke Boulevard

Automatisierte Boulevard-Pipeline: links, arbeitnehmerfreundlich, ökologisch, antirassistisch — in BILD-Sprache, aber ohne Lügen.

## Wie es funktioniert

1. **Sammeln** (GitHub Actions, 4x täglich: 03, 08, 14 und 20 Uhr MEZ): RSS-Feeds von taz, nd, tagesschau, Deutschlandfunk, Ostdeutscher Lokalpresse (via Google-News-Spiegelfeeds), Behörden und Gewerkschaften werden gepollt.
2. **Maschinelle Vorbewertung** (Python, kostenlos): Keyword-Score nach Ressort auf den Teasern.
3. **Originalartikel holen** (`fulltext.py`): Für die besten Teaser wird die Original-URL ermittelt (Google-News-Links werden aufgelöst) und der Volltext gelesen (robots.txt wird respektiert). Paywall-Teaser, Duplikate und nicht auflösbare Links fallen raus — **geschrieben wird nur aus Originalartikeln**. Bis zu 60 Abrufe pro Lauf; Feeds, die blocken (403, Paywall, robots.txt), werden nach 2 Blockaden im Lauf übersprungen und über ein 14-Tage-Gedächtnis nach hinten sortiert (Bilanz pro Feed: `stats.json` → `_volltext`). Danach erneute Bewertung auf dem Volltext.
4. **KI0 — Kuratorin** (kleines LLM): wählt 1–3 Themen, bildet Quellen-Cluster.
5. **KI1 — Schreiberin** (großes LLM): schreibt aus den Quellen, Maximum 250 Wörter, Sprachgesetz im Prompt.
6. **Regex-Gate** (Python): Stil- und Formfehler maschinell erkannt — Konjunktive, Passiv, Floskeln, Ansprache, GROSSBUCHSTABEN. Fehlertexte gehen als billige Korrekturrunde zurück zu KI1. Läuft nach **jeder** Textänderung (Entwurf, Gelb-Korrektur, KI3-Ersatzformulierung).
   - **Sprachkorrektur** (`prompts/ki1_sprache.txt`, Prüf-Modell): ein eigener Durchgang vor KI2, der nur unvollständige, grammatisch falsche und sinnverdrehte Sätze sucht („Beschäftigte zahlen mehr Lohn“). Änderungen laufen danach durch alle Prüfungen. Mit echten Fehlern testen: Actions → „Sprachkorrektur testen“ (Fälle in `tests/daten/sprachfaelle.json`).
7. **KI2 — Prüferin** (andere Modellfamilie als KI1, Schreib-Modell als Backup): Satz-für-Satz-Fakt-Prüfung (P1–P12), Ampel-JSON.
8. **Maschinelle Sonderprüfungen** (Python, ohne KI): Zahlen-Diff gegen Quelle — exakt nach Wert, Ziffern und Zahlwörter inkl. Größenordnung („zwei“ = 2, „2,5 Mio.“ = 2.500.000), Entity-Check, N-Gramm-Plagiatscheck — der harte Boden unter allen LLMs. Abgesichert durch Tests (`tests/`), die vor jedem Lauf laufen.
9. **Ampel-Router**: Rot → eine Korrekturrunde: KI1 streicht die beanstandeten Sätze oder schreibt sie enger an der Quelle (auch den Titel), danach volle KI2-Prüfung. Wieder Rot → rejected/ (mit Befund, fürs Statistiksystem). Gelb → max. 2 Korrekturrunden, dann Rot. Grün → weiter.
10. **KI3 — Rechtsabnahme** (Prüf-Modell wie KI2): Persönlichkeitsrechte, üble Nachrede. Freigabe → published/.
11. **Veröffentlichen**: `build_site.py` rendert published/ (HTML-escaped) in site/index.html und baut je Artikel eine eigene Seite `<slug>/` (Adresse aus dem Titel, fest im Frontmatter `slug:`), GitHub Pages veröffentlicht. Unter jedem Artikel stehen die Originalartikel mit Original-URL und Medium.
    - **Layout ändern**: Kopf, Fuß und Gerüst in `site/index.html`, Gestaltung in `site/style.css`, Aufbau der Artikelseite in `render_seite()` (build_site.py). Alle Artikelseiten werden bei jedem Lauf neu erzeugt — eine Änderung gilt sofort für alle. Vorschau lokal: `python scripts/build_site.py`, dann `site/index.html` öffnen.
    - Die Artikelseiten liegen nicht im Git (`.gitignore`); der Deploy-Schritt baut sie frisch aus published/.
    - **Infokarte** (`scripts/infokarte.py`, ohne KI): Jeder veröffentlichte Artikel (auch der Altbestand) bekommt ein Bild `<slug>/infokarte.png` (1200×630, Pillow, Schriften aus `site/fonts/`). Darauf steht groß die erste Zahl mit Einheit aus dem Titel, sonst aus dem Text, darunter der Satz, aus dem sie stammt. Ohne Zahl steht dort groß die Schlagzeile mit dem ersten Satz. Das Querformat ist das Kopfbild der Artikelseite. Daneben entsteht eine quadratische Fassung `infokarte-quadrat.png` (1080×1080 Inhalt + Fußleiste = 1080×1164): Sie ist die Linkvorschau (`og:image`) und das Bild auf der Startseite (Aufmacher, Kacheln), dort mit abgeschnittener Fußleiste als 1:1. Die Artikelseite zeigt das Querformat. Die Fußleiste ist auf der Seite nie zu sehen (per CSS abgeschnitten), nur in der Datei selbst (Speichern, Download, og:image). Fehlt Pillow oder geht beim Zeichnen etwas schief, zeigt die Seite wie früher den Schriftblock, der Build läuft weiter.

## Sicherheitsmodell (keine menschliche Freigabe → fail-closed)

- Nur `:free`-Modelle bei OpenRouter; andere Modell-IDs werden verweigert. Die Fallback-Kette wird zur Laufzeit gegen die OpenRouter-Modellliste abgeglichen. Für nicht mehr gelistete Modelle rücken automatisch passende `:free`-Modelle ans Ende der Kette nach (Text, JSON-Ausgabe, mind. 128.000 Token Kontext, keine Mini-/Spezialmodelle; neue Anbieter zuerst). Das gilt nur für den laufenden Aufruf und steht im Log („Ersatz fuer …“); die feste Liste in `scripts/ki_client.py` bleibt unverändert. Vor dem ersten Einsatz muss ein Ersatzmodell den Deutsch-Test bestehen (`scripts/modelltest.py`, etwa 3 Anfragen, höchstens 2 Modelle pro Tag). Das Ergebnis steht in `modelltests.json`: bestanden gilt 90 Tage, durchgefallen 30 Tage, bei geänderten Testfällen wird neu getestet. Einzelne Modelle lassen sich von Hand prüfen: Actions → „Sprachkorrektur testen“ → Feld „modell“. Tageslimit (429 „per-day“) bricht sofort ab.
- Bundesgerichte (BVerfG, BGH, BVerwG, BFH, BAG, BSG, BPatG) über rechtsprechung-im-internet.de. Für sie zählt das Feed-Datum (`datum: feed` in `config/feeds.yml`), nicht das ältere Entscheidungsdatum auf der Seite.
- Nur aktuelle Meldungen: Älter als `KNALL_MAX_ALTER_TAGE` (Default 3) → kein Volltext-Abruf, keine Story. Maßgeblich ist das Datum im Originalartikel, sonst das Feed-Datum; ohne Datum wird nicht aussortiert.
- Groq-Minutenlimit (Tokens pro Minute): Die von Groq genannte Wartezeit wird bis zu 3-mal abgewartet, dann folgt das nächste Modell.
- Früher Modellwechsel: Bei 429 gibt es nur einen kurzen Wiederholversuch (15 s), bei leerer Antwort einen sofortigen; danach kommt das nächste Modell der Kette. Ein Modell mit 429 rückt für `KNALL_MODELL_SPERRE_S` (Default 600 s) auch in späteren Stufen ans Ende der Kette.
- Quellen werden bereinigt (HTML, Steuerzeichen) und in `<quelle>`-Blöcke gesetzt; Quellen mit Anweisungs-Text (Prompt-Injection) werden verworfen (`scripts/safety.py`).
- KI2: Grün nur, wenn das Protokoll vollständig ist (jeder Satz geprüft, nur bekannte Befunde) und die nachgerechnete Ampel ebenfalls grün ergibt. Alles Unklare = rot. Die Rot-Korrektur (`KNALL_MAX_ROT_RUNDEN`, Default 1, 0 = aus) gibt es nur bei sauberem Protokoll mit konkret benannten roten Sätzen; bei Systemfehler oder unvollständigem Protokoll wird sofort abgelehnt.
- Sonderprüfungen (Zahlen, Namen/Kürzel, 20-Wort-Plagiat, Injection) laufen immer, auch nach Grün.
- KI3: Veröffentlicht wird nur eine eindeutige, vollständige „freigabe“ (R1–R6). „stopp“ oder Unklares → rejected, endgültig. „nachbesserung“ → alle Ersatzformulierungen müssen wörtlich greifen, danach genau EINE Nachprüfung (KI2 + Sonderprüfung + KI3); jedes Nichtbestehen → rejected, keine weitere Schleife.
- Eigener LLM-Tageszähler: Jede Anfrage zählt (429 separat). Ab `KNALL_TAGESLIMIT_ANFRAGEN` (Default 50) wird nicht mehr angefragt; neue Artikel starten nur, wenn noch mind. 9 Anfragen übrig sind. Die Tageswerte stehen dauerhaft in `stats.json`, `_kontingent` zeigt die letzten 28 Tage (Schnitt, Maximum, Tage am Limit, 429-Anteil).
- Fortsetzung bei Abbruch: Teaser, Volltexte und Entwürfe liegen **verschlüsselt** im Actions-Cache (Schlüssel abgeleitet aus `OPENROUTER_API_KEY`, den Fork-PRs nie bekommen). Ein erneuter Lauf überspringt Erledigtes und wiederholt nur technische Fehler; inhaltliche Ablehnungen sind endgültig.
- Ein Datum pro Lauf (`KNALL_DAY`), auch über Mitternacht.
- Offene Entwürfe von gestern werden in jeder Stufe vor den heutigen fertig gemacht und mit heutigem Datum veröffentlicht (`entstanden:` im Frontmatter). Was älter als gestern und noch offen ist, wird als „abgelaufen“ vermerkt und aufgeräumt.
- Weitere Läufe am selben Tag: Ist von heute nichts mehr offen, wählt KI0 neue Themen aus noch unbenutzten Teasern (ohne Wiederholung der Themen von gestern/heute), höchstens 3 neue pro Lauf. Eine Tagesgrenze gibt es nicht; es bremst das Gratis-Kontingent. Optional begrenzt `KNALL_MAX_ARTIKEL_PRO_TAG` (Default 0 = keine Grenze). KI0 schreibt ins Log, was es vorgeschlagen hat und warum Vorschläge verworfen wurden.
- Der SSH-Host-Schlüssel des Deploy-Servers wird beim ersten Deploy gemerkt (Cache `sftp-hostkey-v1`) und danach strikt geprüft. Bei legitimem Schlüsselwechsel den Cache löschen.
- publish.py prüft die Freigabe ein zweites Mal (`ampel_final == "gruen"` und `freigabe_final`).

## Verzeichnisse

```
├── .github/workflows/     daily.yml (Pipeline), deploy.yml (Deploy-Server, nur bei manuellen Pushes),
│                          archiv-export.yml (Fehler-Archiv verschlüsselt herunterladen)
├── prompts/               ki0.txt, ki1.txt, ki2.txt, ki3.txt
├── scripts/               collect.py, score.py, ki_client.py, regex_gate.py,
│                          special_checks.py, router.py, stats.py, publish.py, fulltext.py,
│                          bluesky.py, bluesky_header.py, bsky_videos.py
├── assets/                bluesky-header.png (Profilbanner, von Hand hochladen)
├── config/feeds.yml       Alle Feed-URLs, Bewertungen, Ressort-Zuordnung
├── sources/               Teaser + Volltexte des Tages (nur verschlüsselt im Actions-Cache, nicht committet)
├── drafts/                Entwürfe, Prüfprotokolle, Tageszähler (nur verschlüsselt im Actions-Cache)
├── tests/                 Tests der maschinellen Prüfungen (laufen vor jedem Lauf)
├── archiv/                Privates Fehler-Archiv abgelehnter Artikel (nur verschlüsselt im Cache)
├── published/             Freigegebene Artikel (Markdown + Metadaten)
├── rejected/              Ablehnungs-Befunde OHNE Artikeltext (Gründe, Ampeln, Prüfposten)
├── site/                  GitHub-Pages-Skeleton (index.html = Vorlage, style.css)
├── modelltests.json       Ergebnisse der Deutsch-Tests für Ersatzmodelle
└── stats.json             Ampel-Statistik (Rot-Gründe, Trends)
```

## Setup

Benötigte GitHub-Secrets:
- `OPENROUTER_API_KEY` (oder Äquivalent) — für KI0–KI3
- `GROQ_API_KEY` (optional, kostenloser Groq-Tarif ohne Zahlungsmittel) — dann prüfen KI2/KI3 zuerst mit `groq:openai/gpt-oss-120b`; Nemotron und das Schreib-Modell bleiben Backup. Eigenes Tageskontingent `KNALL_GROQ_TAGESLIMIT` (Default 900), eigene Zähler `groq_*` in `stats.json`. Groq-Tageslimit, Schlüsselfehler oder zu große Anfrage → automatisch weiter mit OpenRouter. Für KI0/KI1 steht Groq direkt hinter Gemma. Groq-Modelle: Prüfen/Auswählen `KI_GROQ_MODELS` (Default `openai/gpt-oss-120b`, `openai/gpt-oss-20b`), Schreiben `KI_GROQ_SCHREIBER` (Default `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` — kein kleines Modell). Ein Groq-Minutenlimit stellt ein Modell nur 90 s nach hinten.

Optional (Actions-Variablen):
- `KI_MODEL_SMALL`, `KI_MODEL_LARGE`, `KI_MODEL_CHECK` (Prüferin KI2/KI3), `KI_FALLBACK_MODELS` (kommagetrennt) — nur `:free`-Modelle, Default siehe scripts/ki_client.py
- `KNALL_TAGESLIMIT_ANFRAGEN` — eigener Tageszähler, Default 50

Einmalig in den Repo-Einstellungen: **Settings → Pages → Source: „GitHub Actions“** (sonst schlägt der Pages-Job fehl).

### Eigene Domain (knall.ai.joram.eu)

1. DNS: `CNAME knall.ai.joram.eu → joramulmke.github.io`. Domain-Bestätigung für GitHub auf `ai.joram.eu` (TXT `_github-pages-challenge-joramulmke.ai.joram.eu`, Eintrag stehen lassen) — sie gilt nur für direkte Subdomains.
2. **Settings → Pages → Custom domain** `knall.ai.joram.eu`, dann **Enforce HTTPS**. Eine CNAME-Datei braucht der Actions-Deploy nicht; alte github.io-Links leiten weiter.
3. Erst wenn HTTPS geht: Actions-Variable `KNALL_URL` = `https://knall.ai.joram.eu/` (alle absoluten Adressen, Feed, Sitemaps, JSON-LD hängen daran).

### Bluesky

- Konto `knall.ai.joram.eu` (Domain-Handle per TXT `_atproto.knall.ai.joram.eu`). Anderes Konto: Actions-Variable `BSKY_HANDLE`.
- Secret `BSKY_APP_PASSWORD` (Bluesky → Einstellungen → Datenschutz und Sicherheit → App-Passwörter). Ohne Secret wird nicht gepostet.
- `scripts/bluesky.py` postet nach dem Pages-Deploy neue Artikel der letzten 2 Tage (Schlagzeile, Teaser, `#Knall` + Ressort, Linkkarte mit Infokarte). Doppelte erkennt es an den eigenen letzten Posts.
- Fediverse: Bridgy Fed spiegelt das Konto als `@knall.ai.joram.eu@bsky.brid.gy` (einmalig: in Bluesky `@ap.brid.gy` folgen). Der Fuß der Seite zeigt diesen Handle.
- Profilbanner: `python3 scripts/bluesky_header.py` → `assets/bluesky-header.png` (3000×1000), in der App hochladen.

### Google News

`build_site.py` erzeugt `news-sitemap.xml` (Artikel der letzten 48 h, in robots.txt eingetragen), NewsArticle-JSON-LD mit Autor (KI-Redaktion), Herausgeber-Logo, Bildern und `publishingPrinciples` sowie die Transparenzseite `ueber/` („So arbeitet Knall“, im Fuß verlinkt). Von Hand:
1. Search Console (Domain-Property): `sitemap.xml` und `news-sitemap.xml` einreichen.
2. Publisher Center: Publikation anlegen (URL, Logo, Sprache Deutsch, Ressorts). Aufgenommen wird automatisch; einen Antrag gibt es nicht mehr.

### Video

Der beste neue Artikel des Tages (höchster `score`) bekommt statt der Linkkarte ein Hochkant-Video (1080×1920, 9:16) und den Link im Text. `scripts/video.py` baut es im Bluesky-Schritt in einem temporären Ordner, bei GitHub wird nichts gespeichert: Überschrift und danach ein Satz pro Folie, vorgelesen vom ganzen Text (Piper, Stimme `thorsten-medium`, bei jedem Lauf frisch geladen), das gesprochene Wort markiert (Zeit je Wort aus der Zahl seiner Laute geschätzt), unten dezent „KI-generiert · Quelle: …“, am Ende eine Outro-Folie mit Link und Quellen. Scheitert das Video, gibt es die Linkkarte. Von Hand: `pip install piper-tts==1.9.2`, FFmpeg installieren, dann `python scripts/video.py [--slug SLUG]` → `_video/`.

**Auf der Seite** (`scripts/bsky_videos.py`, `site/player/`): Der Build liest die öffentlichen Video-Posts des Kontos und zeigt das Video auf der Artikelseite, die neuesten 10 auch auf der Startseite. Vor dem Klick kommt alles von Knall selbst (Infokarte als Vorschaubild); erst der Klick lädt das Video von Bluesky. Lädt es nicht (Fehler oder 10 Sekunden ohne Bild), steht dort eine Meldung mit „Nochmal versuchen“. Ein neues Video erscheint beim nächsten Lauf, ein gelöschter Post verschwindet dann. Ist Bluesky beim Build nicht erreichbar, gilt `site/videos.json`. Einzelnen Post ausblenden: `video_ausblenden: "<letzter Teil der Post-Adresse>"` im Frontmatter des Artikels. Lokal mit Videos bauen: `KNALL_URL=https://knall.ai.joram.eu/ python scripts/build_site.py`. Der Player ist hls.js 1.7.5 (Apache-2.0, „light“, aus dem npm-Paket).

Abhängigkeiten sind in `requirements.txt` fest gepinnt, Actions auf Commit-SHAs.

## Fehler-Archiv auswerten (privat)

Abgelehnte Artikel werden zusätzlich **vollständig** archiviert: letzter Text, alle Fassungen (KI1-Entwurf, Regex-/Gelb-/KI3-Korrekturen), alle KI2/KI3-Protokolle, Sonderprüfungen und die Quelltexte. Das Archiv (`archiv/abgelehnt/`) liegt nur im verschlüsselten Actions-Cache, nie im Repo, und wird nach 90 Tagen gelöscht (`KNALL_ARCHIV_TAGE`).

1. Actions → **„Fehler-Archiv exportieren“** → Run workflow
2. Artefakt `knall-archiv-verschluesselt` herunterladen und entpacken (`work.tar.enc`, bleibt verschlüsselt)
3. Lokal: `python scripts/archiv_auswerten.py work.tar.enc` → fragt nach dem OpenRouter-API-Key → schreibt `archiv_bericht.md` (häufigste Gründe, KI2-Befunde, Texte, Quellen)

Der Bericht enthält abgelehnte Texte — nicht veröffentlichen.

## Transparenz

Das komplette Repo ist offen: Prompts, Code, Ablehnungsbefunde (ohne Text). Volle Entwürfe und Quelltexte bleiben verschlüsselt im Cache. Jede Änderung am Regelwerk ist ein Git-Commit. Rote Artikel mit Befund im `rejected/`-Verzeichnis — Fehler werden nicht versteckt.
