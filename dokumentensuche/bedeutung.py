# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Bedeutungssuche (optionaler Baustein): Vektoren je Abschnitt aus einem kleinen Einbettungsmodell.

Beim Aufbau bekommt jeder Abschnitt einen Vektor (int8, je Zeile ein Maßstab), bei der Suche wird nur die Frage
eingebettet und blockweise mit allen Vektoren verglichen. Kandidaten aus Wort- und Bedeutungssuche werden danach in
suche.py gemischt. Modell lokal (ONNX, ohne torch) im Ordner <Datenordner>/modelle/bedeutung oder ein
OpenAI-kompatibler Endpunkt (z. B. Ollama). Ohne Modell, ohne numpy/onnxruntime oder ohne Vektoren bleibt die
Suche bei der Wortsuche.

Ablage je Stand: bedeutung/vektoren.i8 (N×D), bedeutung/masse.f4 (N), bedeutung/schluessel.i4 (N×2: Dokument,
Abschnitt) und bedeutung/info.json (Modell, Maße, Lesezeit je Dokument für den schrittweisen Aufbau). Vektoren vom
Endpunkt (bedeutung_url) liegen in bedeutung-netz/, die des lokalen Modells in bedeutung/. Sind beide eingestellt,
nutzt die Suche den Endpunkt in den Stufen aus bedeutung_url_stufen und fällt bei einem Ausfall auf das lokale Modell
zurück (siehe suche.py).
"""
import contextlib
import json
import os
import time
import urllib.request
from pathlib import Path

from . import leistung
from .fragenbruecke import FELD as BRUECKE

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # keine Telemetrie von onnxruntime

MODELL, TOKENIZER, EINSTELLUNG = "model.onnx", "tokenizer.json", "bedeutung.json"
ORDNER = "bedeutung"
ORDNER_NETZ = "bedeutung-netz"  # Vektoren vom Endpunkt (bedeutung_url)
VEKTOREN, MASSE, SCHLUESSEL, INFO = "vektoren.i8", "masse.f4", "schluessel.i4", "info.json"


def dateien(generation=0):
    """Namen der drei Datendateien einer Generation. Jede Nachführung schreibt neue Dateien und schaltet über info.json
    um: Windows kann geöffnete Dateien (memmap eines laufenden Servers) nicht ersetzen. Generation 0 = bis 0.2.7."""
    if not generation:
        return VEKTOREN, MASSE, SCHLUESSEL
    return tuple(f"{Path(n).stem}-{generation}{Path(n).suffix}" for n in (VEKTOREN, MASSE, SCHLUESSEL))


def _alte_entfernen(ordner, generation):
    """Dateien anderer Generationen löschen; noch geöffnete (Windows) bleiben bis zum nächsten Mal."""
    gueltig = set(dateien(generation))
    for name in (VEKTOREN, MASSE, SCHLUESSEL):
        for datei in Path(ordner).glob(f"{Path(name).stem}*{Path(name).suffix}"):
            if datei.name not in gueltig:
                with contextlib.suppress(OSError):
                    datei.unlink()
BLOCK = 32768  # Zeilen je Rechenblock (float32: 32768 × 384 × 4 B = 48 MB); große Modelle weniger, siehe _block
BLOCK_BYTES = 64 * 2**20
KOPF_ZEICHEN = 160
KAPITEL_ZEICHEN = 100
KOPF_KAPITEL = 2  # Kopfzeile mit Kapitelüberschrift ([allgemein] bedeutung_kapitel); Wechsel bettet alles neu ein
_geladen = {}


class BedeutungFehler(Exception):
    """Modell oder Endpunkt nicht nutzbar."""


def verfuegbar():
    """numpy, onnxruntime und tokenizers installiert (Extra [semantik])."""
    leistung.bibliotheken_vorbereiten()
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError:
        return False
    return True


def modellordner(konfig):
    if konfig.bedeutung_ordner:
        return Path(konfig.bedeutung_ordner).expanduser()
    return Path(konfig.datenordner) / "modelle" / "bedeutung"


def kopfzeile(meta, seite=None, kapitel=""):
    """Kontext vor jedem Abschnitt: Titel › Kapitel › Art › Ausgabe › Seite."""
    teile = [meta.get("bezeichnung") or meta.get("titel") or "", (kapitel or "")[:KAPITEL_ZEICHEN],
             meta.get("dokumentart") or "", meta.get("ausgabe") or "", f"Seite {seite}" if seite else ""]
    return " › ".join(t for t in teile if t and t != "Dokument")[:KOPF_ZEICHEN + (KAPITEL_ZEICHEN if kapitel else 0)]


class Lokal:
    """ONNX-Modell mit Tokenizer; Pooling und Präfixe aus bedeutung.json."""

    def __init__(self, ordner, faeden=1):
        leistung.bibliotheken_vorbereiten()
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        ordner = Path(ordner)
        if not (ordner / MODELL).exists() or not (ordner / TOKENIZER).exists():
            raise BedeutungFehler(f"Kein Modell in {ordner} (dokumentensuche zusatz bedeutung)")
        self.einstellung = json.loads((ordner / EINSTELLUNG).read_text(encoding="utf-8")) \
            if (ordner / EINSTELLUNG).exists() else {}
        ort.disable_telemetry_events()
        opt = ort.SessionOptions()
        opt.intra_op_num_threads, opt.inter_op_num_threads = max(1, faeden), 1
        self.sitzung = ort.InferenceSession(str(ordner / MODELL), opt, providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(str(ordner / TOKENIZER))
        self.tok.enable_truncation(max_length=int(self.einstellung.get("laenge", 512)))
        self.tok.enable_padding()
        self.eingaben = {e.name for e in self.sitzung.get_inputs()}
        self.np = np
        self.name = self.einstellung.get("name") or ordner.name

    def einbetten(self, texte, frage=False, paket=4):
        np = self.np
        praefix = self.einstellung.get("frage_praefix" if frage else "text_praefix", "")
        reihe = sorted(range(len(texte)), key=lambda i: len(texte[i]))  # ähnliche Längen: wenig Polster
        aus = np.zeros((len(texte), 0), dtype=np.float32)
        for start in range(0, len(texte), paket):
            nummern = reihe[start:start + paket]
            kod = self.tok.encode_batch([praefix + texte[i] for i in nummern])
            ids = np.array([k.ids for k in kod], dtype=np.int64)
            maske = np.array([k.attention_mask for k in kod], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": maske}
            if "token_type_ids" in self.eingaben:
                feed["token_type_ids"] = np.zeros_like(ids)
            h = self.sitzung.run(None, feed)[0]
            if h.ndim == 3 and self.einstellung.get("pooling", "mean") == "cls":
                h = h[:, 0]
            elif h.ndim == 3:
                m = maske[..., None].astype(np.float32)
                h = (h * m).sum(1) / np.maximum(m.sum(1), 1.0)
            if aus.shape[1] == 0:
                aus = np.zeros((len(texte), h.shape[1]), dtype=np.float32)
            aus[nummern] = h
        return _normiert(np, aus)


class Endpunkt:
    """OpenAI-kompatibler Endpunkt (/v1/embeddings), etwa Ollama: url = http://127.0.0.1:11434/v1."""

    def __init__(self, url, modell, schluessel_variable="", frage_praefix="", zeitlimit=120, schwach_unter=None):
        leistung.bibliotheken_vorbereiten()
        import numpy as np
        self.np, self.url, self.modell = np, url.rstrip("/") + "/embeddings", modell
        self.schluessel = os.environ.get(schluessel_variable, "") if schluessel_variable else ""
        self.frage_praefix, self.zeitlimit, self.name = frage_praefix, zeitlimit, f"{modell} @ {url}"
        self.einstellung = {} if schwach_unter is None else {"schwach_unter": schwach_unter}
        if not self.url.startswith(("http://", "https://")):
            raise BedeutungFehler("bedeutung_url muss mit http:// oder https:// beginnen")

    def einbetten(self, texte, frage=False, paket=16, zeitlimit=None):
        np = self.np
        aus = []
        zeitlimit = zeitlimit or self.zeitlimit
        for start in range(0, len(texte), paket):
            stueck = [(self.frage_praefix if frage else "") + t for t in texte[start:start + paket]]
            kopf = {"Content-Type": "application/json"}
            if self.schluessel:
                kopf["Authorization"] = f"Bearer {self.schluessel}"
            anfrage = urllib.request.Request(self.url, json.dumps({"model": self.modell, "input": stueck}).encode(),
                                             kopf, method="POST")
            # Begründung nosec B310/nosemgrep: Schema beim Start auf http(s) geprüft (BedeutungFehler)
            with urllib.request.urlopen(anfrage, timeout=zeitlimit) as antwort:  # nosec B310 # nosemgrep
                daten = json.loads(antwort.read().decode("utf-8"))
            aus += [d["embedding"] for d in sorted(daten["data"], key=lambda d: d.get("index", 0))]
        return _normiert(np, np.array(aus, dtype=np.float32))


