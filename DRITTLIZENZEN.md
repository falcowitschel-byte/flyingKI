<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<!-- SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH -->
# Drittlizenzen

Dokumentensuche selbst steht unter der GNU Affero General Public License 3.0 oder später (`LICENSE`).
Das Repository enthält keinen fremden Code. Fremde Pakete kommen bei der Installation hinzu (aus PyPI oder aus der
Wheelhouse des Releases); jede Wheel bringt ihre eigenen Lizenztexte mit (`*.dist-info/licenses`).

Stand: 19.12.2026, erzeugt mit `werkzeuge/drittlizenzen.py` aus den Metadaten einer Installation mit allen
Bausteinen (`requirements.lock`, `requirements-mcp.lock`, `requirements-reranker.lock`, `requirements-semantik.lock`;
Linux, Python 3.14; unter Python 3.12 dieselben Pakete und Versionen). Unter
Windows kommen `pywin32` (PSF-2.0, MCP) und `colorama` (BSD-3-Clause, Reranker/Bedeutung) hinzu.

Welche Pakete zu welchem Baustein gehören:

| Baustein | Sperrdatei | Pakete |
|---|---|---|
| Kern | `requirements.lock` | tantivy, pypdfium2 |
| MCP-Server | `requirements-mcp.lock` | mcp 2 und seine Abhängigkeiten (anyio, httpx2, pydantic, starlette, uvicorn …) |
| Reranker | `requirements-reranker.lock` | onnxruntime, tokenizers, numpy, onnx und ihre Abhängigkeiten |
| Bedeutungssuche | `requirements-semantik.lock` | dieselben Pakete wie der Reranker |

## Pakete

| Paket | Version | Lizenz (Metadaten) |
|---|---|---|
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| cffi | 2.1.1 | MIT-0 |
| click | 8.5.1 | BSD-3-Clause |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| filelock | 4.7.0 | MIT |
| flatbuffers | 26.12.11 | Apache 2.0 |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.8.2 | Apache-2.0 |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httpx2 | 2.18.1 | BSD-3-Clause |
| huggingface_hub | 2.8.0 | Apache Software License |
| idna | 3.22 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| mcp | 2.4.0 | MIT License |
| mcp-types | 2.4.0 | MIT License |
| ml_dtypes | 0.7.0 | Apache-2.0 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnx | 1.24.0 | Apache-2.0 |
| onnxruntime | 1.32.0 | MIT License |
| opentelemetry-api | 1.46.2 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| protobuf | 7.37.1 | BSD-3-Clause |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| PyJWT | 2.15.1 | MIT |
| pypdfium2 | 5.15.2 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-multipart | 0.0.37 | Apache-2.0 |
| PyYAML | 6.0.5 | MIT License |
| referencing | 0.37.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| sse-starlette | 4.0.1 | BSD-3-Clause |
| starlette | 1.11.2 | BSD-3-Clause |
| tantivy | 0.27.0 | MIT |
| tokenizers | 0.23.3 | Apache Software License |
| tqdm | 4.70.2 | MPL-2.0 AND MIT |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.58.0 | BSD-3-Clause |

## Gebündelte Bibliotheken in Wheels

| Paket | enthält | Lizenzen |
|---|---|---|
| pypdfium2 | PDFium (Google) mit FreeType, HarfBuzz, ICU, Little CMS, libjpeg-turbo, OpenJPEG, libpng, libtiff, zlib, Abseil u. a. | PDFium BSD-3-Clause; FreeType FTL (oder GPL-2.0), HarfBuzz MIT, ICU Unicode-3.0, lcms MIT, libjpeg-turbo IJG/BSD-3-Clause/Zlib, OpenJPEG BSD-2-Clause, libpng/zlib eigene freie Lizenzen, Abseil Apache-2.0 (Texte in `pypdfium2-*.dist-info/licenses`) |
| numpy | OpenBLAS, libgfortran/libquadmath (Linux) | OpenBLAS BSD-3-Clause; GCC-Laufzeit GPL-3.0 mit GCC Runtime Library Exception |
| onnxruntime | ONNX Runtime mit Abhängigkeiten | MIT, Drittanteile in `ThirdPartyNotices.txt` des Pakets |
| tokenizers, hf-xet | Rust-Bibliotheken | Apache-2.0 / MIT |

## Modelle (optional, nur nach Zustimmung heruntergeladen)

