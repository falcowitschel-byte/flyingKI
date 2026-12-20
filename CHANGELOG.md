<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<!-- SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH -->
# Änderungen

## 0.2.11 – 20.12.2026

**Fäden der Rechenbibliotheken je Stufe.** Ohne Grenze rechnete numpy (OpenBLAS) bei einer Suche mit
Bedeutungsvektoren mit so vielen Fäden, wie der Rechner Kerne hat, auch in Stufe akku, und wurde unter einer Kernquote
stark gedrosselt. Die Stufe setzt jetzt `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS` und
`RAYON_NUM_THREADS` (tokenizers), bevor numpy, onnxruntime oder tokenizers geladen werden: akku 1, laptop 2, pc 2,
max 4 (nie mehr als Kerne). Selbst gesetzte Umgebungsvariablen haben Vorrang. ONNX Runtime nutzt weiter die Fäden der
Stufe (`faeden`), in Stufe pc jetzt 4 statt 8. Gemessen an 626 Normen mit Bedeutungssuche (6 Kerne, Median aus bis zu
vier Läufen, alte/neue Fragen): akku 114/135 → 74/77 ms, laptop 155/153 → 92/101 ms, pc 208/218 → 92/99 ms, pc unter
einer Quote von 4 Kernen 254/285 → 96/106 ms; Treffer in allen Läufen gleich. Die reine Wortsuche bleibt bei rund
20 ms.

**Index zusammenlegen.** Nach dem Neulesen vieler Dateien zählte tantivy die ersetzten Einträge bis zum Zusammenlegen
seiner Indexteile in der Wortstatistik mit; die Reihenfolge der Treffer wich dadurch leicht von einem frischen Aufbau
ab. `aufbauen` schreibt den Index jetzt neu, sobald mindestens 5 000 und mindestens 2 % der Einträge ersetzt sind:
aus den gespeicherten Abschnitten und den neu im Zustand abgelegten Feldern je Dokument, ohne die Dateien erneut zu
lesen, in einem Schritt (Suchen laufen währenddessen auf dem alten Stand weiter), mit gleichen Dokumentnummern
(Vektoren der Bedeutungssuche bleiben gültig). Danach entspricht der Index einem frischen Aufbau. Prüfbank (626 Normen): jede zweite Datei geändert und neu gelesen → 17 787 von 70 663 Einträgen ersetzt, Platz 1 bei
Kontrollfragen 42 statt 43, 41 von 247 Top-5-Listen anders als frisch aufgebaut; nach dem selbsttätigen Zusammenlegen
(64 s, 0,4 GB) alle Top-5-Listen gleich dem frischen Aufbau (einzige Abweichung: zwei Scans derselben Norm tauschen
Platz 8). Ein Nachführlauf ohne Änderung dauert wie mit 0.2.10 rund 0,25 s.
`aufbauen --zusammenlegen` erzwingt es auch unter der Schwelle.
Indizes aus älteren Versionen haben die Felder je Dokument noch nicht: einmal `aufbauen --neu`, bis dahin meldet der
Aufbau den Grund und lässt den Index unverändert.

**Vorgaben nach den Messungen** (README „Empfohlener Betrieb“): Wortsuche mit Normprofil ist der Hauptweg.
`[bausteine] bedeutung` und `fragenbruecke` sind in der Vorgabe aus, `nachsortierung` ist `aus` (bisher `allein`).
Wer sie nutzt, schaltet sie in der Konfiguration ausdrücklich ein; Index und Vektoren bleiben gültig.

Bibliotheken unverändert (seit 0.2.10 keine neuen Fassungen außer tokenizers 1.0.0, das bis zu einer stabilen 1.x auf
0.23.3 bleibt).

## 0.2.10 – 19.12.2026

**Normprofil je Sammlung.** Neue Schlüssel je `[[sammlung]]`: `profil = true|false`, `profil_gewicht` (Vorgabe 4,0,
0 bis 10) und `profil_begriffe` (JSONL, eine Zeile je Datei: `{"datei": "<relativer Pfad>", "begriffe": [...]}`).

