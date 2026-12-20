# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Optionale Bausteine. Die Suche läuft ohne jeden von ihnen vollständig.

Heruntergeladen wird nur der Reranker, und nur nach ausdrücklicher Zustimmung („ja“ oder --ja), nachdem die
Lizenzangaben gezeigt wurden. Tesseract, Paperless-ngx und ein Sprachmodell installiert der Nutzer selbst;
hier stehen Lizenz, Zweck und die passende Einstellung.
"""
import hashlib
import importlib.util
import json
import logging
import re
import shutil
import sys
import urllib.request
from pathlib import Path

from . import leistung

REPO = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
REVISION = "1427fd652930e4ba29e8149678df786c240d8825"  # fest, damit die Prüfsummen passen
QUELLE = "https://huggingface.co"
MODELL, TOKENIZER = "model.onnx", "tokenizer.json"
MODELL_GENAU = "model_genau.onnx"  # gekürzter Reranker ohne int8 (Stufen pc und max)
TEIL = ".teil"  # Endung halb geschriebener Dateien
DATEIEN = {  # Ziel: (Pfad im Modell-Repo, sha256, Bytes)
    MODELL: ("onnx/model.onnx", "3e9a03ed1e966f7c5288dd4230e3d6a9bf5e3a170a06f1f4241c5bca12c6487c", 470883696),
    TOKENIZER: (TOKENIZER,
                       "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",  # gitleaks:allow
                       17082660),  # öffentliche Prüfsumme, kein Schlüssel
}
# Bedeutungssuche: multilingual-e5-small (MIT), ONNX aus dem Modell-Repo, beim Einrichten nach int8 umgerechnet
BEDEUTUNG_REPO = "intfloat/multilingual-e5-small"
BEDEUTUNG_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
BEDEUTUNG_DATEIEN = {
    MODELL: ("onnx/model.onnx", "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665", 470268510),
    TOKENIZER: ("onnx/tokenizer.json",
                "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",  # gitleaks:allow
                17082730),  # öffentliche Prüfsumme, kein Schlüssel
}
# schwach_unter: Ähnlichkeit des besten Abschnitts, unter der die Suche „Keine sichere Fundstelle“ meldet (an den
# Fangfragen des Entwicklungsteils im BMF-Prüfsatz festgelegt, 0.1.1)
BEDEUTUNG_EINSTELLUNG = {"name": "multilingual-e5-small-latein-int8", "pooling": "mean", "laenge": 256,
                         "frage_praefix": "query: ", "text_praefix": "passage: ", "schwach_unter": 0.842}
# Wortbausteine aus lateinischen Buchstaben, Ziffern, Satz- und Währungszeichen; Einzelzeichen bleiben alle.
# Für Deutsch und Englisch gleiche Zerlegung, Speicher etwa halbiert.
LATEIN = re.compile(r"^[\u2581\u0020-\u024F\u2010-\u20AC]+$")
TEXTE_MAX = 300000  # Abschnitte aus dem eigenen Index, deren Wortbausteine nach dem Kürzen erhalten bleiben
BLOCK = 2**20

BAUSTEINE = {
    "reranker": {
        "name": "Reranker mmarco-mMiniLMv2-L12-H384-v1 (Cross-Encoder, ONNX, CPU)",
        "lizenz": "Apache-2.0 (Modellkarte). Trainiert auf mMARCO, einer Übersetzung von MS MARCO; für MS MARCO "
                  "gelten eigene Nutzungsbedingungen (Forschung, nicht kommerziell). Ob diese auf das Modell "
                  "durchgreifen, ist nicht geklärt: vor gewerblicher Nutzung selbst prüfen.",
        "zweck": "Ordnet im starken Modus die besten Treffer nach Bedeutung nach (rund 1 s je Frage).",
        "groesse": "470 MB Download; nach Kürzung auf die Wortbausteine Ihrer Dokumente und Umrechnung auf int8 "
                   "meist 30–60 MB.",
        "quelle": f"{QUELLE}/{REPO} (Revision {REVISION[:12]})",
    },
    "bedeutung": {
        "name": "Bedeutungssuche multilingual-e5-small (Einbettungsmodell, ONNX, CPU)",
        "lizenz": "MIT (Modellkarte intfloat/multilingual-e5-small)",
        "zweck": "Findet Stellen auch bei anderer Wortwahl. Beim Aufbau bekommt jeder Abschnitt einen Vektor, bei "
                 "der Suche wird nur die Frage eingebettet. Danach `dokumentensuche aufbauen` (rechnet nur die "
                 "Vektoren nach).",
        "groesse": "470 MB Download, nach Kürzung auf lateinische Schrift und Umrechnung auf int8 rund 66 MB; "
                   "Vektoren rund 0,4 KB je Abschnitt.",
        "quelle": f"{QUELLE}/{BEDEUTUNG_REPO} (Revision {BEDEUTUNG_REVISION[:12]})",
    },
    "tesseract": {
        "name": "Tesseract OCR (Texterkennung für Scans)",
        "lizenz": "Apache-2.0; Sprachdaten deu/eng ebenfalls Apache-2.0",
        "zweck": "Text aus gescannten PDF und Bildern. Ohne Tesseract bleiben Scans über Namen und Ordner findbar.",
        "einrichten": "Linux: Paket tesseract-ocr und tesseract-ocr-deu; Windows: Installer von UB Mannheim; "
                      "macOS: brew install tesseract tesseract-lang. Dann in der Konfiguration `ocr = true` "
                      "und `dokumentensuche aufbauen --neu`. pdftotext (Poppler, GPL) liest zusätzlich "
                      "beschädigte PDF, falls installiert.",
    },
    "paperless": {
        "name": "Paperless-ngx (Dokumentenarchiv mit eigener OCR)",
        "lizenz": "GPL-3.0; läuft als eigener Dienst (z. B. Docker), wird nicht mitgeliefert",
        "zweck": "Sammlung mit art = \"paperless\": Text und Titel kommen aus der Paperless-API.",
        "einrichten": "In Paperless einen Lese-Token anlegen, in eine Datei außerhalb des Programmordners "
                      "schreiben (nur für Sie lesbar) und in der Sammlung url und token_datei eintragen.",
    },
    "sprachmodell": {
        "name": "Kleines Sprachmodell (Ollama oder llama.cpp, OpenAI-kompatibel)",
        "lizenz": "Ollama und llama.cpp: MIT. Jedes Modell hat eine eigene Lizenz (Modellkarte lesen).",
        "zweck": "Eigene KI: Suchbegriffe je Dokument, Synonymvorschläge, Suchvorschläge (siehe README).",
        "einrichten": "Ollama installieren, z. B. `ollama pull qwen3:4b`, dann ki_url = "
                      "\"http://127.0.0.1:11434/v1\" und ki_modell = \"qwen3:4b\" eintragen. Lokale Adressen "
                      "brauchen keine weitere Zustimmung; jede andere Adresse nur je Sammlung mit Zustimmung.",
    },
}


class ZusatzFehler(Exception):
    """Download oder Kürzung gescheitert."""


def modellordner(konfig):
    return Path(konfig.datenordner) / "modelle" / "reranker"


def bedeutungsordner(konfig):
    return Path(konfig.datenordner) / "modelle" / "bedeutung"


def zustand(konfig):
    ordner = modellordner(konfig)
    return {
        "reranker": (ordner / MODELL).exists() and (ordner / TOKENIZER).exists(),
        "bedeutung": (bedeutungsordner(konfig) / MODELL).exists() or bool(konfig.bedeutung_url),
        "tesseract": bool(shutil.which("tesseract")),
        "paperless": any(s.art == "paperless" for s in konfig.sammlungen),
        "sprachmodell": bool(konfig.ki_url),
    }


def beschreibung(name):
    b = BAUSTEINE[name]
    return [b["name"], f"  Lizenz: {b['lizenz']}", f"  Zweck: {b['zweck']}"] + \
        [f"  {k.capitalize()}: {b[k]}" for k in ("groesse", "quelle", "einrichten") if k in b]


def pruefsumme(pfad):
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        for block in iter(lambda: f.read(BLOCK), b""):
            h.update(block)
    return h.hexdigest()


def herunterladen(url, ziel, sha256, oeffnen=urllib.request.urlopen, melden=print):
    """Datei laden und nur bei passender Prüfsumme behalten."""
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise ZusatzFehler("nur https")
    teil = ziel.with_name(ziel.name + TEIL)
    h, zahl = hashlib.sha256(), 0
    with oeffnen(url, timeout=60) as antwort, open(teil, "wb") as f:  # nosec B310 # Schema oben geprüft
        for block in iter(lambda: antwort.read(BLOCK), b""):
            f.write(block)
            h.update(block)
            zahl += len(block)
            if zahl % (64 * BLOCK) < BLOCK:
                melden(f"  {ziel.name}: {zahl // 2**20} MB")
    if h.hexdigest() != sha256:
        teil.unlink()
        raise ZusatzFehler(f"{ziel.name}: Prüfsumme passt nicht, Datei verworfen")
    teil.replace(ziel)


def _texte(konfig, grenze=TEXTE_MAX):
    """Abschnittstexte aus dem eigenen Index (bleiben auf dem Rechner)."""
    import tantivy

    from . import index as idx
    from .aufbau import aktueller_stand
    stand = aktueller_stand(Path(konfig.datenordner))
    if stand is None or not (stand / "index" / "meta.json").exists():
        return []
    suche = tantivy.Index(idx.schema(), path=str(stand / "index"), reuse=True).searcher()
    treffer = suche.search(tantivy.Query.all_query(), limit=grenze).hits
    return [json.loads(suche.doc(adr)["daten"][0])["text"] for _, adr in treffer]


def wortschatz(tok_json, texte, kodieren):
    """IDs der Wortbausteine, die in den Texten vorkommen, plus Sonderzeichen und alle Einzelzeichen."""
    ids = set(range(4))
    for i in range(0, len(texte), 4000):
        for e in kodieren(texte[i:i + 4000]):
            ids.update(e.ids)
    vocab = tok_json["model"]["vocab"]
    ids.update(i for i, (stueck, _) in enumerate(vocab) if len(stueck.replace("▁", "")) <= 1)
    ids.update(t["id"] for t in tok_json["added_tokens"])
    return sorted(ids)


def tokenizer_kuerzen(tok_json, behalten):
    neu = {alt: n for n, alt in enumerate(behalten)}
    j = json.loads(json.dumps(tok_json))
    j["model"]["vocab"] = [tok_json["model"]["vocab"][i] for i in behalten]
    j["model"]["unk_id"] = neu[j["model"]["unk_id"]]
    for t in j["added_tokens"]:
        t["id"] = neu[t["id"]]
    for sp in (j.get("post_processor") or {}).get("special_tokens", {}).values():
        sp["ids"] = [neu[i] for i in sp["ids"]]
    return j, neu


def modell_kuerzen(quelle, ziel, behalten, wortzahl):
    """Einbettungstabelle (wortzahl × Breite) auf die behaltenen Zeilen kürzen. Braucht das Paket onnx."""
    leistung.bibliotheken_vorbereiten()
    import onnx
    from onnx import numpy_helper
    modell = onnx.load(str(quelle))
    eingang = {n.input[0] for n in modell.graph.node if n.op_type == "Gather" and n.input[1:] == ["input_ids"]}
    tabellen = [t for t in modell.graph.initializer if len(t.dims) == 2 and t.dims[0] >= wortzahl
                and (t.name in eingang or (not eingang and t.dims[0] == wortzahl))]
    if len(tabellen) != 1:
        raise ZusatzFehler("Einbettungstabelle im Modell nicht eindeutig gefunden")
    tabelle = tabellen[0]
    gekuerzt = numpy_helper.to_array(tabelle)[behalten]
    tabelle.CopyFrom(numpy_helper.from_array(gekuerzt, tabelle.name))
    onnx.save(modell, str(ziel))


def _int8(quelle, ziel):
    """Gewichte nach int8 (dynamische Quantisierung von onnxruntime): kleiner und schneller."""
    leistung.bibliotheken_vorbereiten()
    from onnxruntime.quantization import QuantType, quantize_dynamic
    protokoll = logging.getLogger()
    stufe = protokoll.level
    protokoll.setLevel(logging.ERROR)  # Hinweis „pre-processing“ der Bibliothek betrifft uns nicht
    try:
        quantize_dynamic(str(quelle), str(ziel), weight_type=QuantType.QUInt8)
    except Exception as fehler:  # onnx meldet je nach Fehler eigene Ausnahmen
        ziel.unlink(missing_ok=True)
        raise ZusatzFehler(f"Umrechnung auf int8 gescheitert: {fehler}") from fehler
    finally:
        protokoll.setLevel(stufe)


def kuerzen(voll, ziel, texte, melden=print):
    """Reranker auf die Wortbausteine der eigenen Dokumente kürzen; gleiche Zerlegung wird gegengeprüft."""
    leistung.bibliotheken_vorbereiten()
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(voll / TOKENIZER))
    tok_json = json.loads((voll / TOKENIZER).read_text(encoding="utf-8"))
    behalten = wortschatz(tok_json, texte, lambda t: tok.encode_batch(t, add_special_tokens=False))
    klein_json, neu = tokenizer_kuerzen(tok_json, behalten)
    klein = Tokenizer.from_str(json.dumps(klein_json, ensure_ascii=False))
    probe = texte[::max(1, len(texte) // 2000)][:2000]
    paare = [("Frage", p) for p in probe]
    abweichend = sum(1 for a, b in zip(tok.encode_batch(paare), klein.encode_batch(paare))
                     if [neu.get(i, -1) for i in a.ids] != b.ids)
    if abweichend:
        raise ZusatzFehler(f"Zerlegung weicht in {abweichend} Proben ab, Kürzung verworfen")
    ziel.mkdir(parents=True, exist_ok=True)
    teil, gekuerzt = ziel / (MODELL + TEIL), ziel / "gekuerzt.onnx"
    try:
        modell_kuerzen(voll / MODELL, gekuerzt, behalten, len(tok_json["model"]["vocab"]))
        _int8(gekuerzt, teil)
    except BaseException:
        gekuerzt.unlink(missing_ok=True)
        raise
    (ziel / TOKENIZER).write_text(json.dumps(klein_json, ensure_ascii=False), encoding="utf-8")
    teil.replace(ziel / MODELL)
    # gekürzt, aber ohne int8: genauer (kein Quantisierungsrauschen), größer; nutzen die Stufen pc und max
    gekuerzt.replace(ziel / MODELL_GENAU)
    melden(f"Wortbausteine {len(tok_json['model']['vocab'])} -> {len(behalten)}, Gegenprobe {len(paare)} gleich, "
           f"auf int8 umgerechnet ({MODELL}); ungerundet daneben ({MODELL_GENAU}, für die Stufen pc und max)")
    return len(behalten)


def reranker(konfig, melden=print, laden=herunterladen, texte=None):
    """Modell laden (Prüfsumme), auf den eigenen Wortschatz kürzen; -> Zahl der Wortbausteine (0 = ungekürzt)."""
    voll = Path(konfig.datenordner) / "modelle" / "reranker-voll"
    voll.mkdir(parents=True, exist_ok=True)
    for name, (pfad, sha, _) in DATEIEN.items():
        ziel = voll / name
        if ziel.exists() and pruefsumme(ziel) == sha:
            continue
        melden(f"Lade {name} …")
        laden(f"{QUELLE}/{REPO}/resolve/{REVISION}/{pfad}", ziel, sha)
    ziel = modellordner(konfig)
    texte = _texte(konfig) if texte is None else texte
    try:
        import onnx  # noqa: F401  # nur zum Kürzen nötig
    except ImportError:
        onnx = None
    if onnx is None or not texte:
        grund = "Paket onnx fehlt" if onnx is None else "noch kein Index (erst aufbauen)"
        melden(f"Ohne Kürzung ({grund}): volles Modell, im Betrieb rund 1,2 GB Arbeitsspeicher. Kürzen später mit "
               "erneutem Aufruf, nachdem onnx installiert bzw. der Index gebaut ist.")
        ziel.mkdir(parents=True, exist_ok=True)
        for name in DATEIEN:
            shutil.copyfile(voll / name, ziel / name)
        return 0
    return kuerzen(voll, ziel, texte, melden)


def lateinisch(tok_json):
    """IDs der Wortbausteine in lateinischer Schrift, dazu Sonderzeichen und alle Einzelzeichen."""
    ids = set(range(4)) | {t["id"] for t in tok_json["added_tokens"]}
    ids.update(i for i, (stueck, _) in enumerate(tok_json["model"]["vocab"])
               if len(stueck.replace("\u2581", "")) <= 1 or LATEIN.match(stueck))
    return sorted(ids)


def _bedeutung_umrechnen(voll, ziel, melden):
    """Wortschatz auf lateinische Schrift kürzen und nach int8 umrechnen; -> False ohne Paket onnx."""
    if importlib.util.find_spec("onnx") is None:
        return False
    tok_json = json.loads((voll / TOKENIZER).read_text(encoding="utf-8"))
    behalten = lateinisch(tok_json)
    klein_json, _ = tokenizer_kuerzen(tok_json, behalten)
    gekuerzt, teil = ziel / "gekuerzt.onnx", ziel / (MODELL + TEIL)
    melden(f"Kürze den Wortschatz ({len(tok_json['model']['vocab'])} -> {len(behalten)}) und rechne auf int8 um …")
    try:
        modell_kuerzen(voll / MODELL, gekuerzt, behalten, len(tok_json["model"]["vocab"]))
        _int8(gekuerzt, teil)
    finally:
        gekuerzt.unlink(missing_ok=True)
    teil.replace(ziel / MODELL)
    (ziel / TOKENIZER).write_text(json.dumps(klein_json, ensure_ascii=False), encoding="utf-8")
    return True


def bedeutung(konfig, melden=print, laden=herunterladen):
    """Einbettungsmodell laden (Prüfsumme), Wortschatz kürzen und nach int8 umrechnen (braucht onnx)."""
    voll = Path(konfig.datenordner) / "modelle" / "bedeutung-voll"
    voll.mkdir(parents=True, exist_ok=True)
    for name, (pfad, sha, _) in BEDEUTUNG_DATEIEN.items():
        ziel = voll / name
        if ziel.exists() and pruefsumme(ziel) == sha:
            continue
        melden(f"Lade {name} …")
        laden(f"{QUELLE}/{BEDEUTUNG_REPO}/resolve/{BEDEUTUNG_REVISION}/{pfad}", ziel, sha)
    ziel = bedeutungsordner(konfig)
    ziel.mkdir(parents=True, exist_ok=True)
    einstellung = dict(BEDEUTUNG_EINSTELLUNG)
    if not _bedeutung_umrechnen(voll, ziel, melden):
        melden("Paket onnx fehlt: volles Modell (rund 470 MB, langsamer, mehr Speicher). Mit onnx erneut aufrufen.")
        shutil.copyfile(voll / MODELL, ziel / MODELL)
        shutil.copyfile(voll / TOKENIZER, ziel / TOKENIZER)
        einstellung["name"] = "multilingual-e5-small"
    (ziel / "bedeutung.json").write_text(json.dumps(einstellung, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(voll)
    melden("Eingerichtet. Jetzt `dokumentensuche aufbauen`: die Vektoren werden einmal berechnet.")
    return 0


def zustimmung(name, ja, eingabe=input, interaktiv=None):
    if ja:
        return True
    interaktiv = sys.stdin.isatty() if interaktiv is None else interaktiv
    if not interaktiv:
        return False
    return eingabe(f"{BAUSTEINE[name]['name']} herunterladen? Lizenz gelesen, mit „ja“ zustimmen: ").strip() == "ja"


def ausfuehren(konfig, baustein, ja=False, melden=print, eingabe=input, interaktiv=None):
    stand = zustand(konfig)
    if baustein == "liste":
        for name in BAUSTEINE:
            melden(f"[{'x' if stand[name] else ' '}] {name}: {BAUSTEINE[name]['name']}")
        melden("Details: dokumentensuche zusatz <name>. Die Suche funktioniert ohne jeden Baustein.")
        return 0
    for zeile in beschreibung(baustein):
        melden(zeile)
    if baustein not in ("reranker", "bedeutung"):
        melden(f"  Status: {'eingerichtet' if stand[baustein] else 'nicht eingerichtet'}")
        return 0
    if not zustimmung(baustein, ja, eingabe, interaktiv):
        melden(f"Nichts heruntergeladen. Zustimmen mit: dokumentensuche zusatz {baustein} --ja")
        return 1
    try:
        (reranker if baustein == "reranker" else bedeutung)(konfig, melden)
        return 0
    except (ZusatzFehler, OSError) as fehler:
        melden(f"Abgebrochen: {fehler}")
        return 1