| Modell | Lizenz | Hinweis |
|---|---|---|
| intfloat/multilingual-e5-small (ONNX, Revision 614241f6) für die Bedeutungssuche | MIT laut Modellkarte und Lizenzdatei | Wird nach Zustimmung geladen, gegen feste Prüfsummen geprüft und auf dem eigenen Rechner auf 8 Bit verkleinert (onnxruntime). Zum Feintuning gehörte laut Modellkarte auch MS MARCO (Hinweis beim Reranker gilt sinngemäß). Nicht Teil des Pakets; die Suche ist ohne Bedeutungssuche vollständig. |
| cross-encoder/mmarco-mMiniLMv2-L12-H384-v1 (ONNX, Revision 1427fd65) | Apache-2.0 laut Modellkarte | Trainiert auf mMARCO (maschinelle Übersetzung von MS MARCO). Für MS MARCO gelten Nutzungsbedingungen von Microsoft, die eine nicht kommerzielle Forschungsnutzung vorsehen. Ob sie auf das trainierte Modell durchgreifen, ist rechtlich nicht geklärt. Deshalb ist der Reranker optional, wird nicht mitgeliefert und erst nach ausdrücklicher Zustimmung geladen. Die Suche ist ohne ihn vollständig. |

## Nicht mitgeliefert, nur angebunden

| Baustein | Lizenz | Art der Verbindung |
|---|---|---|
| Tesseract OCR | Apache-2.0 | eigener Prozess, vom Nutzer installiert |
| pdftotext (Poppler) | GPL-2.0-or-later / GPL-3.0 | eigener Prozess, vom Nutzer installiert |
| Paperless-ngx | GPL-3.0 | eigener Dienst, Zugriff über seine HTTP-API |
| Ollama, llama.cpp | MIT | eigener Dienst, OpenAI-kompatible HTTP-API (auch `/embeddings` für die Bedeutungssuche); Modelle mit eigenen Lizenzen |

## Eigene Daten und Verfahren

| Datei | Herkunft |
|---|---|
| `dokumentensuche/daten/teilwoerter.txt` | 4 529 Einzelwörter, erzeugt mit `werkzeuge/teilwoerter.py` aus 26 frei zugänglichen amtlichen Texten und Vordrucken (GEG, EnEV, Wärmeschutzverordnungen, BEG-Förderrichtlinien und Merkblätter, Antragsformulare; amtliche Werke nach § 5 UrhG bzw. frei veröffentlichte Vordrucke). Keine Normen, keine fremde Wortliste. Nur Wörter, die in mindestens drei dieser Dokumente stehen. |
| `dokumentensuche/daten/synonyme.txt` | eigene Synonymgruppen der Energiefabrik Dresden GmbH |
| `dokumentensuche/zerlegung.py` | eigene Umsetzung der Verfahren GermanNormalizationFilter und GermanLightStemmer (Apache Lucene, Verfahren nach J. Savoy); kein übernommener Code |

## Verträglichkeit mit der AGPL-3.0

| Lizenz | verträglich | Begründung |
|---|---|---|
| MIT, MIT-0, 0BSD, BSD-2-Clause, BSD-3-Clause, ISC, Zlib, CC0-1.0, Unicode-3.0 | ja | freizügig, nur Hinweis- und Lizenztextpflicht |
| Apache-2.0 | ja | mit GPLv3/AGPLv3 verträglich (nicht mit GPLv2) |
| MPL-2.0 (tqdm) | ja | Abschnitt 3.3 erlaubt die Verbindung mit (A)GPL; keine Kennzeichnung „Incompatible With Secondary Licenses“ |
| PSF-2.0 (typing_extensions, pywin32) | ja | von der FSF als GPL-verträglich eingestuft |
| FreeType FTL (in pypdfium2) | ja | mit GPLv3 verträglich; zusätzlich alternativ GPL-2.0 |
| GPL-3.0 mit GCC Runtime Library Exception (numpy-Wheels) | ja | Ausnahme erlaubt die Weitergabe mit beliebig lizenzierten Programmen |
| Apache-2.0- und MIT-Modelle mit MS-MARCO-Trainingsdaten | offen | siehe Abschnitt Modelle; nicht Teil des Pakets |

Nicht verträgliche Lizenzen wurden nicht gefunden. Zu prüfen bei jeder Versionsänderung: `werkzeuge/drittlizenzen.py`
neu laufen lassen und die Tabelle vergleichen.