- Die Suche fragt das Feld `profil` nur für Sammlungen ab, die es nutzen, jeweils mit deren Gewicht. Haben alle
  Sammlungen dasselbe Gewicht, bleibt die Abfrage wie bisher (gleiche Werte).
- Neue, geänderte, entfernte oder fehlende Begriffsdatei: der nächste Aufbau liest die Sammlung neu (wie bei der
  Fragenbrücke) und meldet, für wie viele Dateien Begriffe vorlagen und welche Einträge keine Datei fanden.
- Rückwärtsverträglich: Ohne die neuen Schlüssel gilt wie bisher `[allgemein] profil_gewicht` (Vorgabe 2,0) und
  `<Datenordner>/ki/begriffe.jsonl` mit `ki_begriffe`. Eine Sammlung mit eigenen Profil-Schlüsseln nimmt nur ihre
  eigene Datei; der Hinweis „neue KI-Begriffe“ erscheint nur noch, wenn eine Sammlung die alte Datei nutzt.
- Messung an 626 Normen (567 mit Begriffen, Stufe pc, ohne Cross-Encoder): Platz 1 bei 120 statt 115 von 131
  Fachfragen, 43 statt 41 von 50 Kontrollfragen, 13 statt 10 von 30 Alltagsfragen; auf 36 vorab festgelegten neuen
  Fragen 29 statt 23. Antwortzeit unverändert.

**Normnummer zuerst.** „DIN EN ISO 6946“ über alle Sammlungen setzte DIN EN ISO 13788 auf Platz 1. Ursache: Das Feld
`nummern` enthält jede im Text erwähnte Nummer; eine Norm, die oft auf die 6946 verweist, bekam denselben Nummernbonus
und mehr Textpunkte. Jetzt stehen Dokumente, deren eigene Nummer (Kennung, Titel oder Dateiname) genau der gesuchten
entspricht, vor Dokumenten, die sie nur erwähnen, auch zwischen eigenen Treffern und Treffern der Normensuche. Teil und
Blatt („DIN 4108-2“, „VDI 2035 Blatt 1“) und Zusatz („DIN 4108 Beiblatt 2“) werden unterschieden. Der Index bleibt
gleich; ohne Normnummer in der Frage ändert sich nichts.

## 0.2.9 – 19.12.2026

Neueste Bibliotheken. Suchergebnisse, Index und Konfiguration bleiben unverändert; ein Neuaufbau ist nicht nötig.

MCP-Server auf das MCP-SDK 2 (mcp 2.4.0, bisher 1.30.0):

- `FastMCP` heißt im SDK jetzt `MCPServer`; Adresse, Port und Host-Prüfung gehen nicht mehr an den Server, sondern an
  die HTTP-Anwendung (`mcp_server.http_app`). Weg, Token, Host- und Origin-Prüfung bleiben wie bisher
  (`http://127.0.0.1:8766/mcp`, 401 ohne Token, 421 bei fremdem Host).
- Bedient werden Clients mit dem bisherigen Handshake (`initialize`, etwa Claude Code und Codex) und mit dem
  Protokollstand 2026-07-28 (`server/discover`). Der Server meldet seine Version.
- Die Werkzeuge laufen im SDK 2 in einem Arbeitsfaden; mehrere Anfragen über HTTP blockieren sich nicht mehr
  gegenseitig. Werkzeuge, Parameter und Antworten sind unverändert.
- Neue Abhängigkeiten des SDK: `mcp-types`, `httpx2`, `httpcore2`, `truststore`, `opentelemetry-api` (nur die
  Schnittstelle, sendet nichts). Entfallen: `httpx`, `httpx-sse`, `httpcore`, `pydantic-settings`, `python-dotenv`,
  `certifi`.
- Tests: Client des SDK im Prozess, über stdio in beiden Handshakes und ein echter HTTP-Lauf (uvicorn) mit Token und
  Host-Prüfung.