def _normiert(np, v):
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)


def modell(konfig, faeden=1):
    """Lokales Modell oder Endpunkt nach Konfiguration (Endpunkt zuerst), zwischengespeichert; None ohne Modell."""
    return netz_modell(konfig) or lokal_modell(konfig, faeden)


def netz_modell(konfig):
    """Endpunkt aus bedeutung_url, sonst None."""
    if not konfig.an("bedeutung") or not konfig.bedeutung_url or not verfuegbar():
        return None
    schluessel = ("url", konfig.bedeutung_url, konfig.bedeutung_modell, konfig.bedeutung_frage_praefix)
    if schluessel not in _geladen:
        schwelle = getattr(konfig, "bedeutung_url_schwach_unter", float("-inf"))
        _geladen[schluessel] = Endpunkt(konfig.bedeutung_url, konfig.bedeutung_modell,
                                        konfig.bedeutung_schluessel_variable, konfig.bedeutung_frage_praefix,
                                        schwach_unter=None if schwelle == float("-inf") else schwelle)
    return _geladen[schluessel]


def lokal_modell(konfig, faeden=1):
    """Lokales ONNX-Modell (eigener Ordner oder `zusatz bedeutung`), sonst None."""
    if not konfig.an("bedeutung") or not verfuegbar():
        return None
    ordner = modellordner(konfig)
    if not (ordner / MODELL).exists():
        return None
    schluessel = ("lokal", str(ordner), faeden)
    if schluessel not in _geladen:
        _geladen[schluessel] = Lokal(ordner, faeden)
    return _geladen[schluessel]


