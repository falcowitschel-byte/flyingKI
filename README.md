<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<!-- SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH -->
# Dokumentensuche

Ein kleines Werkzeug, mit dem man eigene Ordner durchsuchen kann: PDF, Word, Excel, E-Mails und Textdateien. Es
läuft auf dem eigenen Rechner und braucht kein Internet. Entstanden ist es für die eigene Ablage mit Normen,
Merkblättern und Projektakten. Wer mag, kann es frei nutzen, ändern und weitergeben.

Das ist ein privates Hobbyprojekt. Es gibt keine Gewähr und keine zugesagte Unterstützung. Fehlerberichte und
Verbesserungen sind trotzdem willkommen. Das Projekt heißt flyingKI
(<https://github.com/falcowitschel-byte/flyingKI>), das Programm darin `dokumentensuche`.

Die Dokumentensuche ist ein Baukasten. Der Kern sucht in Ordnern. Alles Weitere lässt sich einzeln dazunehmen
oder abschalten, zum Beispiel Normenerkennung, Texterkennung für Scans, ein MCP-Server für KI-Assistenten oder eine
eigene KI. Was abgeschaltet ist, wird nicht geladen. Nichts lädt sich von selbst aus dem Internet nach.

Eingeben kann man ein Wort, eine Wortgruppe, eine Frage oder einen ganzen eingefügten Absatz. Zu jedem Treffer steht
dabei, warum er gefunden wurde: über das Wort selbst, eine Stammform, ein Teilwort, ein Synonym oder (mit der
Bedeutungssuche) über ähnlichen Inhalt.

## Schnellstart für Einsteiger

Voraussetzung ist Python 3.14; 3.12 geht auch, 3.13 ist erlaubt, aber nicht eigens getestet (Windows: von
python.org, beim Installieren „Add to PATH“ anhaken). Die Installation nimmt die neueste passende Fassung.

1. Diesen Ordner entpacken und darin die Installation starten.
   - Windows (PowerShell): `powershell -ExecutionPolicy Bypass -File install.ps1`
   - Linux und macOS: `./install.sh`

   Ohne Internet geht es mit der Wheelhouse-Datei aus dem Release, die als Pfad angehängt wird, zum Beispiel
   `./install.sh dokumentensuche-0.2.11-wheelhouse-linux-cp314.zip`. Die Datei muss zur Python-Fassung passen
   (`-cp314` für Python 3.14, `-cp312` für 3.12); sonst bricht die Installation mit einem Hinweis ab. Für den MCP-Server, die Nachsortierung oder die
   Bedeutungssuche die Datei mit `-mcp`, `-reranker` bzw. `-semantik` nehmen und `--mcp`, `--reranker` bzw.
   `--semantik` anhängen. Für mehrere Bausteine die Wheels der Dateien in einen gemeinsamen Ordner legen und den
   Ordner angeben.
2. Die Datei `dokumentensuche.toml` im Ordner `.dokumentensuche` des Benutzerverzeichnisses öffnen und unter
   `pfade` den Ordner eintragen, der durchsucht werden soll. Unter Windows den Pfad mit `/` schreiben
   (`"C:/Users/Name/Dokumente"`) oder in einfache Anführungszeichen setzen (`'C:\Users\Name\Dokumente'`).
3. Den Index aufbauen: `dokumentensuche aufbauen` (Windows:
   `%LOCALAPPDATA%\dokumentensuche\venv\Scripts\python -m dokumentensuche aufbauen`). Der erste Lauf liest alle
   Dateien und dauert je nach Menge Minuten bis Stunden. Danach liest er nur noch neue und geänderte Dateien.
4. Suchen: `start-web.sh` bzw. `start-web.cmd` starten und im Browser <http://127.0.0.1:8765> öffnen. Alternativ
   in der Konsole: `dokumentensuche suchen Wärmebrücke Fenster`.

## Baukasten: was brauche ich wofür?

| Baustein | wofür | zusätzlich nötig | Schalter |
|---|---|---|---|
| Kern: Ordner durchsuchen | Volltextsuche mit Seite und Auszug | nichts (tantivy, pypdfium2) | immer an |
| Kommandozeile | Suchen, Aufbauen, Lesen in der Konsole | nichts | Befehl `dokumentensuche` |
| Weboberfläche | Suchen im Browser, Ordner und Dateien öffnen | nichts | Befehl `dokumentensuche web` |
| MCP-Server | Suche für KI-Assistenten und Agenten (stdio oder HTTP) | `install.sh --mcp` bzw. `install.ps1 -Mcp` | Befehl `dokumentensuche mcp [--http]` |
| Normenerkennung | Nummer, Teil, Ausgabe, Stand (neueste, ersetzt, Entwurf) | nichts | `[bausteine] normen` |
| Verknüpfungen und Vorausschau | Ausgaben, Beiblätter, Verweise, Hinweise auf Tabellen und neuere Ausgaben | nichts | `[bausteine] verknuepfungen` |
| Vervollständigung | Nummern beim Tippen ergänzen (`bv25` → `BV-25-041 – …`) | nichts | `[bausteine] vervollstaendigung` |
| Leistungsmodus | im Akkubetrieb oder bei wenig Speicher sparsam arbeiten | nichts | `[bausteine] leistungsmodus` |
| Synonyme | Wärmebrücke findet auch Kältebrücke | nichts | `[bausteine] synonyme` |
| Bedeutungssuche | findet auch Stellen, die dasselbe mit anderen Worten sagen (eine Frage in Alltagssprache findet die Stelle im Amtsdeutsch) | `install.sh --semantik`, dann `dokumentensuche zusatz bedeutung` (Download nach Rückfrage, rund 470 MB, auf der Platte bleiben rund 66 MB) und `dokumentensuche aufbauen` | `[bausteine] bedeutung = true` (Vorgabe aus) |
| Reranker | Treffer im starken Modus nachsortieren | `install.sh --reranker`, dann `dokumentensuche zusatz reranker` (Download nach Rückfrage, rund 470 MB) | `[bausteine] reranker`, je Sammlung `nachsortierung` (Vorgabe `aus`) |
| Fragewörter | „warum“, „dass“, „du“ zählen nicht als Suchbegriff | nichts | `[bausteine] fragewoerter` |
| Fragenbrücke | Fragen in Alltagssprache finden die Stelle im Fachtext | je Sammlung eine selbst erzeugte JSONL-Datei mit Begriffen und Beispielfragen (z. B. von einem Sprachmodell) | `[bausteine] fragenbruecke = true` (Vorgabe aus), je Sammlung `fragenbruecke` |
| Texterkennung (OCR) | Scans ohne Textebene lesen | Tesseract selbst installieren | `[bausteine] ocr` |
| Paperless-ngx | ein Paperless-Archiv als Quelle | laufendes Paperless und ein Token | Sammlung mit `art = "paperless"` |
| Eigene KI | Suchbegriffe je Dokument, Synonymvorschläge, Suchvorschläge | ein lokales Modell (Ollama, llama.cpp, LM Studio) oder ein Online-Dienst | `ki_url`, `[bausteine] ki`, je Sammlung `ki` |

Alle Schalter stehen mit ihren Vorgaben in `dokumentensuche.beispiel.toml`. Nötig ist nur eine Sammlung mit
`name` und `pfade`. Unbekannte oder falsch eingeordnete Einstellungen bricht die Suche nicht ab, sondern meldet
sie mit einem Vorschlag („steht an der falschen Stelle … Meinten Sie [allgemein] max_zeichen?“).

## Empfohlener Betrieb

Gemessen an 626 Normen und Regelwerken (247 Prüffragen: 131 Fach-, 50 Kontroll-, 30 Alltagsfragen, 36 neue Fragen)
und an Vergleichssystemen, Stand 0.2.10/0.2.11, Dezember 2026. Zählweise: Rang des ersten passenden Dokuments.

| Einstellung | Empfehlung | Messung |
|---|---|---|
| Wortsuche | immer, Hauptweg | mit Normprofil Platz 1 bei 122 von 131 Fach-, 43 von 50 Kontroll-, 12 von 30 Alltags- und 29 von 36 neuen Fragen; Antwort rund 20 ms (p50) |
| Normprofil (`profil = true`, `profil_gewicht = 4`, `profil_begriffe` mit Praxisbegriffen) | für Normen und Regelwerke | Platz 1 (Messung 0.2.10 mit Bedeutungssuche): Fach 120 statt 115, Kontrolle 43 statt 41, Alltag 13 statt 10, neue Fragen 29 statt 23 von 36; Zeit unverändert |
| Bedeutungssuche (`[bausteine] bedeutung`) | aus (Vorgabe ab 0.2.11) | Prüfbank: Platz 1 gesamt 205 statt 206 (Fach 120 statt 122); Kopie eines Betriebsindex: Platz 1 gesamt 202 statt 204, Platz 3 gleich (228), Alltag Platz 1 +1; Antwort 150 statt 22 ms; Aufbau 2 h 21 min auf 6 Kernen für 51 907 Abschnitte, 0,95 GB Speicher |
| Cross-Encoder (`nachsortierung`) | aus (Vorgabe ab 0.2.11) | Fach Platz 1: 99 statt 115; nur bei Alltagsfragen Platz 10 besser (25 statt 22); +1,5 s und +0,7 GB je Suche |
| Fragenbrücke (`[bausteine] fragenbruecke`) | aus; Baustein für eigene Anwendungen (z. B. einen Kunden-Chat mit festen Beispielfragen) | ohne Cross-Encoder kaum Wirkung (±1 auf Platz 1) |
| Stufe auf dem Laptop | `akku` | gleiche Treffer wie pc, kürzere Antwortzeit, wenig Strom |

**Wann die Bedeutungssuche sinnvoll ist:** kleine Sammlungen (bis einige zehntausend Abschnitte), deren Leser in
Alltagssprache fragen und deren Texte andere Wörter benutzen, etwa Merkblätter für Kunden; dazu ein Rechner mit Zeit
für den Aufbau oder ein schneller Einbettungsdienst. **Wann nicht:** Normen, Gesetze und Fachtexte, nach denen mit
Fachbegriffen oder Nummern gesucht wird (dort gleich oder schlechter, siehe oben), und große Sammlungen auf einem
Rechner ohne Grafikkarte (Stunden Aufbau für wenige Fragen Gewinn). Eine reine Vektorsuche (bge-m3, int8) erreichte
an denselben Normen Platz 1 bei 82 von 131 Fach- und 37 von 50 Kontrollfragen nach 7,2 h Einbettung.

**Fäden der Rechenbibliotheken (ab 0.2.11):** Ohne Grenze rechnet numpy (OpenBLAS) mit allen Kernen des Rechners.
Bei einer Suche mit Bedeutungsvektoren ist das langsamer als wenige Fäden und unter einer Kernquote stark gedrosselt.
Die Stufe setzt deshalb `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS` und `RAYON_NUM_THREADS`
(tokenizers), bevor numpy oder onnxruntime geladen werden; selbst gesetzte Werte haben Vorrang.

Messung an derselben Prüfbank mit Bedeutungssuche (Suchprozess auf 6 Kernen eines Servers mit vielen Kernen, Median aus
bis zu vier Läufen, p50 je Frage für 211 alte und 36 neue Fragen). Die Treffer waren in allen Läufen gleich.

| Stufe | Fäden Bibliotheken / ONNX Runtime | p50 ohne Grenze (0.2.10) | p50 0.2.11 | CPU-Last |
|---|---|---|---|---|
| akku | 1 / 2 | 114 / 135 ms | 74 / 77 ms | 488 % → 155 % |
| laptop | 2 / 4 | 155 / 153 ms | 92 / 101 ms | 478 % → 325 % |
| pc | 2 / 4 (bisher 8) | 208 / 218 ms | 92 / 99 ms | 448 % → 317 % |
| akku, Quote 2 Kerne | 1 / 2 | 244 / 280 ms | 89 / 97 ms | |
| pc, Quote 4 Kerne | 2 / 4 | 254 / 285 ms | 96 / 106 ms | |
| Wortsuche allein, pc | 2 / 4 | 21 / 19 ms | 19 / 17 ms | |

**Index zusammenlegen (ab 0.2.11):** Wird eine Sammlung neu gelesen (neue Begriffsdatei, höhere Zeichengrenze,
geänderte Dateien), bleiben die ersetzten Abschnitte bis zum Zusammenlegen der Indexteile in der Wortstatistik und
verschieben die Reihenfolge leicht. Ab 5 000 ersetzten Einträgen und mindestens 2 % des Index schreibt `aufbauen`
den Index aus den gespeicherten Abschnitten neu, ohne die Dateien erneut zu lesen (Prüfbank: 52 876 Abschnitte
in 64 s statt 11 min für einen Neuaufbau, danach dieselben Treffer wie frisch aufgebaut). `aufbauen --zusammenlegen`
erzwingt es auch unter der Schwelle. Ein Nachführlauf ohne Änderung liest dafür nur `meta.json` und bleibt so schnell
wie bisher (0,25 s). Indizes aus Versionen vor 0.2.11 brauchen einmal `aufbauen --neu`, weil ihnen die Felder je
Dokument fehlen.

## Mit KI-Assistenten und Agenten nutzen

- **Lokal (Claude Code, Claude Desktop, Codex und andere MCP-Clients):** MCP über stdio, der Client startet den
  Server selbst.

  ```json
  {"mcpServers": {"dokumentensuche": {"command": "/home/<nutzer>/.dokumentensuche-venv/bin/python",
                                      "args": ["-m", "dokumentensuche", "mcp"]}}}
  ```

  Für Claude Code geht dasselbe mit `claude mcp add dokumentensuche -- <venv>/bin/python -m dokumentensuche mcp`,
  für Codex mit `codex mcp add dokumentensuche -- <venv>/bin/python -m dokumentensuche mcp`. Unter Windows ist
  `<venv>` `%LOCALAPPDATA%\dokumentensuche\venv` und das Programm `Scripts\python.exe`.

- **Auf einem Server oder in einem Container:** `dokumentensuche mcp --http` bietet MCP über streamable HTTP an
  (Vorgabe `http://127.0.0.1:8766/mcp`). Adresse und Port stehen unter `[server]`. Bei einer anderen Adresse als
  127.0.0.1 erscheint beim Start ein Hinweis in der Konsole. Mit der Umgebungsvariable `DOKUMENTENSUCHE_TOKEN`
  verlangen Weboberfläche und MCP ein Zugriffstoken (`Authorization: Bearer <Token>`). Die Weboberfläche öffnet man
  dann einmal mit `http://<adresse>:8765/#token=<Token>`. Ein Beispiel für Docker liegt in `beispiele/server/`
  (Weboberfläche und MCP in je einem Container, ohne Root-Rechte, Dateisystem nur lesend, 1 GB Speichergrenze,
  Ports nur an 127.0.0.1). Clients senden das Token als Kopfzeile, zum Beispiel
  `claude mcp add --transport http dokumentensuche http://127.0.0.1:8766/mcp --header "Authorization: Bearer <Token>"`.
- **Mit einer Online-KI:** Der MCP-Server liefert Fundstellen und Seiten an den Assistenten. Was der Assistent damit
  macht, entscheidet seine eigene Einrichtung.

Der Server nutzt das MCP-SDK 2 und bedient sowohl Clients mit dem bisherigen Handshake als auch solche mit dem
Protokollstand 2026-07-28.

Werkzeuge des MCP-Servers, alle nur lesend: `suchen`, `vervollstaendigen`, `lesen`, `verknuepfung`, `status`.
`suchen` antwortet knapp (Fundstelle, Seite, kurzer Auszug, wie gefunden); mit `ausfuehrlich=true` kommen die
Auszüge in voller Länge und als JSON. Steht eine Aktennummer in der Frage, kommt zuerst die Akte mit Ordner und
Dateien. Den Wortlaut einer Stelle holt der Assistent danach mit `lesen`. Wer mag, gibt bis zu vier
`umformulierungen` mit; nötig ist das nicht, die Suche erweitert die Frage selbst.
`lesen` nimmt die Quelle als `D123` oder als Dateinamen (auch ohne Endung). Ohne Seite kommt ein kurzes Dokument
ganz, ein langes (über rund 12 000 Zeichen) nur mit dem Anfang und einer Inhaltsübersicht samt Seitenzahlen.
Unbekannte Werte bei `dokumentart` oder `sammlung` meldet `suchen` mit den vorhandenen Werten und sucht ohne sie.

## Eigene KI einbinden

Die KI ist ein Zusatz und ersetzt keine Suche. Angebunden wird jeder Dienst mit OpenAI-kompatibler Schnittstelle
(`/chat/completions`) oder die Anthropic-Messages-API. Beispiel mit Ollama:

```bash
ollama pull qwen3:4b
```

```toml
[allgemein]
ki_url = "http://127.0.0.1:11434/v1"
ki_modell = "qwen3:4b"
ki_parameter = { reasoning_effort = "none" }   # Denken aus; think = false wirkt über /v1 nicht
```

Für einen Online-Dienst `ki_url`, `ki_modell` und `ki_schluessel_variable` (Name der Umgebungsvariable mit dem
Schlüssel) eintragen; `ki_api = "anthropic"` wählt die Anthropic-Schnittstelle, `auto` erkennt sie an der Adresse.

| Funktion | Befehl | Wirkung |
|---|---|---|
| Begriffe | `dokumentensuche ki begriffe` | rund 25 Suchbegriffe je Dokument nach `<Datenordner>/ki/begriffe.jsonl`, fortsetzbar; wirksam nach `aufbauen --neu`, abschaltbar mit `ki_begriffe = false`; gilt für Sammlungen ohne eigenes `profil_begriffe` (siehe „Normprofil je Sammlung“). Die Begriffe gelten für das ganze Dokument: Sie helfen, das Dokument zu finden, nicht die Stelle darin. Für Stellen ist die Bedeutungssuche gedacht |
| Synonyme | `dokumentensuche ki synonyme`, danach `… --pruefen` | Vorschläge stehen als „vorgeschlagen“ in `ki/synonyme.toml` und wirken erst nach Bestätigung |
| Suchvorschläge | Weboberfläche | nur im starken Modus und bei wenigen Treffern: höchstens 3 Vorschläge „Versuchen Sie auch …“, nie automatisch ausgeführt |
| Löschen | `dokumentensuche ki loeschen --was begriffe\|synonyme\|protokoll\|zustimmung` | einzeln löschbar |

Welche Sammlung Text an die KI gibt, steht je Sammlung unter `ki`:

- `lokal` (Vorgabe): nur an eine KI auf diesem Rechner (`127.0.0.1`, `localhost`).
- `online`: auch an andere Adressen. Beim ersten Mal erscheint der Hinweis „Text aus Ihren Dokumenten wird an
  <Anbieter> gesendet“ und muss einmal bestätigt werden (`dokumentensuche ki zustimmen --sammlung <name>` oder
  `ki_bestaetigt = true` in der Sammlung). Danach fragt die Suche nicht mehr.
- `aus`: keine KI für diese Sammlung.

Eigene Suchanfragen (Suchvorschläge, Synonyme aus schwachen Suchen) gehen nur an eine lokale KI, außer
`ki_anfragen_online = true`. Dokumenttext wird der KI als abgegrenzter Inhalt übergeben, nie als Anweisung.

**KI-Nachsortierung** (Vorgabe aus): Ein Sprachmodell über `ki_url` benotet in den Stufen aus `reranker_ki_stufen`
die besten `reranker_ki_kandidaten` Abschnitte (Vorgabe 20, je `reranker_ki_zeichen` = 1 600 Zeichen) mit 0–3
(beantwortet direkt … passt nicht). Sortiert wird nach Note, bei gleicher Note bleibt die Reihenfolge des
Cross-Encoders (oder der Rangfusion ohne ihn). Ist die beste Note kleiner als `reranker_ki_schwach_unter` (Vorgabe 1,
also „alles 0“), meldet die Suche „Keine sichere Fundstelle“. Abschnitte aus Sammlungen, die laut `ki` nicht an
diese KI dürfen, werden nicht gesendet und behalten ihren Platz. Antwortet die KI nicht (`reranker_ki_zeitlimit`,
Vorgabe 30 s) oder unlesbar, bleibt die Reihenfolge ohne KI, der Hinweis sagt es, und 60 s lang gibt es keinen
neuen Versuch. Höchstens 2 Anfragen gleichzeitig. `reranker_ki_modell` wählt ein anderes Modell als `ki_modell`;
`genau=false` schaltet die Nachsortierung für eine Suche ab. Jede Suche kostet einen KI-Aufruf (gemessen mit
qwen4:35b-a3b auf einem eigenen KI-Rechner rund 5–6 s je Suche).

```toml
[allgemein]
ki_url = "http://ki-rechner:11434/v1"
ki_modell = "qwen4:35b-a3b"
ki_parameter = { reasoning_effort = "none" }   # Ollama /v1: Denken aus (think = false wirkt dort nicht)
reranker_ki_stufen = ["max"]
```

Hinweis Ollama: Über die OpenAI-Schnittstelle (`/v1`) schaltet `think = false` das Denken nicht ab (gemessen mit
Ollama 0.40.22: Antwort mit Denkteil, rund 10× langsamer); `reasoning_effort = "none"` wirkt.

Wer Online-Modelle nutzt, prüft selbst, ob die Lizenzen der Dokumente und der Datenschutz das zulassen.

## Bedeutungssuche

Die Wortsuche findet Stellen, in denen die gesuchten Wörter (oder ihre Stammformen, Teilwörter, Synonyme) stehen.
Die Bedeutungssuche findet zusätzlich Stellen, die dasselbe anders ausdrücken. Dafür rechnet ein kleines Sprachmodell
jeden Abschnitt einmal beim Aufbau in eine Zahlenreihe um; bei der Suche wird nur noch die Frage umgerechnet. Beide
Trefferlisten werden zusammengeführt. Ein Chat-Modell braucht es dafür nicht, und es geht nichts ins Netz.

Ab 0.2.11 ist sie in der Vorgabe aus (Messung im Abschnitt „Empfohlener Betrieb“). Einschalten:

```bash
./install.sh --semantik              # Windows: install.ps1 -Semantik
dokumentensuche zusatz bedeutung     # lädt multilingual-e5-small (MIT-Lizenz) nach Rückfrage, prüft die Prüfsumme
# in der Konfiguration: [bausteine] bedeutung = true
dokumentensuche aufbauen             # rechnet die Abschnitte um, später nur neue und geänderte
```

Treffer, die nur über ähnlichen Inhalt kommen, tragen den Vermerk „über Bedeutung gefunden“ (Web, Konsole, MCP).
Enthält kein Abschnitt die Suchwörter, sagt die Suche das dazu. Ist schon der ähnlichste Abschnitt dem Modell nur
entfernt ähnlich (unter `schwach_unter` in `bedeutung.json`, beim eingebauten Modell 0,842), meldet die Suche
„Keine sichere Fundstelle“, auch ohne Reranker. Mit Reranker ordnet dieser die besten Abschnitte beider Wege neu
und meldet dasselbe, wenn keiner wirklich passt. Bei eingefügten Absätzen (mehr als 12 Suchbegriffe) mischt er nur
mit der bisherigen Reihenfolge, weil er lange Fragen nur gekürzt sieht.

| | |
|---|---|
| Aufbau | rund 40 s je 1 000 Abschnitte im starken Modus (4 Kerne, rund 320 MB Speicher), rund 100 s im sparsamen Modus (1 Kern, unter 300 MB) |
| Platz | rund 0,4 KB je Abschnitt (100 000 Abschnitte rund 40 MB) |
| Suche | rund 40–100 ms mehr je Frage; mit Reranker rund 0,4–0,7 s (20 Abschnitte, 8 Kerne) |

Die Bedeutung zählt weniger, wenn schon die besten Wort-Treffer alle Suchbegriffe enthalten; so bleiben genaue
Fachbegriffe und Normnummern vorn, und umschriebene Fragen profitieren trotzdem.

Ein stärkeres Modell lässt sich mit `bedeutung_ordner` einbinden: ein Ordner mit `model.onnx`, `tokenizer.json`
und `bedeutung.json` (`{"name": "…", "pooling": "cls" oder "mean", "laenge": 256, "frage_praefix": "",
"text_praefix": "", "schwach_unter": 0.85}`; `schwach_unter` ist optional und je Modell an eigenen Fangfragen
einzustellen). Gemessen wurde zum Beispiel granite-embedding-311m-multilingual-r2 (Apache-2.0, Datei
`onnx/model_quint8_avx2.onnx`): bessere Treffer bei umschriebenen Fragen, aber etwa fünfmal so lange Aufbauzeit und
rund 900 MB Speicher beim Aufbau.

Statt des eingebauten Modells geht auch ein eigener Dienst mit `/embeddings`-Schnittstelle, zum Beispiel Ollama:

```bash
ollama pull qwen3-embedding:0.6b
```

```toml
[allgemein]
bedeutung_url = "http://127.0.0.1:11434/v1"
bedeutung_modell = "qwen3-embedding:0.6b"
```

Mit `bedeutung_kapitel = true` unter `[allgemein]` steht vor jedem Abschnitt zusätzlich die geltende gegliederte
Überschrift (etwa „4.14.1. Anwendungsbereich …“), die der Aufbau im Text erkennt. Das hilft bei langen,
nummerierten Regelwerken; am Prüfsatz war es bisher nicht eindeutig besser, daher ist es aus. Umschalten rechnet
alle Vektoren neu.

Danach `dokumentensuche aufbauen`. Wechselt das Modell, rechnet der Aufbau alle Abschnitte neu. Für einen Dienst
außerhalb dieses Rechners erscheint ein Hinweis, dass Dokumenttext dorthin geht; er wird einmal mit
`bedeutung_bestaetigt = true` bestätigt. Abschalten mit `[bausteine] bedeutung = false` (Vorgabe).

**Dienst und lokales Modell zusammen** (z. B. großes Modell auf einem KI-Rechner im Netz, kleines lokal): Sind
`bedeutung_url` und ein lokales Modell eingestellt, rechnet der Aufbau beide Vektorsätze (`bedeutung/` lokal,
`bedeutung-netz/` vom Dienst). Die Suche nutzt den Dienst in den Stufen aus `bedeutung_url_stufen` (Vorgabe: alle)
und sonst das lokale Modell. Antwortet der Dienst nicht innerhalb von `bedeutung_url_zeitlimit` Sekunden (Vorgabe
10), sucht sie mit dem lokalen Modell weiter, schreibt „Bedeutungsdienst … nicht erreichbar: lokale
Bedeutungssuche“ in den Hinweis und fragt den Dienst 60 s lang nicht erneut. `bedeutung_url_beide = true` nimmt die
Kandidaten beider Modelle in die Rangfolge. `bedeutung_url_schwach_unter` ist die Schwelle für „Keine sichere
Fundstelle“ beim Dienst (je Modell an eigenen Fangfragen einstellen). Modelle mit Anweisung vor der Frage bekommen
sie über `bedeutung_frage_praefix`, für qwen3-embedding etwa
`"Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:"`. Vektoren eines Dienstes,
die bis 0.1.1 in `bedeutung/` lagen, zieht der nächste Aufbau einmal nach `bedeutung-netz/` um.

```toml
[allgemein]
bedeutung_ordner = "<lokales Modell, z. B. Granite>"
bedeutung_url = "http://ki-rechner:11434/v1"
bedeutung_modell = "qwen3-embedding:8b"
bedeutung_url_stufen = ["max"]
bedeutung_bestaetigt = true
```

## Fragen in Alltagssprache

Wer eine ganze Frage eintippt („Was muss ich prüfen, bevor ich die Fassade dämme?“), benutzt oft andere Wörter als der
Fachtext. Dafür gibt es seit 0.2.7 drei Hilfen. Jede lässt sich einzeln abschalten.

**Fragewörter zählen nicht.** Wörter wie „warum“, „bevor“, „dass“, „wodurch“ und die Du-Form („du“, „dein“) stehen in
Fragen, aber kaum in Fachtexten. Sie gelten wie „der“ oder „und“ nicht als Suchbegriff. Am BMF-Prüfsatz änderte das
nichts; bei den Fragen in Alltagssprache fand es eine Stelle neu auf Platz 1 und verlor zwei andere. Abschalten mit
`[bausteine] fragewoerter = false`; das wirkt nur auf die Abfrage, ein Neuaufbau ist nicht nötig.

**Gelockerte Abfrage (Vorgabe aus).** Ein Abschnitt muss 60 % der Suchbegriffe enthalten. Mit `locker_unter = 20`
unter `[allgemein]` hängt die Suche, wenn diese strenge Abfrage weniger als 20 Abschnitte findet, die Treffer einer
gelockerten Abfrage an, bei der ein Begriff genügt. Die strengen Treffer bleiben vorn. Gedacht ist das für lange,
ausformulierte Fallfragen über viele kurze Lehrtexte. Am BMF-Prüfsatz kostete es dagegen Treffer (Sachfragen
unter den ersten 3: 23 statt 27 von 30), weil die zusätzlichen Abschnitte in die Nachsortierung drängen. Deshalb ist
es nur ein Schalter für eigene Sammlungen, die man vorher mit `dokumentensuche pruefen` misst.

**Cross-Encoder je Sammlung.** Der Reranker (Cross-Encoder) hilft nicht bei jeder Art von Frage. Gemessen am 19.12.2026:

| Prüfsatz | ohne Cross-Encoder | mit Cross-Encoder |
|---|---|---|
| Sachfragen an BMF-Schreiben und UStAE, Seite unter den ersten 3 (30 Fragen) | 19 | 27 |
| „Welche Norm regelt …“, richtige Norm auf Platz 1 (131 Fragen, 626 Normen) | 115 | 99 |

Bei Fragen nach einem Dokument zieht er einzelne gut passende Abschnitte anderer Dokumente nach vorn. Deshalb lässt
er sich je Sammlung einstellen:

```toml
[[sammlung]]
name = "normen"
pfade = ["<Normenordner>"]
nachsortierung = "aus"      # allein (Vorgabe), gemischt oder aus
```

`allein` ordnet die besten Abschnitte neu (wie bisher), `gemischt` verbindet seine Reihenfolge mit der bisherigen,
`aus` lässt ihn weg; dann wird er auch nicht geladen. Die Vorgabe für alle Sammlungen steht unter `[allgemein]
nachsortierung`. Wer über mehrere Sammlungen mit verschiedenen Einstellungen sucht, bekommt `gemischt`. Die Stufen
(akku bis max) gelten weiter: In Stufe akku gibt es keine Nachsortierung.

**Fragenbrücke.** Jeder Abschnitt kann ein eigenes, unsichtbares Wortfeld bekommen: Begriffe, Synonyme und
Beispielfragen in Alltagssprache, die zu diesem Abschnitt passen. Wer dann „Was kostet es, wenn ich zu spät
abgebe?“ fragt, findet den Abschnitt über „Verspätungszuschlag“, obwohl das Wort „kosten“ dort nicht steht. Die Texte
erzeugt man selbst, einmal je Abschnitt, etwa mit einem Sprachmodell. Das Paket liest sie nur ein.

```bash
dokumentensuche abschnitte --sammlung wissen --ausgabe abschnitte.jsonl   # Vorlage: alle Abschnitte mit Text
# … daraus mit einem eigenen Werkzeug fragenbruecke.jsonl erzeugen …
dokumentensuche aufbauen                                                  # liest die Sammlung neu
```

```toml
[[sammlung]]
name = "wissen"
pfade = ["<Ordner>"]
fragenbruecke = "<Pfad>/fragenbruecke.jsonl"
fragenbruecke_gewicht = 0.5        # Abschnittstext zählt 3,0, Titel 2,0
fragenbruecke_bedeutung = true     # Text auch in die Bedeutungssuche
```

Eine Zeile je Abschnitt:

```json
{"datei": "Steuer/Merkblatt.pdf", "abschnitt": 3, "text": "Verspätungszuschlag ; zu spät ; Frist\nWas passiert, wenn ich die Erklärung zu spät abgebe?", "pruef": "5f1c0a9e2b7d4c31"}
```

- `datei` und `abschnitt` wie in `dokumentensuche abschnitte` (Pfad relativ zum Sammlungsordner, Abschnitt ab 0).
- `text`: höchstens 4 000 Zeichen. Fehlt ein Abschnitt in der Datei, bleibt sein Feld leer.
- `pruef` (optional) aus derselben Ausgabe: Ändert sich der Abschnitt später, passt der Prüfwert nicht mehr. Der
  Eintrag wird dann nicht verwendet, und der Aufbau meldet, für wie viele Abschnitte die Brücke neu zu erzeugen ist.
- Ändert sich die Datei oder `fragenbruecke_bedeutung`, liest der nächste Aufbau die Sammlung neu. Das Gewicht wirkt
  sofort.
- Der Text wird nie angezeigt. Kam ein Treffer nur über die Brücke, steht bei „Gefunden über“ „nur im Wortfeld der
  Fragenbrücke“.
- Ein Index aus einer Version vor 0.2.7 hat das Feld noch nicht; mit der ersten Fragenbrücke baut der Aufbau ihn
  einmal neu.

Gemessen am BMF-Prüfsatz (Stufe pc, Granite, Cross-Encoder): Fragen in Alltagssprache fanden die richtige Seite unter
den ersten 3 in 12 statt 10 von 25 Fällen, die Sachfragen in 28 statt 27 von 30. Fehlalarme („bitte prüfen“ bei einer
echten Frage) gingen bei den Sachfragen von 6 auf 3 zurück, bei den Alltagsfragen von 28 auf 21. Die Suche blieb
gleich schnell, der Index wuchs um rund 14 %. Bei Fragen, die schon in Fachsprache gestellt sind, brachte sie kaum
etwas.

Zum Datenweg: Wer die Abschnitte an ein Sprachmodell gibt, gibt den Text seiner Dokumente weiter. Eigene oder fremde
vertrauliche Unterlagen gehören dann nur an ein Modell auf dem eigenen Rechner oder an einen Dienst, der diese Daten
sehen darf. Bei öffentlichen Texten wie Gesetzen ist das unkritisch. Ein Auftrag je Abschnitt kann etwa lauten:
„Nenne 10 bis 15 Begriffe und Synonyme, die ein Laie für diesen Inhalt verwenden würde, und 3 bis 5 Fragen in
Alltagssprache, die dieser Abschnitt beantwortet. Nur Begriffe und Fragen, keine Erklärungen.“

## Fachdetails

### Installation

| | |
|---|---|
| Betriebssystem | Windows 10/11 x64 oder Linux x86_64; macOS mit Internetinstallation (nicht getestet) |
| Python | 3.14 (64 Bit) empfohlen, 3.12 getestet, 3.13 erlaubt; Release-Wheelhouses für 3.14 (`-cp314`) und 3.12 (`-cp312`) |
| Arbeitsspeicher | Suche rund 40–150 MB, mit Bedeutungssuche rund 250 MB, mit Reranker rund 450 MB; Aufbau unter 300 MB im sparsamen und unter 750 MB im starken Modus |
| Festplatte | Programm: Kern rund 40 MB, mit MCP rund 80 MB, Reranker oder Bedeutungssuche zusätzlich rund 200 MB, dazu je Modell 30–70 MB (gekürzt und auf int8 umgerechnet); der ungerundete Reranker für die Stufen pc und max (`model_genau.onnx`) zusätzlich rund 125 MB. Index: zum Beispiel 175 MB für 626 Norm-PDF oder 290 MB für 22 650 Projektdateien |

Die Installation legt eine eigene Python-Umgebung an (Windows `%LOCALAPPDATA%\dokumentensuche\venv`, Linux und
macOS `~/.dokumentensuche-venv`). Sie installiert nur die Pakete aus `requirements.lock` und, mit `--mcp`, `--reranker` oder
`--semantik`, zusätzlich aus `requirements-mcp.lock`, `requirements-reranker.lock` bzw. `requirements-semantik.lock`. Jedes Paket wird gegen seine
Prüfsumme geprüft (`pip --require-hashes`). Die Wheelhouse-Dateien des Releases enthalten dieselben Pakete für die
Installation ohne Internet; ihre Prüfsumme steht in der `.sha256`-Datei daneben.

### Sammlungen

Eine Sammlung ist ein Ordner (Vorgabe), ein Paperless-ngx-Archiv (`art = "paperless"`) oder eine vorhandene
Normensuche (`art = "normen"`). Die Klasse `privat` oder `oeffentlich` ist ein Etikett zum Filtern, auch je
Unterordner (`klassen`). Ordner lassen sich ausschließen (`ausschluss_ordner`).

Akten: Eine CSV-Liste mit einer Zeile je Akte (`aktenverzeichnis`) verknüpft Ordner mit Nummer, Kunde, Objekt und
Leistung. Jede Akte wird dann als eigener Treffer gefunden, und die Vervollständigung zeigt den Klartext.

### Was gelesen wird

| | |
|---|---|
| Text gelesen | PDF, DOCX/DOCM, XLSX/XLSM, PPTX, EML, TXT, MD, CSV, TSV, HTML, VTT/SRT |
| nur über Namen und Ordner findbar | Bilder, Videos, Audio, Archive, CAD und alle anderen Endungen |
| gar nicht aufgenommen | Programmcode, Programme, Systemdateien, Datenbanken, JSON und Logs (`ausschluss_endungen`), versteckte Dateien, Office-Sperrdateien `~$…` |
| Größengrenze | Dateien über `max_datei_mb` (Vorgabe 64 MB) nur über Namen und Ordner; Text je Datei höchstens `max_zeichen` (10 000 000), je Tabelle (XLSX, CSV, TSV) höchstens `max_zeichen_tabelle` (1 000 000). Wird gekürzt, meldet der Aufbau Datei und Seite oder Blatt, `status` zählt die gekürzten Dateien, und der Treffer trägt einen Vermerk |
| ausschließen | Ordner mit `ausschluss_ordner`, Dateien mit `ausschluss_muster` (zum Beispiel `["*/Messdaten/*.csv", "*.log.txt"]`) |
| Scans ohne Textebene | mit Tesseract und `ocr = true`, sonst über Namen und Ordner |

Große PDF werden in Stapeln von 16 Seiten gelesen, damit der Speicherbedarf auch bei Dokumenten mit Hunderten
Seiten klein bleibt.

### Normen und Regelwerke

Erkannt werden DIN, DIN EN, DIN EN ISO, DIN/TS, DIN SPEC, VDI, EN, ISO, DVGW, DWA, ATV, VDE, TGL, ÖNORM, SIA,
ASR, TRGS, TRBS, AMEV, RAL sowie Beiblatt, Berichtigung, Änderung (A1 …), Entwurf und Fachbeitrag. Gesetze und
Verordnungen erkennt die Suche an der §-Gliederung und an Kurznamen (GEG, GModG, EnEV, HOAI, BGB, …),
Förderrichtlinien (BEG EM, BEG WG, BEG NWG …), Merkblätter und Formulare am Namen.

Die Ausgabe (JJJJ-MM) kommt aus dem Dateinamen, aus der Kopfzeile späterer Seiten oder vom Deckblatt. Fehler
korrigiert eine CSV-Datei je Sammlung (`korrekturen = "…"`), Semikolon-getrennt:

```text
pfad;dokumentart;nummer;teil;ausgabe
DIN 1946/Fachbeitrag Lüftung.pdf;Fachbeitrag;;;
Alt/DIN_4701_scan.pdf;Norm;DIN 4701;2;1983-03
```

`pfad` ist relativ zur Sammlung, `*` ist erlaubt, leere Zellen ändern nichts.

**Normnummer zuerst.** Enthält die Suche eine Normnummer („DIN EN ISO 6946“, „DIN 4108-2“, „VDI 2035 Blatt 1“,
„DIN 4108 Beiblatt 2“), stehen Dokumente, deren eigene Nummer genau diese ist, vor Dokumenten, die die Nummer nur
erwähnen. Als eigene Nummer gilt die erkannte Kennung oder eine Nummer, mit der Titel oder Dateiname beginnt. Teil
(`-2`, `Teil 2`, `Blatt 2`) und Zusatz (Beiblatt, Berichtigung, Änderung) müssen passen; die Reihe darf vorn länger
sein („ISO 6946“ findet DIN EN ISO 6946 zuerst). Das gilt auch über mehrere Sammlungen und für Treffer der
Normensuche.

**Normprofil je Sammlung.** Jedes Dokument hat ein Profil: Kennung, Titel, Ordner, bei Normen Überschriften des
Inhaltsverzeichnisses und Anwendungsbereich. Es grenzt ab, wofür ein Dokument zuständig ist, und hilft bei Fragen wie
„welche Norm regelt …“. Je Sammlung lässt es sich gewichten und um Begriffe ergänzen, etwa um Fachbegriffe und
Alltagswörter, die ein Sprachmodell oder eine Fachperson einmal je Dokument aufgeschrieben hat:

```toml
[[sammlung]]
name = "normen"
pfade = ["<Normenordner>"]
profil = true                              # false: Feld wird für diese Sammlung nicht abgefragt
profil_gewicht = 4.0                       # Vorgabe 4,0; 0 bis 10 (Abschnittstext 3,0, Titel 2,0)
profil_begriffe = "<Pfad>/begriffe.jsonl"  # optional
```

Eine Zeile je Datei, `datei` relativ zum Sammlungsordner mit `/`:

```json
{"datei": "DIN 4108/DIN 4108-2_2013-02.pdf", "begriffe": ["Mindestwärmeschutz", "Schimmel an Außenwänden vermeiden"]}
```

- Die Begriffe gelten für das ganze Dokument: Sie helfen, das Dokument zu finden, nicht die Stelle darin. Sie werden
  nie angezeigt.
- Ändert sich die Begriffsdatei oder wird sie ein- oder ausgetragen, liest der nächste `dokumentensuche aufbauen` die
  Sammlung neu und meldet, für wie viele Dateien Begriffe vorlagen. Das Gewicht und `profil = false` wirken sofort.
- Fehlt die Datei, warnt der Aufbau und baut die Sammlung ohne Begriffe. Fehlerhafte Zeilen werden gezählt und
  übersprungen.
- Ohne diese drei Schlüssel bleibt alles wie bis 0.2.9: Gewicht aus `[allgemein] profil_gewicht` (Vorgabe 2,0) und
  Begriffe aus `<Datenordner>/ki/begriffe.jsonl` (`dokumentensuche ki begriffe`, abschaltbar mit `ki_begriffe =
  false`). Eine Sammlung mit eigenen Profil-Schlüsseln nimmt nur ihre eigene Datei. `profil_gewicht` oder
  `profil_begriffe` allein schalten `profil = true` ein.

Gemessen an 626 Normen mit Begriffen für 567 davon (Stufe pc, ohne Cross-Encoder): Gewicht 4 mit Begriffen fand die
richtige Norm auf Platz 1 bei 120 statt 115 von 131 Fachfragen, 43 statt 41 von 50 Kontrollfragen und 13 statt 10
von 30 Alltagsfragen; auf 36 vorab festgelegten neuen Fragen bei 29 statt 23. Die Suche blieb gleich schnell.

### Teilwörter

Zusammengesetzte Wörter findet die Suche über eine Teilwortliste („Außenwanddämmung“ findet auch „Dämmung“).
Mitgeliefert ist eine Liste aus frei zugänglichen amtlichen Texten (Gesetze, Verordnungen, Förderrichtlinien).
Besser passt eine Liste aus den eigenen Dokumenten:

```bash
python werkzeuge/teilwoerter.py ~/.dokumentensuche/teilwoerter.txt --index
```

Danach `teilwoerter = "~/.dokumentensuche/teilwoerter.txt"` unter `[allgemein]` eintragen und
`dokumentensuche aufbauen --neu` ausführen. Statt `--index` geht auch `--ordner <Ordner>`.

### Kommandozeile

```text
dokumentensuche suchen Mindestwärmeschutz Wärmebrücken [--sammlung normen] [--art Norm] [-n 10] [--json]
dokumentensuche vervollstaendigen bv25
dokumentensuche lesen D123|Dateiname [--seite 4] [--ganz]
dokumentensuche verknuepfung D123
dokumentensuche aufbauen [--neu] [--zusammenlegen] [--sammlung normen] [--ja]
dokumentensuche status [--ohne-pruefung]
dokumentensuche modus
dokumentensuche web [--port 8765]
dokumentensuche mcp [--http] [--port 8766]
dokumentensuche pruefen fragen.toml
dokumentensuche zusatz liste|reranker|bedeutung|tesseract|paperless|sprachmodell [--ja]
dokumentensuche ki status|zustimmen|begriffe|synonyme|loeschen [--sammlung …] [--pruefen] [--was …]
dokumentensuche abschnitte --sammlung wissen [--ausgabe abschnitte.jsonl]
```

`dokumentensuche pruefen beispiele/fragen.beispiel.toml` misst Top1/3/5/10 für eigene Prüffragen und zeigt den
vorigen Lauf daneben. So lässt sich nachsehen, ob Synonyme, KI-Begriffe oder andere Einstellungen helfen.

### Stufen (Modi)

Die Suche wählt eine von vier Stufen nach dem Rechner. Eine Stufe ist nur eine Vorgabe für Fäden, Nachsortierung und
Trefferzahl; welche Modelle installiert sind (siehe Baukasten), entscheidet die Installation.

| Stufe | wann (automatisch) | Wirkung | empfohlene Ausstattung |
|---|---|---|---|
| akku (= sparsam) | Akku, Energiesparen, unter 1,5 GB frei, unter 4 Kerne, enge Speichergrenze im Container | ohne Nachsortierung, 2 Fäden, 25 Kandidaten, Aufbau mit 1 Faden und Pausen | Wortsuche, dazu Bedeutungssuche mit e5-small |
| laptop | Netzbetrieb, Rechner unter rund 12 GB Arbeitsspeicher | Nachsortierung (int8), 4 Fäden, Aufbau mit 2 Fäden | e5-small oder Granite, Reranker |
| pc (= stark) | Netzbetrieb ab rund 12 GB (oder Größe unbekannt) | Nachsortierung mit dem ungerundeten Reranker (`model_genau.onnx`, falls vorhanden), bis 8 Fäden, Aufbau mit 4 Fäden | Granite, Reranker |
| max | nur ausdrücklich (Server, Gutachten) | wie pc, dazu zweiter Durchgang (beste reine Wort- und Bedeutungstreffer zusätzlich in die Nachsortierung) und mindestens 10 Treffer; Zeit zweitrangig | Granite, Reranker |

Festlegen mit `DOKUMENTENSUCHE_MODUS=akku|laptop|pc|max` oder dauerhaft mit `[allgemein] stufe = "…"`; die alten
Namen `sparsam` und `stark` gelten weiter. Mit `[bausteine] leistungsmodus = false` fragt die Suche das System nicht
ab und arbeitet immer in Stufe akku. Antworten tragen weiter `modus` (sparsam bei akku, sonst stark) und neu
`stufe`. Ohne Nachsortierung liefern alle Stufen dieselben Treffer.

Auch in Stufe max kann keine Suche zusichern, dass bei jeder unbekannten Frage die richtige Stelle dabei ist. Was
sie bietet: jeder Treffer mit Dokument, Seite und wörtlichem Auszug zum Nachprüfen, und den Hinweis „Keine sichere
Fundstelle“, wenn die besten Abschnitte nur entfernt passen (die Treffer werden trotzdem gezeigt).

### Weboberfläche und Sicherheit

Weboberfläche und MCP über HTTP lauschen in der Vorgabe nur auf `127.0.0.1` und prüfen dann die Host-Kopfzeile
fest (Schutz gegen DNS-Rebinding). Mit einer anderen Adresse unter `[server] adresse` prüfen sie gegen die Liste
`[server] hosts`; ist sie leer, nehmen sie jeden Host an und sagen das beim Start. Ist `DOKUMENTENSUCHE_TOKEN`
gesetzt, verlangen alle Abfragen das Token; fehlt es bei einer anderen Adresse, gibt es eine Warnung, aber keine
Sperre. Schreibende Aufrufe verlangen den passenden Origin. Die Seite lädt nichts aus dem Netz, führt keine Inline-Skripte aus
(Content-Security-Policy) und zeigt Dokumenttext und Dateinamen nur als Text. „Datei öffnen“ öffnet nur Dateien aus
den eingestellten Sammlungen.

### Daten und Datenschutz

- Index, Zustand und KI-Ergebnisse liegen im Datenordner `~/.dokumentensuche` (Linux und macOS: nur für den
  Eigentümer lesbar). Er sollte nicht in einem Cloud- oder Sync-Ordner liegen. Wer solche Ordner in
  `DOKUMENTENSUCHE_GESPERRT` oder unter `[allgemein] synchronisierte_ordner` einträgt, bekommt einen Hinweis, wenn
  Datenordner oder Schlüsseldateien darin liegen, und bestätigt ihn einmal beim Aufbau (oder mit
  `aufbauen --ja`). Gesperrt wird nichts.
- Ohne eigene KI und ohne Paperless-Quelle gibt es keine Verbindung nach außen. Zusätze laden nur nach
  Rückfrage. `onnxruntime` (Reranker, Bedeutungssuche) startet mit abgeschalteter Telemetrie.
- Suchanfragen werden nur mit `suchprotokoll = true` gemerkt, und dann nur schwache Suchen, lokal.

### Grenzen

- Die Erkennung von Ausgaben und Dokumentarten ist heuristisch. „neueste“ heißt neueste in der Sammlung, nicht
  „gültig“. Vor fachlichen Aussagen die Seite im Original lesen.
- Tabellen und Formeln werden als Text gelesen; Spaltenbezüge können verloren gehen.
- Ein Index je Rechner; mehrere Nutzer teilen ihn nicht gleichzeitig.
- Windows: Die Tests und eine Probeinstallation mit `install.ps1` laufen bei jedem Push unter Windows Server
  (GitHub Actions, Python 3.12 und 3.14). Der Leistungsmodus über die Windows-API ist nur mit vorgetäuschten
  Systemwerten getestet, ein Dauerbetrieb auf einem Windows-Arbeitsplatz noch nicht.

## Rechtliches

- Das Paket enthält keine Normen und keine anderen fremden Dokumente.
- Für die Rechte an den durchsuchten Dokumenten ist jeder selbst verantwortlich. Normtexte sind meist nur für den
  eigenen Gebrauch lizenziert; Auszüge und Index nicht weitergeben.
- Keine Gewährleistung, siehe Abschnitte 15 und 16 der Lizenz.
- Fremde Pakete und ihre Lizenzen: [DRITTLIZENZEN.md](DRITTLIZENZEN.md).

## Lizenz

Copyright (C) 2026 Energiefabrik Dresden GmbH

Dokumentensuche ist Open Source unter der GNU Affero General Public License 3.0 oder später
(`AGPL-3.0-or-later`, Text in [LICENSE](LICENSE)). Sie dürfen das Programm frei nutzen, ändern und weitergeben,
auch gewerblich. Wer eine geänderte Fassung weitergibt oder als Netzdienst anbietet, muss den Quelltext unter
derselben Lizenz veröffentlichen.

Für andere Lizenzbedingungen: info@energiefabrik-dresden.de