Weitere Pakete: onnx 1.24.0, protobuf 7.37.1, huggingface_hub 2.8.0, filelock 4.7.0, PyYAML 6.0.5, tqdm 4.70.2,
starlette 1.11.2, sse-starlette 4.0.1, uvicorn 0.58.0, python-multipart 0.0.37. tantivy 0.27.0, pypdfium2 5.15.2,
onnxruntime 1.32.0 und numpy 2.5.5 waren schon aktuell.

tokenizers bleibt auf 0.23.3: Die Fassung 1.0.0 (15.12.2026) beschreibt sich selbst als „not for release yet“ und baut
die Schnittstelle um (`Tokenizer.encode`/`encode_batch` und `pre_tokenizers.Metaspace` entfallen). Die Zerlegung der
mitgemessenen Modelle (Granite, Cross-Encoder) war in einer Probe gleich; umgestellt wird mit einer stabilen 1.x.

Ersetzt den Dependabot-Vorschlag mcp 2.3.0 (#1).

MCP-Antworten zeigen kurze absolute Pfade ohne doppelten Schrägstrich (`dokumente/a.pdf` statt `//dokumente/a.pdf`).

Sonstiges: README (Einbindung in Claude Code und Codex, `--semantik` bei der Installation, toter Verweis),
Weboberfläche mit `color-scheme` und `theme-color` für hell und dunkel, DRITTLIZENZEN.md neu erzeugt, CodeQL-Aktion mit
genauer Versionsangabe (v4.39.7), Docker-Beispiel `dokumentensuche:0.2.9`.

## 0.2.8 – 19.12.2026

Das Projekt heißt jetzt flyingKI: <https://github.com/falcowitschel-byte/flyingKI> (die alten Adressen leiten weiter).
Paketname und Befehl bleiben `dokumentensuche`.

Python 3.14:

- Unterstützt werden Python 3.12 bis 3.14, empfohlen ist 3.14. Getestet werden 3.12 und 3.14; 3.13 ist erlaubt
  (dieselben Pakete), aber nicht eigens geprüft. `install.sh` und `install.ps1` nehmen die
  neueste passende Fassung (Vorgabe über `PYTHON`) und lehnen eine Wheelhouse-Datei für eine andere Fassung mit
  Hinweis ab.
- Die Sperrdateien enthalten die Prüfsummen für Python 3.12 bis 3.14 (gleiche Paketversionen). Die Wheelhouse-Dateien
  des Releases gibt es für 3.14 (`-cp314`) und 3.12 (`-cp312`); `werkzeuge/wheelhouse.py --python`.
- Docker-Beispiel auf `python:3.14-slim`.
- Tests laufen bei jedem Push unter Linux und Windows mit Python 3.12 und 3.14, dazu eine Probeinstallation mit
  `install.sh` bzw. `install.ps1`.

Windows:

- Die Prüfung, ob ein anderer Aufbau läuft, schickte unter Windows Strg+C an die eigene Prozessgruppe
  (`os.kill(pid, 0)`, Signal 0 ist dort `CTRL_C_EVENT`). Jetzt über `OpenProcess`/`GetExitCodeProcess`.
- Ein Windows-Pfad mit `\` in doppelten Anführungszeichen in der `dokumentensuche.toml` führt zu einer verständlichen
  Meldung (Pfad mit `/` oder in einfachen Anführungszeichen schreiben) statt „Invalid hex value“.
- Unterordner in `klassen` und `ausschluss_ordner` dürfen auch mit `\` geschrieben werden.
- Bedeutungsvektoren: Das Nachführen schlug unter Windows fehl, solange Suche oder Weboberfläche die Vektordateien
  geöffnet hatten (Dateien im Speicher abgebildet lassen sich dort nicht ersetzen). Jeder Stand schreibt jetzt neue
  Dateien (Generation in `info.json`), alte werden entfernt, sobald sie frei sind. Bestehende Ablagen bleiben lesbar.
- Bei einer Aktennummer war die Dateiliste der Akte unter Windows leer (Pfadvergleich nur mit `/`).
- Der MCP-Server über stdio hing unter Windows beim ersten Suchaufruf: numpy und onnxruntime wurden erst dann
  geladen, während der Lesefaden auf stdin wartete. Die Erweiterungsmodule werden jetzt vor dem Start geladen.
- Tests unter Windows: Pfade in Test-Konfigurationen mit `/`, Test-ZIPs im Speicher statt in offenen Temp-Dateien,
  Dateinamen über `Path(...).name`.

## 0.2.7 – 19.12.2026

Das Projekt heißt jetzt flyingAI (bisher flyingDIN). Paketname und Befehl bleiben `dokumentensuche`.

Fragen in Alltagssprache (README „Fragen in Alltagssprache“):

- Fragenbrücke: optionales eigenes Wortfeld je Abschnitt mit Begriffen und Beispielfragen, je Sammlung als JSONL
  (`fragenbruecke`, `fragenbruecke_gewicht` mit Vorgabe 0,5, `fragenbruecke_bedeutung`), abschaltbar mit
  `[bausteine] fragenbruecke`. Fehlende Einträge bleiben leer, veraltete (Prüfwert) werden gemeldet und nicht
  verwendet. Der Text wird nie angezeigt. Neuer Befehl `dokumentensuche abschnitte` gibt die Abschnitte einer
  Sammlung als Vorlage aus. Die Texte selbst erzeugt das Paket nicht.
- Fragewörter und Du-Form („warum“, „bevor“, „dass“, „du“ …) zählen nicht als Suchbegriffe; abschaltbar mit
  `[bausteine] fragewoerter`.
- Gelockerte Abfrage als Schalter (`locker_unter`, Vorgabe 0 = aus): Findet die strenge Abfrage (60-%-Regel) weniger
  Abschnitte, hängt eine gelockerte Abfrage ihre Treffer hinten an. Am BMF-Prüfsatz kostete sie Treffer, daher aus.
- Cross-Encoder je Sammlung wählbar: `nachsortierung = "allein"` (Vorgabe, wie bisher), `"gemischt"` oder `"aus"`,
  dazu die Vorgabe unter `[allgemein]`. Gemessen: bei Sachfragen deutlich besser, bei „Welche Norm regelt …“
  schlechter; für Normsammlungen daher `aus` empfohlen. Die Stufen akku, laptop, pc und max bleiben.

Index: Neue Indizes haben das Feld `fragenbruecke`. Ältere Indizes bleiben lesbar und werden weiter nachgeführt; erst
die erste Fragenbrücke baut sie einmal neu.

Sicherheit: Office-XML (DOCX, XLSX, PPTX) mit DTD (`<!DOCTYPE`, `<!ENTITY`) wird nicht mehr gelesen, die Datei
bleibt über den Namen findbar. Office-Dateien enthalten nie eine DTD; so kann auch eine fremde Datei keine Entitäten
definieren.

Korrigiert:

- Die Tests liefen ohne den Baustein MCP nicht durch (`test_stufen_lesen`).
- Die Befehlszeile schließt die Datenbank des Stands nach jedem Befehl (Warnung unter Python 3.14).

Die Fassungen 0.1.1 aus drei Prüfrunden mit Eric (Messungen, Korrekturen, Leistungsstufen, KI-Nachsortierung) wurden
nicht einzeln veröffentlicht. Sie sind hier enthalten:

### Aus den Prüfrunden 1–3 (0.1.1, 14.–16.12.2026)

Neu:

- KI-Nachsortierung (Vorgabe aus, `reranker_ki_stufen`): ein Sprachmodell über `ki_url` benotet die besten
  20 Abschnitte (0–3); bei gleicher Note bleibt die Reihenfolge des Cross-Encoders. Kaputte Antwort oder KI nicht
  erreichbar: Reihenfolge ohne KI mit Hinweis, 60 s Pause. Note 0 bei allen Abschnitten: „Keine sichere
  Fundstelle“. Sammlungen mit `ki = "aus"`/`"lokal"` bleiben geschützt (ihre Abschnitte gehen nicht hinaus).
- Bedeutungsdienst (`bedeutung_url`) und lokales Modell zusammen: Dienst in den Stufen aus `bedeutung_url_stufen`,
  sonst und bei Ausfall lokal (Hinweis „nicht erreichbar: lokale Bedeutungssuche“); `bedeutung_url_beide`,
  `bedeutung_url_schwach_unter`, `bedeutung_url_zeitlimit`. Vektoren des Dienstes liegen jetzt in
  `bedeutung-netz/` (alte werden einmal umgezogen). Große Vektoren (z. B. 4096) werden in kleineren Blöcken
  verglichen.
- `ki_parameter`: Beispiel auf `reasoning_effort = "none"` geändert; `think = false` wirkt bei Ollama über `/v1` nicht.

- Vier Leistungsstufen statt zwei Modi: akku (= sparsam), laptop, pc (= stark) und max. Automatisch nach Netz/Akku,
  Speicher und Kernen; fest mit `DOKUMENTENSUCHE_MODUS` oder `[allgemein] stufe`. Antworten tragen zusätzlich
  `stufe`. Die alten Namen gelten weiter.
- `zusatz reranker` legt neben dem int8-Modell das gekürzte Modell ohne int8 ab (`model_genau.onnx`, rund 125 MB).
  Die Stufen pc und max nutzen es: kein Quantisierungsrauschen, am Prüfsatz eine Testfrage mehr in den Top-3.
- Stufe max: zweiter Durchgang (beste reine Wort- und Bedeutungstreffer zusätzlich in die Nachsortierung) und
  mindestens 10 Treffer.
- `lesen` nimmt auch Dateinamen (mit oder ohne Endung); ohne Seite liefert es bei langen Dokumenten nur den Anfang,
  eine Inhaltsübersicht mit Seitenzahlen und einen Hinweis (CLI `--ganz` bzw. Web wie bisher alles).
- `suchen` meldet unbekannte `dokumentart`/`sammlung` mit den vorhandenen Werten und sucht ohne sie (vorher
  stillschweigend 0 Treffer); Groß-/Kleinschreibung egal.
- Bedeutungssuche (abschaltbar, `[bausteine] bedeutung`): findet auch Stellen, die dasselbe mit anderen Worten
  sagen. Kleines mehrsprachiges Modell (multilingual-e5-small, MIT), lokal, nach Rückfrage geladen
  (`install.sh --semantik`, `dokumentensuche zusatz bedeutung`); alternativ ein eigener Dienst mit
  `/embeddings`-Schnittstelle (z. B. Ollama). Wird nur für neue und geänderte Abschnitte gerechnet.
- Zu jedem Treffer steht, wie er gefunden wurde (Wort, Stammform, Teilwort, Synonym, Titel, Dateiname, über
  Bedeutung); der Auszug richtet sich nach diesen Begriffen.
- „Keine passende Stelle gefunden“, wenn nichts passt; mit Reranker auch „Keine sichere Fundstelle“ bei schwachen
  Treffern.
- MCP: `suchen` antwortet knapp, mit `ausfuehrlich=true` vollständig; Aktennummern zuerst als Akte mit Ordner und
  Dateien; optional bis zu vier `umformulierungen`.
- `max_zeichen_tabelle` und `ausschluss_muster` für große Tabellen und Messdaten.
- Reranker kleiner und schneller: nach dem Kürzen auf int8 umgerechnet (`zusatz reranker` erneut aufrufen); im
  starken Modus bis zu 8 Fäden bei der Suche; Abschnitte gleicher Länge werden zusammen bewertet (rund halbe
  Rechenzeit).
- Mit Bedeutungssuche und Reranker ordnet der Reranker die besten 20 Abschnitte beider Wege allein; eingefügte
  Absätze mischt er mit der bisherigen Reihenfolge.
- „Keine sichere Fundstelle“ auch über die Ähnlichkeit der Bedeutungssuche (`schwach_unter` in `bedeutung.json`),
  also auch im sparsamen Modus.
- Der Aufbau erkennt gegliederte Überschriften („4.14.1. …“) je Abschnitt; mit `bedeutung_kapitel = true` gehen sie
  in die Vektoren ein (Vorgabe aus).

Korrigiert (Prüfrunden):

- Große Dateien wurden nach 400 000 Zeichen still abgeschnitten. Die Grenze liegt jetzt bei 10 Mio. Zeichen (je
  Tabelle 1 Mio.); jede Kürzung wird mit Datei und Seite gemeldet, in `status` gezählt und am Treffer vermerkt.
  Nach dem Anheben der Grenze liest der Aufbau gekürzte Dateien neu.
- Unbekannte oder falsch eingeordnete Einstellungen führen zu einem Hinweis mit Vorschlag statt zum Abbruch.
- Verwaltungsvorschriften, Gesetze und Förderrichtlinien: als Ausgabe gilt „Stand“ bzw. „zuletzt geändert“.
- Zusammengesetzte Suchwörter werden nur an sinnvollen Fugen zerlegt („Wärmebrücke“ findet nicht mehr Stellen
  mit „Rück…“).
- Lange Fragen und eingefügte Absätze werden auf die aussagekräftigsten Begriffe verdichtet.
- Bei vielen Treffern im selben Dokument erscheinen trotzdem genug verschiedene Dokumente; die neuere Ausgabe
  einer Förderrichtlinie steht vor der älteren.
- E-Mails: Titel ist der Betreff, dazu Absender und Datum.
- Tabellen werden mit wenig Speicher gelesen; sehr große Tabellenblätter werden bis zur Zeichengrenze gelesen statt
  übersprungen.

## 0.1.0 – 14.12.2026

Erste veröffentlichte Fassung.

- Sammlungen: Ordner, Paperless-ngx-Archiv oder eine vorhandene Normensuche; Etikett `privat`/`oeffentlich` je
  Sammlung und Unterordner; ausgeschlossene Ordner; Aktenverzeichnis als CSV.
- Lesen von PDF (in Stapeln von 16 Seiten), DOCX, XLSX, PPTX, EML, Text- und Untertiteldateien; Texterkennung
  optional mit Tesseract.
- Index mit Tantivy und deutscher Zerlegung (Umlaute, Stammformen, Teilwörter). Die mitgelieferte Teilwortliste
  stammt aus frei zugänglichen amtlichen Texten; eine eigene Liste erzeugt `werkzeuge/teilwoerter.py`.
- Erkennung von Normen und Regelwerken (Nummer, Teil, Ausgabe, Beiblatt, Entwurf), Verknüpfungen und
  Vorausschau; Vervollständigung von Nummern beim Tippen.
- Nur geänderte Dateien werden neu gelesen; ein Neuaufbau schaltet erst am Ende um.
- Leistungsmodus `stark`/`sparsam` nach Netzteil, Speicher und Kernen.
- Baukasten: Kern nur mit tantivy und pypdfium2; MCP-Server, Reranker, Texterkennung und eigene KI als
  einzeln schaltbare Bausteine unter `[bausteine]`.
- Kommandozeile, Weboberfläche und MCP-Server (stdio oder HTTP). Adresse, erlaubte Hosts und Zugriffstoken
  einstellbar; Hinweise statt Sperren.
- Eigene KI über eine OpenAI-kompatible Schnittstelle oder die Anthropic-Messages-API, je Sammlung `aus`,
  `lokal` oder `online` (online nach einmaliger Bestätigung).
- Hinweis mit Bestätigung, wenn Datenordner oder Schlüsseldateien in einem synchronisierten Ordner liegen
  (`DOKUMENTENSUCHE_GESPERRT` oder `synchronisierte_ordner`).
- Installation mit Prüfsummen, auch ohne Internet (Wheelhouse je Plattform für Kern, MCP und Reranker).
- Beispiel für Docker (`beispiele/server/`): ohne Root-Rechte, Basis-Image über Digest, Dateisystem nur lesend,
  Speichergrenze, Ports nur an 127.0.0.1.