def _block(dim):
    """Zeilen je Rechenblock: höchstens BLOCK, bei großen Vektoren (z. B. 4096) weniger, rund 64 MB float32."""
    return min(BLOCK, max(1024, BLOCK_BYTES // max(1, 4 * int(dim or 1))))


# ---------------------------------------------------------------- Ablage

class Ablage:
    """Lesender Zugriff auf die Vektoren eines Stands (memmap, blockweise)."""

    def __init__(self, stand, ordner=ORDNER):
        leistung.bibliotheken_vorbereiten()
        import numpy as np
        self.np, self.ordner = np, Path(stand) / ordner
        info_datei = self.ordner / INFO
        self.info = json.loads(info_datei.read_text(encoding="utf-8")) if info_datei.exists() else {}
        self.anzahl = int(self.info.get("anzahl", 0))
        dim = int(self.info.get("dim", 0))
        if self.anzahl and dim:
            vektoren, masse, schluessel = dateien(int(self.info.get("generation", 0)))
            self.v = np.memmap(self.ordner / vektoren, dtype=np.int8, mode="r", shape=(self.anzahl, dim))
            self.masse = np.fromfile(self.ordner / masse, dtype=np.float32, count=self.anzahl)
            self.schluessel = np.fromfile(self.ordner / schluessel, dtype=np.int32,
                                          count=2 * self.anzahl).reshape(self.anzahl, 2)
        else:
            self.anzahl = 0

    def suchen(self, frage, grenze=100, erlaubt=None):
        """[(dok, abschnitt, ähnlichkeit)] der besten Abschnitte; erlaubt: Menge zugelassener Dokumente."""
        np = self.np
        if not self.anzahl:
            return []
        q = np.asarray(frage, dtype=np.float32).ravel()
        maske = np.isin(self.schluessel[:, 0], np.fromiter(erlaubt, dtype=np.int32)) if erlaubt is not None else None
        beste_w, beste_i = np.empty(0, dtype=np.float32), np.empty(0, dtype=np.int64)
        block = _block(self.v.shape[1])
        for start in range(0, self.anzahl, block):
            ende = min(start + block, self.anzahl)
            w = (self.v[start:ende].astype(np.float32) @ q) * self.masse[start:ende]
            if maske is not None:
                w[~maske[start:ende]] = -2.0
            k = min(grenze, len(w))
            top = np.argpartition(-w, k - 1)[:k]
            beste_w = np.concatenate([beste_w, w[top]])
            beste_i = np.concatenate([beste_i, top + start])
            if len(beste_w) > grenze:
                behalten = np.argpartition(-beste_w, grenze - 1)[:grenze]
                beste_w, beste_i = beste_w[behalten], beste_i[behalten]
        ordnung = np.argsort(-beste_w)
        return [(int(self.schluessel[i, 0]), int(self.schluessel[i, 1]), float(beste_w[j]))
                for j, i in zip(ordnung, beste_i[ordnung]) if beste_w[j] > -2.0]


def _quantisieren(np, v):
    """int8 je Zeile mit eigenem Maßstab (Vektoren sind normiert)."""
    mass = np.maximum(np.abs(v).max(axis=1), 1e-12) / 127.0
    return np.round(v / mass[:, None]).astype(np.int8), mass.astype(np.float32)


class _Schreiber:
    """Schreibt Vektoren, Maßstäbe und Schlüssel blockweise in .neu-Dateien."""

    def __init__(self, np, ordner, rechner, paket):
        self.np, self.rechner, self.paket = np, rechner, paket
        self.tmp = [ordner / (n + ".neu") for n in (VEKTOREN, MASSE, SCHLUESSEL)]
        self.dateien = [open(t, "wb") for t in self.tmp]  # in schliessen() geschlossen
        self.puffer, self.anzahl, self.zahl, self.dim = [], 0, 0, 0

    def uebernehmen(self, alt, behalten):
        """Unveränderte Vektoren aus dem alten Stand kopieren."""
        np = self.np
        block = _block(alt.v.shape[1])
        for start in range(0, alt.anzahl, block):
            teil = behalten[start:start + block]
            for datei, feld in zip(self.dateien, (alt.v, alt.masse, alt.schluessel)):
                datei.write(np.ascontiguousarray(feld[start:start + block][teil]).tobytes())
        self.anzahl += int(behalten.sum())
        self.dim = alt.v.shape[1]

    def hinzu(self, nr, abschnitt, text):
        self.puffer.append((nr, abschnitt, text))
        if len(self.puffer) >= self.paket:
            self.leeren()

    def leeren(self):
        if not self.puffer:
            return
        np = self.np
        v = self.rechner.einbetten([t for _, _, t in self.puffer])
        self.dim = v.shape[1]
        q, mass = _quantisieren(np, v)
        schluessel = np.array([(d, a) for d, a, _ in self.puffer], dtype=np.int32)
        for datei, teil in zip(self.dateien, (q, mass, schluessel)):
            datei.write(teil.tobytes())
        self.anzahl += len(self.puffer)
        self.zahl += len(self.puffer)
        self.puffer.clear()

    def schliessen(self):
        for datei in self.dateien:
            datei.close()


def _groesse_mb(anzahl, dim):
    return round(anzahl * (dim + 12) / 2**20, 1) if anzahl else 0.0


def _abschnitt_text(a, dokument, kopf, mit_bruecke):
    """Eingabe des Modells: Kopfzeile (Titel, Seite, Kapitel), Abschnitt und gegebenenfalls die Fragenbrücke."""
    text = a["text"] or ""
    if mit_bruecke and a.get(BRUECKE):
        text = f"{text}\n{a[BRUECKE]}"
    if kopf:
        kapitel = a.get("kapitel") if kopf == KOPF_KAPITEL else ""
        text = f"{kopfzeile(dokument, a.get('seite'), kapitel)}\n{text}"
    return text


def _einbetten(schreiber, neu, index, dokumente, kopf, melden, bruecke=frozenset()):
    """Alle Abschnitte der neuen oder geänderten Dokumente einbetten (mit Kopfzeile). bruecke: Sammlungen, deren
    Fragenbrücke an den Abschnittstext angehängt wird."""
    for i, nr in enumerate(neu, 1):
        mit_bruecke = dokumente[nr].get("sammlung") in bruecke
        for a in index.abschnitte(str(nr)):
            schreiber.hinzu(nr, a["abschnitt"], _abschnitt_text(a, dokumente[nr], kopf, mit_bruecke))
        if i % 200 == 0:
            melden(f"Bedeutung: {i}/{len(neu)} Dokumente, {schreiber.zahl} Abschnitte eingebettet")
    schreiber.leeren()


def _umziehen(stand, ordner, name):
    """Vektoren eines Endpunkts lagen bis 0.1.1 in bedeutung/: einmal nach bedeutung-netz/ verschieben."""
    alt, neu = Path(stand) / ORDNER, Path(stand) / ordner
    if ordner == ORDNER or neu.exists() or not (alt / INFO).exists():
        return
    try:
        info = json.loads((alt / INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if info.get("modell") == name:
        os.replace(alt, neu)


def aktualisieren(stand, index, dokumente, rechner, melden=print, kopf=True, paket=64, ordner=ORDNER,
                  bruecke=frozenset()):
    """Vektoren für neue und geänderte Dokumente berechnen, entfernte streichen.

    dokumente: {nr: Metadaten mit gelesen}; index: idx.Index des Stands. Rückgabe: Zahlen für den Bericht.
    kopf: False ohne Kopfzeile, True mit Titel/Art/Ausgabe/Seite, KOPF_KAPITEL zusätzlich mit Kapitelüberschrift.
    ordner: ORDNER (lokales Modell) oder ORDNER_NETZ (Endpunkt). Bei anderem Modell als im Stand wird alles neu
    eingebettet. bruecke: Sammlungen mit Fragenbrücke in der Einbettung (Änderungen erkennt der Aufbau und liest die
    Dokumente neu, dadurch werden sie hier neu eingebettet).
    """
    leistung.bibliotheken_vorbereiten()
    import numpy as np
    _umziehen(stand, ordner, rechner.name)
    name_ordner = ordner
    ordner = Path(stand) / name_ordner
    ordner.mkdir(parents=True, exist_ok=True)
    alt = Ablage(stand, name_ordner)
    gleiches_modell = alt.info.get("modell") == rechner.name and alt.info.get("kopf") == kopf
    bekannt = {int(k): v for k, v in alt.info.get("dokumente", {}).items()} if gleiches_modell else {}
    zeit = {nr: m.get("gelesen") or 0 for nr, m in dokumente.items()}
    neu = sorted(nr for nr in zeit if bekannt.get(nr) != zeit[nr])
    if gleiches_modell and not neu and set(bekannt) == set(zeit):
        return {"eingebettet": 0, "dokumente": 0, "vektoren": alt.anzahl, "sekunden": 0.0,
                "mb": _groesse_mb(alt.anzahl, alt.v.shape[1] if alt.anzahl else 0)}
    t0 = time.time()
    schreiber = _Schreiber(np, ordner, rechner, paket)
    try:
        if alt.anzahl and gleiches_modell:
            neu_menge = set(neu)
            gueltig = np.fromiter((nr for nr in zeit if nr not in neu_menge), dtype=np.int32)
            schreiber.uebernehmen(alt, np.isin(alt.schluessel[:, 0], gueltig))
        _einbetten(schreiber, neu, index, dokumente, kopf, melden, bruecke)
    finally:
        schreiber.schliessen()
    generation = int(alt.info.get("generation", 0)) + 1
    del alt
    for tmp, ziel in zip(schreiber.tmp, dateien(generation)):
        os.replace(tmp, ordner / ziel)
    info = {"modell": rechner.name, "kopf": kopf, "dim": schreiber.dim, "anzahl": schreiber.anzahl,
            "dokumente": {str(nr): zeit[nr] for nr in zeit}, "stand": time.time(), "generation": generation}
    neu_info = ordner / (INFO + ".neu")
    neu_info.write_text(json.dumps(info), encoding="utf-8")
    os.replace(neu_info, ordner / INFO)
    _alte_entfernen(ordner, generation)
    return {"eingebettet": schreiber.zahl, "dokumente": len(neu), "vektoren": schreiber.anzahl,
            "sekunden": round(time.time() - t0, 1), "mb": _groesse_mb(schreiber.anzahl, schreiber.dim)}
