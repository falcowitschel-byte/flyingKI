# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Konfiguration (dokumentensuche.toml) und Datenordner (~/.dokumentensuche, Rechte 700).

Suchreihenfolge der Konfiguration: DOKUMENTENSUCHE_KONFIG, <Datenordner>/dokumentensuche.toml.
Datenordner: DOKUMENTENSUCHE_HOME oder ~/.dokumentensuche. Liegt er (oder eine Schlüsseldatei) in einem
synchronisierten Ordner (DOKUMENTENSUCHE_GESPERRT oder [allgemein] synchronisierte_ordner), gibt es einen Hinweis
mit Bestätigung, aber keine Sperre.
"""
import difflib
import fnmatch
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ARTEN = ("ordner", "paperless", "normen")
KLASSEN = ("privat", "oeffentlich")
# Cross-Encoder je Sammlung: allein ordnet die besten Abschnitte neu, gemischt per Rangfusion mit der bisherigen
# Reihenfolge, aus ohne Cross-Encoder (Messung 19.12.2026: hilft bei Sachfragen, schadet bei „welche Norm regelt …“)
NACHSORTIERUNG = ("allein", "gemischt", "aus")
NACHSORTIERUNG_VORGABE = "aus"  # ab 0.2.11 (bis 0.2.10 allein): Cross-Encoder nur ausdrücklich
# Endungen, deren Text gelesen wird; alles andere (außer Ausschluss) nur über Dateiname und Ordnerpfad
TEXT_ENDUNGEN = ("pdf", "docx", "docm", "xlsx", "xlsm", "pptx", "eml", "txt", "md", "csv", "tsv", "vtt", "srt",
                 "html", "htm")
# Code, Programme, Systemdateien, Maschinendaten: gar nicht aufnehmen
AUSSCHLUSS_ENDUNGEN = ("py", "pyc", "pyo", "js", "mjs", "cjs", "ts", "tsx", "jsx", "css", "scss", "less", "map",
                       "sh", "bash", "ps1", "psm1", "bat", "cmd", "exe", "dll", "so", "dylib", "msi", "bin", "o",
                       "a", "obj", "class", "jar", "lnk", "tmp", "ini", "db", "sqlite", "sqlite3", "lock", "log",
                       "json", "jsonl", "pkl", "npy", "npz", "onnx", "pt", "whl", "ds_store", "crdownload", "part")
SYNCHRON_VARIABLE = "DOKUMENTENSUCHE_GESPERRT"  # synchronisierte Ordner, mit os.pathsep getrennt
SYNCHRON_DATEI = "synchron_bestaetigt.txt"
# Gewicht des Normprofils je Sammlung mit profil = true (Messung 19.12.2026: Normen mit KI-Begriffen, Gewicht 4)
PROFIL_GEWICHT = 4.0


class KonfigFehler(ValueError):
    """Fehler in der Konfiguration."""


@dataclass
class Sammlung:
    name: str
    art: str
    pfade: list = field(default_factory=list)
    klasse: str = "privat"
    klassen: dict = field(default_factory=dict)  # Unterordner (relativ, mit /) -> Klasse
    ausschluss_ordner: list = field(default_factory=list)  # relativ zum Sammlungspfad, mit /
    ausschluss_muster: list = field(default_factory=list)  # Dateimuster (*, ?), geprüft an Name und Pfad
    aktenverzeichnis: dict = field(default_factory=dict)  # datei, ordner_spalte, nummer_spalte, felder, trennzeichen
    korrekturen: str = ""  # CSV mit Korrekturen der Erkennung (siehe metadaten.korrekturen_laden)
    url: str = ""
    token_datei: str = ""
    ordner: str = ""  # normen: Projektordner der Normensuche
    abschnitt_zeichen: int = 0  # 0 = Vorgabe aus [allgemein]
    ki: str = "lokal"  # Text an eine KI: aus, lokal (nur Modelle auf diesem Rechner) oder online
    ki_bestaetigt: bool = False  # Hinweis zu online gelesen und bestätigt (alternativ `ki zustimmen`)
    fragenbruecke: str = ""  # JSONL mit Begriffen und Beispielfragen je Abschnitt (fragenbruecke.py), leer = aus
    fragenbruecke_gewicht: float = 0.5  # Gewicht des eigenen Wortfelds (Abschnittstext 3,0, Titel 2,0)
    fragenbruecke_bedeutung: bool = True  # Text auch in die Bedeutungs-Einbettung (Änderung: Sammlung neu lesen)
    nachsortierung: str = ""  # allein, gemischt oder aus; leer = [allgemein] nachsortierung
    # Normprofil je Sammlung (ab 0.2.10). None = keine eigene Einstellung: Verhalten wie bis 0.2.9 ([allgemein]
    # profil_gewicht, KI-Begriffe aus <Datenordner>/ki/begriffe.jsonl). True/False: eigenes Gewicht und eigene Datei.
    profil: bool | None = None
    profil_gewicht: float = PROFIL_GEWICHT
    profil_begriffe: str = ""  # JSONL {"datei": <relativer Pfad>, "begriffe": [...]} (profil.begriffe_laden)

    def eigenes_profil(self):
        """Hat die Sammlung eigene Profil-Einstellungen (profil, profil_gewicht oder profil_begriffe)?"""
        return self.profil is not None

    def klasse_fuer(self, rel):
        """Klasse einer Datei: längster passender Unterordner aus klassen, sonst Sammlungsklasse."""
        teile = PurePosixPath(rel).parts
        beste, laenge = self.klasse, -1
        for ordner, klasse in self.klassen.items():
            praefix = PurePosixPath(ordner).parts
            if teile[:len(praefix)] == praefix and len(praefix) > laenge:
                beste, laenge = klasse, len(praefix)
        return beste

    def ausgeschlossen(self, rel):
        teile = PurePosixPath(rel).parts
        if any(teile[:len(PurePosixPath(o).parts)] == PurePosixPath(o).parts for o in self.ausschluss_ordner):
            return True
        rel_klein, name = rel.lower(), PurePosixPath(rel).name.lower()
        return any(fnmatch.fnmatchcase(name, m) or fnmatch.fnmatchcase(rel_klein, m) for m in self.ausschluss_muster)


# Bausteine und Vorgaben. Was abgeschaltet ist, wird weder berechnet noch geladen.
BAUSTEINE = {
    "normen": True,              # Dokumentart, Nummer, Ausgabe und Stand von Normen und Regelwerken
    "verknuepfungen": True,      # Ausgaben, Beiblätter, Verweise zwischen Dokumenten, Vorausschau
    "vervollstaendigung": True,  # Nummernregister und Vorschläge beim Tippen
    "leistungsmodus": True,      # Modus nach Netzteil, Speicher und Kernen; aus = immer sparsam
    "synonyme": True,            # Synonymgruppen bei der Suche
    "reranker": True,            # Nachsortierung, nur wenn installiert und Modell vorhanden
    "ocr": False,                # Texterkennung mit Tesseract (muss installiert sein)
    "ki": True,                  # eigene KI, nur wenn zusätzlich ki_url gesetzt ist
    "bedeutung": False,          # Bedeutungssuche (ab 0.2.11 Vorgabe aus, README „Empfohlener Betrieb“), nur wenn
                                 # zusätzlich installiert und Modell (oder Endpunkt) vorhanden
    "fragenbruecke": False,      # eigenes Wortfeld je Abschnitt (ab 0.2.11 Vorgabe aus), nur wenn eine Sammlung eine
                                 # Datei angibt
    "fragewoerter": True,        # Fragewörter und Du-Form („warum“, „dass“, „du“) zählen nicht als Suchbegriff
}


@dataclass
class Konfig:
    sammlungen: list
    datenordner: Path
    max_datei_mb: float = 64.0
    max_zeichen: int = 10_000_000  # Text je Datei; 0 = ohne Grenze
    max_zeichen_tabelle: int = 1_000_000  # Text je Tabelle (XLSX, CSV, TSV); 0 = wie max_zeichen
    abschnitt_zeichen: int = 1500
    profil_gewicht: float = 2.0  # Feld profil für Sammlungen ohne eigene Einstellung (wie bis 0.2.9)
    pruefen_minuten: int = 10
    text_endungen: tuple = TEXT_ENDUNGEN
    ausschluss_endungen: tuple = AUSSCHLUSS_ENDUNGEN
    nummernmuster: dict = field(default_factory=dict)
    reranker_ordner: str = ""
    nachsortierung: str = NACHSORTIERUNG_VORGABE  # Vorgabe für Sammlungen ohne eigene Einstellung
    # Findet die strenge Abfrage (60-%-Regel) weniger Abschnitte, ergänzt eine gelockerte; 0 = aus (Vorgabe: kostete am
    # BMF-Prüfsatz Treffer, half bei ausformulierten Fallfragen über viele kurze Lehrtexte mit 20)
    locker_unter: int = 0
    teilwoerter: str = ""  # eigene Teilwortliste (leer = mitgelieferte Liste), Änderung erst nach aufbauen --neu
    synonyme: str = ""  # zusätzliche Synonymdatei (eine Gruppe je Zeile, Begriffe mit ; getrennt)
    ocr: bool = False  # Tesseract für Scans ohne Textebene, nur wenn installiert
    ki_url: str = ""  # OpenAI-kompatibler Endpunkt (…/v1), leer = KI aus
    ki_modell: str = ""
    ki_schluessel_datei: str = ""  # Schlüssel aus einer Datei außerhalb des Pakets …
    ki_schluessel_variable: str = "DOKUMENTENSUCHE_KI_SCHLUESSEL"  # … oder aus dieser Umgebungsvariable
    ki_api: str = "auto"  # openai (/chat/completions), anthropic (/messages) oder auto (nach Adresse)
    ki_parameter: dict = field(default_factory=dict)  # zusätzliche Felder, z. B. {reasoning_effort = "none"}
    ki_begriffe: bool = True  # KI-Begriffe (ki/begriffe.jsonl) ins Profil, nur Sammlungen ohne eigene Einstellung
    ki_anfragen_online: bool = False  # eigene Suchanfragen (Vorschläge, Synonyme) auch an eine Online-KI
    suchprotokoll: bool = False  # schwache Suchanfragen lokal merken (für Synonymvorschläge), Vorgabe aus
    nachfuehren: bool = True  # Oberfläche prüft regelmäßig auf Änderungen
    bausteine: dict = field(default_factory=lambda: dict(BAUSTEINE))
    adresse: str = "127.0.0.1"  # Bind-Adresse für Weboberfläche und MCP über HTTP
    hosts: tuple = ()  # erlaubte Host-Namen bei einer anderen Adresse (leer = jeder)
    web_port: int = 8765
    mcp_port: int = 8766
    synchronisiert: tuple = ()  # Ordner, die mit anderen Rechnern oder einer Cloud abgeglichen werden
    synchron_bestaetigt: bool = False  # Hinweise zu synchronisierten Ordnern gelesen (alternativ `aufbauen --ja`)
    bedeutung_ordner: str = ""  # eigenes Modell (ONNX); leer = Modell von `zusatz bedeutung`
    bedeutung_url: str = ""  # stattdessen Endpunkt (…/v1, OpenAI-kompatibel oder Ollama)
    bedeutung_modell: str = ""  # Modellname am Endpunkt
    bedeutung_schluessel_variable: str = "DOKUMENTENSUCHE_BEDEUTUNG_SCHLUESSEL"
    bedeutung_bestaetigt: bool = False  # Endpunkt außerhalb dieses Rechners bestätigt
    bedeutung_frage_praefix: str = ""  # Vorsatz vor der Frage, falls das Modell am Endpunkt einen verlangt
    bedeutung_kapitel: bool = False  # Kapitelüberschrift in die Kopfzeile der Vektoren (Umschalten: neu einbetten)
    # Endpunkt und lokales Modell zusammen: Endpunkt in diesen Stufen, sonst (und als Rückfall) das lokale Modell
    bedeutung_url_stufen: tuple = ("akku", "laptop", "pc", "max")
    bedeutung_url_beide: bool = False  # Kandidaten aus Endpunkt UND lokalem Modell (Rangfusion)
    bedeutung_url_schwach_unter: float = float("-inf")  # „Keine sichere Fundstelle“ unter dieser Ähnlichkeit
    bedeutung_url_zeitlimit: float = 10.0  # Sekunden je Suchanfrage an den Endpunkt, danach Rückfall
    # KI-Nachsortierung (Sprachmodell über ki_url): in diesen Stufen, leer = aus
    reranker_ki_stufen: tuple = ()
    reranker_ki_modell: str = ""  # leer: das Modell aus ki_modell
    reranker_ki_kandidaten: int = 20
    reranker_ki_zeichen: int = 1600  # Text je Abschnitt an die KI (Abschnitte haben rund 1 500 Zeichen)
    reranker_ki_zeitlimit: float = 30.0  # Sekunden; ein hängender KI-Rechner hält nur die erste Suche so lange auf
    reranker_ki_schwach_unter: int = 1  # beste Note (0–3) darunter: „Keine sichere Fundstelle“; 0 = aus
    stufe: str = ""  # Leistungsstufe fest: akku, laptop, pc, max (auch sparsam/stark); leer oder auto = nach Rechner
    hinweise: list = field(default_factory=list)  # unbekannte oder falsch platzierte Einstellungen
    quelle: str = ""

    def synchron_hinweise(self):
        """Hinweise, wenn Datenordner oder Schlüsseldateien in synchronisierten Ordnern liegen (keine Sperre)."""
        aus = []
        if im_ordner(self.datenordner, self.synchronisiert):
            aus.append(f"Datenordner {self.datenordner} liegt in einem synchronisierten Ordner; Index und Auszüge "
                       "werden dann mit abgeglichen.")
        dateien = [("ki_schluessel_datei", self.ki_schluessel_datei)]
        dateien += [(f"token_datei der Sammlung {s.name}", s.token_datei) for s in self.sammlungen if s.token_datei]
        for was, datei in dateien:
            if datei and im_ordner(datei, self.synchronisiert):
                aus.append(f"{was} liegt in einem synchronisierten Ordner.")
        if self.ki_schluessel_datei and im_ordner(self.ki_schluessel_datei, [Path(__file__).resolve().parent]):
            aus.append("ki_schluessel_datei liegt im Programmordner und würde beim Weitergeben mitkopiert.")
        return aus

    def synchron_ok(self):
        """Bestätigt in der Konfiguration oder für genau diese Hinweise im Datenordner."""
        datei = self.datenordner / SYNCHRON_DATEI
        return self.synchron_bestaetigt or (datei.is_file() and
                                             datei.read_text(encoding="utf-8") == "\n".join(self.synchron_hinweise()))

    def synchron_merken(self):
        (self.datenordner / SYNCHRON_DATEI).write_text("\n".join(self.synchron_hinweise()), encoding="utf-8")

    def an(self, baustein):
        """Ist der Baustein eingeschaltet? (ocr und ki zusätzlich über ocr bzw. ki_url)"""
        if baustein == "ocr":
            return self.ocr
        if baustein == "ki":
            return bool(self.ki_url) and self.bausteine.get("ki", True)  # ki = false leert ki_url beim Laden
        return self.bausteine.get(baustein, BAUSTEINE[baustein])

    def nachsortierung_fuer(self, namen=None):
        """Cross-Encoder für eine Suche über diese Sammlungen (None: alle eigenen). Gilt für alle dieselbe Einstellung,
        dann diese; sonst gemischt (der Cross-Encoder wirkt mit, ordnet aber nicht allein)."""
        eigene = [s for s in self.sammlungen if s.art != "normen" and (namen is None or s.name in namen)]
        werte = {s.nachsortierung or self.nachsortierung for s in eigene} or {self.nachsortierung}
        return werte.pop() if len(werte) == 1 else "gemischt"

    def bruecke_gewichte(self):
        """{Sammlung: Gewicht} der Sammlungen mit Fragenbrücke (Baustein an, Datei gesetzt, Gewicht > 0)."""
        if not self.an("fragenbruecke"):
            return {}
        return {s.name: s.fragenbruecke_gewicht for s in self.sammlungen
                if s.fragenbruecke and s.fragenbruecke_gewicht > 0}

    def profil_gewichte(self):
        """{Sammlung: Gewicht des Feldes profil} für alle eigenen Sammlungen; 0 = Feld wird nicht abgefragt.
        Ohne eigene Einstellung gilt [allgemein] profil_gewicht wie bis 0.2.9."""
        return {s.name: (s.profil_gewicht if s.profil else 0.0) if s.eigenes_profil() else self.profil_gewicht
                for s in self.sammlungen if s.art != "normen"}

    def sammlung(self, name):
        for s in self.sammlungen:
            if s.name == name:
                return s
        raise KonfigFehler(f"Sammlung unbekannt: {name}")


def synchronisierte_ordner(umgebung=None, weitere=()):
    """Ordner aus DOKUMENTENSUCHE_GESPERRT (mit os.pathsep getrennt) und aus der Konfiguration; Vorgabe keine."""
    umgebung = os.environ if umgebung is None else umgebung
    roh = [*umgebung.get(SYNCHRON_VARIABLE, "").split(os.pathsep), *weitere]
    return tuple(Path(p).expanduser().resolve() for p in roh if str(p).strip())


def im_ordner(pfad, ordner):
    pfad = Path(pfad).expanduser().resolve()
    return any(pfad == g or g in pfad.parents for g in ordner)


def datenordner(umgebung=None):
    """Datenordner anlegen (700) und zurückgeben."""
    umgebung = os.environ if umgebung is None else umgebung
    ordner = Path(umgebung.get("DOKUMENTENSUCHE_HOME") or Path.home() / ".dokumentensuche").expanduser()
    ordner.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        ordner.chmod(0o700)
    return ordner


def _akten(roh, name):
    if not roh:
        return {}
    if not roh.get("datei"):
        raise KonfigFehler(f"Sammlung {name}: aktenverzeichnis.datei fehlt")
    return {"datei": str(Path(roh["datei"]).expanduser()), "ordner_spalte": roh.get("ordner_spalte", "Ordnerpfad"),
            "nummer_spalte": roh.get("nummer_spalte", ""), "felder": list(roh.get("felder", [])),
            "trennzeichen": roh.get("trennzeichen", ";")}


def _art_pruefen(roh, name, art, pfade, token):
    if art == "ordner" and not pfade:
        raise KonfigFehler(f"Sammlung {name}: pfade fehlt")
    if art == "paperless":
        if not roh.get("url", "").startswith(("http://", "https://")):
            raise KonfigFehler(f"Sammlung {name}: url mit http:// oder https:// angeben")
        if not token:
            raise KonfigFehler(f"Sammlung {name}: token_datei angeben (Datei mit dem API-Token)")
    if art == "normen" and not roh.get("ordner"):
        raise KonfigFehler(f"Sammlung {name}: ordner der Normensuche angeben")


KI_STUFEN = ("aus", "lokal", "online")


def _ki_stufe(roh, name):
    if "ki" in roh:
        stufe = str(roh["ki"]).strip().lower()
    elif "ki_erlaubt" in roh:  # ältere Schreibweise: true = online nach Bestätigung, false = aus
        stufe = "online" if roh["ki_erlaubt"] else "aus"
    else:
        stufe = "lokal"
    if stufe not in KI_STUFEN:
        raise KonfigFehler(f"Sammlung {name}: ki muss aus, lokal oder online sein")
    return stufe


def _nachsortierung(wert, wo, vorgabe=""):
    wert = str(wert if wert is not None else vorgabe).strip().lower()
    if wert and wert not in NACHSORTIERUNG:
        raise KonfigFehler(f"{wo}: nachsortierung muss {', '.join(NACHSORTIERUNG)} sein, nicht {wert!r}")
    return wert


def _gewicht(wert, wo, schluessel="fragenbruecke_gewicht"):
    try:
        zahl = float(wert)
    except (TypeError, ValueError):
        zahl = -1.0
    if not 0 <= zahl <= 10:
        raise KonfigFehler(f"{wo}: {schluessel} muss eine Zahl von 0 bis 10 sein")
    return zahl


PROFIL_SCHLUESSEL = ("profil", "profil_gewicht", "profil_begriffe")


def _profil(roh, name):
    """-> {profil, profil_gewicht, profil_begriffe} einer Sammlung. Ohne einen der drei Schlüssel: profil None
    (Verhalten wie 0.2.9). profil_gewicht oder profil_begriffe allein schalten das Profil ein."""
    if not any(k in roh for k in PROFIL_SCHLUESSEL):
        return {}
    an = roh.get("profil", True)
    if not isinstance(an, bool):
        raise KonfigFehler(f"Sammlung {name}: profil = true oder false")
    if isinstance(roh.get("profil_gewicht"), bool):
        raise KonfigFehler(f"Sammlung {name}: profil_gewicht muss eine Zahl von 0 bis 10 sein")
    begriffe = roh.get("profil_begriffe", "")
    if not isinstance(begriffe, str):
        raise KonfigFehler(f"Sammlung {name}: profil_begriffe ist der Pfad einer JSONL-Datei")
    if roh.get("art") == "normen":
        raise KonfigFehler(f"Sammlung {name}: profil gilt nicht für art = \"normen\" (die Normensuche hat ein eigenes)")
    return {"profil": an,
            "profil_gewicht": _gewicht(roh.get("profil_gewicht", PROFIL_GEWICHT), f"Sammlung {name}", "profil_gewicht"),
            "profil_begriffe": _pfad(begriffe.strip())}


def _unterordner(ordner):
    """Unterordner relativ zur Sammlung, immer mit / (unter Windows auch mit \\ geschrieben)."""
    return str(ordner).replace("\\", "/").strip("/")


def _sammlung(roh, nr, muster=()):
    name = str(roh.get("name") or "").strip()
    art = roh.get("art", "ordner")
    if not name or not name.replace("-", "").replace("_", "").isalnum():
        raise KonfigFehler(f"Sammlung {nr}: name fehlt oder enthält Sonderzeichen")
    if art not in ARTEN:
        raise KonfigFehler(f"Sammlung {name}: art muss {', '.join(ARTEN)} sein")
    klassen = {_unterordner(k): v for k, v in (roh.get("klassen") or {}).items()}
    if any(k not in KLASSEN for k in [roh.get("klasse", "privat"), *klassen.values()]):
        raise KonfigFehler(f"Sammlung {name}: klasse muss privat oder oeffentlich sein")
    pfade = [str(Path(p).expanduser()) for p in roh.get("pfade", [])]
    token = str(roh.get("token_datei", ""))
    _art_pruefen(roh, name, art, pfade, token)
    korrekturen = str(Path(roh["korrekturen"]).expanduser()) if roh.get("korrekturen") else ""
    return Sammlung(name=name, art=art, pfade=pfade, klasse=roh.get("klasse", "privat"), klassen=klassen,
                    ausschluss_ordner=[_unterordner(o) for o in roh.get("ausschluss_ordner", [])],
                    ausschluss_muster=[*muster, *(str(m).lower() for m in roh.get("ausschluss_muster", []))],
                    aktenverzeichnis=_akten(roh.get("aktenverzeichnis"), name),
                    korrekturen=korrekturen,
                    url=roh.get("url", "").rstrip("/"), token_datei=str(Path(token).expanduser()) if token else "",
                    ordner=str(roh.get("ordner", "")),
                    abschnitt_zeichen=max(0, int(roh.get("abschnitt_zeichen", 0))),
                    ki=_ki_stufe(roh, name), ki_bestaetigt=bool(roh.get("ki_bestaetigt", False)),
                    fragenbruecke=_pfad(roh.get("fragenbruecke")),
                    fragenbruecke_gewicht=_gewicht(roh.get("fragenbruecke_gewicht", 0.5), f"Sammlung {name}"),
                    fragenbruecke_bedeutung=bool(roh.get("fragenbruecke_bedeutung", True)),
                    nachsortierung=_nachsortierung(roh.get("nachsortierung"), f"Sammlung {name}"),
                    **_profil(roh, name))


def _pfad(wert):
    return str(Path(wert).expanduser()) if wert else ""


def _ki_url(url):
    if url and not re.match(r"^https?://[^/\s]+", url):
        raise KonfigFehler("ki_url mit http:// oder https:// angeben, z. B. http://127.0.0.1:11434/v1")
    return url.rstrip("/")


def _ki_api(api):
    api = str(api).strip().lower()
    if api not in ("auto", "openai", "anthropic"):
        raise KonfigFehler("ki_api muss auto, openai oder anthropic sein")
    return api


def _bausteine(roh, allgemein):
    aus = dict(BAUSTEINE)
    if "ocr" in allgemein:  # auch unter [allgemein] erlaubt
        aus["ocr"] = allgemein["ocr"]
    for name, wert in roh.items():
        if name in BAUSTEINE:  # Unbekanntes meldet schluessel_pruefen als Hinweis
            aus[name] = wert
    for name, wert in aus.items():
        if not isinstance(wert, bool):
            raise KonfigFehler(f"[bausteine]: {name} = true oder false")
    return aus


# Bekannte Einstellungen je Abschnitt (für Hinweise auf Tippfehler und falsch platzierte Zeilen)
ALLGEMEIN = ("max_datei_mb", "max_zeichen", "max_zeichen_tabelle", "abschnitt_zeichen", "profil_gewicht",
             "pruefen_minuten", "text_endungen", "ausschluss_endungen", "ausschluss_muster", "reranker_ordner",
             "synonyme", "teilwoerter", "ocr", "ki_url", "ki_modell", "ki_schluessel_datei", "ki_schluessel_variable",
             "ki_api", "ki_parameter", "ki_begriffe", "ki_anfragen_online", "suchprotokoll", "nachfuehren",
             "synchronisierte_ordner", "synchron_bestaetigt", "bedeutung_ordner", "bedeutung_url", "bedeutung_modell",
             "bedeutung_schluessel_variable", "bedeutung_bestaetigt", "bedeutung_frage_praefix", "bedeutung_kapitel",
             "bedeutung_url_stufen", "bedeutung_url_beide", "bedeutung_url_schwach_unter", "bedeutung_url_zeitlimit",
             "reranker_ki_stufen", "reranker_ki_modell", "reranker_ki_kandidaten", "reranker_ki_zeichen",
             "reranker_ki_zeitlimit", "reranker_ki_schwach_unter", "stufe", "nachsortierung", "locker_unter")
SAMMLUNG = ("name", "art", "pfade", "klasse", "klassen", "ausschluss_ordner", "ausschluss_muster", "aktenverzeichnis",
            "korrekturen", "url", "token_datei", "ordner", "abschnitt_zeichen", "ki", "ki_erlaubt", "ki_bestaetigt",
            "fragenbruecke", "fragenbruecke_gewicht", "fragenbruecke_bedeutung", "nachsortierung", "profil",
            "profil_gewicht", "profil_begriffe")
SERVER = ("adresse", "hosts", "web_port", "mcp_port")
ABSCHNITTE = {"allgemein": ALLGEMEIN, "bausteine": tuple(BAUSTEINE), "server": SERVER, "nummern": ("muster",),
              "sammlung": SAMMLUNG}
_NAMEN = {"allgemein": "[allgemein]", "bausteine": "[bausteine]", "server": "[server]", "nummern": "[nummern]",
          "sammlung": "[[sammlung]]"}


def _vorschlag(schluessel, hier):
    """Wo gehört der Schlüssel hin? -> „[allgemein] max_zeichen“ oder ähnlicher Name, sonst ""."""
    passend = [a for a, namen in ABSCHNITTE.items() if schluessel in namen and a != hier]
    if passend:
        return f"{_NAMEN[passend[0]]} {schluessel}"
    kandidaten = {f"{_NAMEN[a]} {n}": n for a, namen in ABSCHNITTE.items() for n in namen}
    nahe = difflib.get_close_matches(schluessel, list(kandidaten.values()), n=1, cutoff=0.75)
    if not nahe:
        return ""
    eigene = ABSCHNITTE.get(hier, ())
    abschnitt = hier if nahe[0] in eigene else next(a for a, namen in ABSCHNITTE.items() if nahe[0] in namen)
    return f"{_NAMEN[abschnitt]} {nahe[0]}"


def _hinweis(schluessel, wo, hier):
    vorschlag = _vorschlag(schluessel, hier)
    bekannt = any(schluessel in namen for namen in ABSCHNITTE.values())
    text = f"Einstellung „{schluessel}“ {wo} " + ("steht an der falschen Stelle und wird nicht verwendet."
                                                   if bekannt else "ist unbekannt und wird nicht verwendet.")
    return text + (f" Meinten Sie {vorschlag}?" if vorschlag else "")


def schluessel_pruefen(roh):
    """Hinweise auf unbekannte oder falsch platzierte Einstellungen (keine Sperre: sie werden nur nicht verwendet)."""
    aus = [_hinweis(schluessel, "als eigener Abschnitt" if isinstance(wert, dict) else "vor dem ersten Abschnitt", "")
           for schluessel, wert in roh.items() if schluessel not in ABSCHNITTE]
    for abschnitt in ("allgemein", "bausteine", "server", "nummern"):
        inhalt = roh.get(abschnitt)
        aus += [_hinweis(schluessel, f"unter {_NAMEN[abschnitt]}", abschnitt)
                for schluessel in (inhalt if isinstance(inhalt, dict) else ())
                if schluessel not in ABSCHNITTE[abschnitt]]
    for nr, sammlung in enumerate(roh.get("sammlung", []), 1):
        aus += [_hinweis(schluessel, f"in der Sammlung {sammlung.get('name') or nr}", "sammlung")
                for schluessel in sammlung if schluessel not in SAMMLUNG]
    return aus


def _profil_hinweise(sammlungen):
    """Einstellungen, die wegen profil = false nicht wirken."""
    return [f"Sammlung {s.name}: profil = false, profil_begriffe wird nicht verwendet."
            for s in sammlungen if s.profil is False and s.profil_begriffe]


def aus_text(text, ordner, quelle="", umgebung=None):
    try:
        roh = tomllib.loads(text)
    except tomllib.TOMLDecodeError as fehler:
        raise KonfigFehler(f"{quelle or 'Konfiguration'}: {fehler}. Windows-Pfade mit / schreiben "
                           "(\"C:/Ordner\") oder in einfache Anführungszeichen setzen ('C:\\Ordner').") from fehler
    allgemein = roh.get("allgemein", {})
    muster = [str(m).lower() for m in allgemein.get("ausschluss_muster", [])]
    sammlungen = [_sammlung(s, i, muster) for i, s in enumerate(roh.get("sammlung", []), 1)]
    if len({s.name for s in sammlungen}) != len(sammlungen):
        raise KonfigFehler("Sammlungsnamen doppelt")
    bausteine = _bausteine(roh.get("bausteine", {}), allgemein)
    netz = roh.get("server", {})

    def endungen(schluessel, vorgabe):
        return tuple(e.lower().lstrip(".") for e in allgemein.get(schluessel, vorgabe))
    return Konfig(
        sammlungen=sammlungen, datenordner=ordner,
        max_datei_mb=float(allgemein.get("max_datei_mb", 64)),
        max_zeichen=max(0, int(allgemein.get("max_zeichen", 10_000_000))),
        max_zeichen_tabelle=max(0, int(allgemein.get("max_zeichen_tabelle", 1_000_000))),
        abschnitt_zeichen=max(300, int(allgemein.get("abschnitt_zeichen", 1500))),
        profil_gewicht=float(allgemein.get("profil_gewicht", 2.0)),
        pruefen_minuten=int(allgemein.get("pruefen_minuten", 10)),
        text_endungen=endungen("text_endungen", TEXT_ENDUNGEN),
        ausschluss_endungen=endungen("ausschluss_endungen", AUSSCHLUSS_ENDUNGEN),
        nummernmuster=dict(roh.get("nummern", {}).get("muster", {})),
        reranker_ordner=_pfad(allgemein.get("reranker_ordner")),
        nachsortierung=_nachsortierung(allgemein.get("nachsortierung"), "[allgemein]",
                                       NACHSORTIERUNG_VORGABE) or NACHSORTIERUNG_VORGABE,
        locker_unter=max(0, int(allgemein.get("locker_unter", 0))),
        synonyme=_pfad(allgemein.get("synonyme")),
        teilwoerter=_pfad(allgemein.get("teilwoerter")),
        ocr=bausteine["ocr"], bausteine=bausteine,
        adresse=str(netz.get("adresse", "127.0.0.1")).strip() or "127.0.0.1",
        hosts=tuple(str(h).strip() for h in netz.get("hosts", []) if str(h).strip()),
        web_port=int(netz.get("web_port", 8765)), mcp_port=int(netz.get("mcp_port", 8766)),
        ki_url=_ki_url(allgemein.get("ki_url", "")) if bausteine["ki"] else "", ki_modell=str(allgemein.get("ki_modell", "")),
        ki_schluessel_datei=_pfad(allgemein.get("ki_schluessel_datei")),
        ki_schluessel_variable=str(allgemein.get("ki_schluessel_variable") or "DOKUMENTENSUCHE_KI_SCHLUESSEL"),
        ki_api=_ki_api(allgemein.get("ki_api", "auto")),
        ki_parameter=dict(allgemein.get("ki_parameter", {})),
        ki_begriffe=bool(allgemein.get("ki_begriffe", True)),
        ki_anfragen_online=bool(allgemein.get("ki_anfragen_online", False)),
        suchprotokoll=bool(allgemein.get("suchprotokoll", False)),
        nachfuehren=bool(allgemein.get("nachfuehren", True)),
        synchronisiert=synchronisierte_ordner(umgebung, allgemein.get("synchronisierte_ordner", [])),
        synchron_bestaetigt=bool(allgemein.get("synchron_bestaetigt", False)),
        bedeutung_ordner=_pfad(allgemein.get("bedeutung_ordner")),
        bedeutung_url=_ki_url(allgemein.get("bedeutung_url", "")),
        bedeutung_modell=str(allgemein.get("bedeutung_modell", "")),
        bedeutung_schluessel_variable=str(allgemein.get("bedeutung_schluessel_variable")
                                          or "DOKUMENTENSUCHE_BEDEUTUNG_SCHLUESSEL"),
        bedeutung_bestaetigt=bool(allgemein.get("bedeutung_bestaetigt", False)),
        bedeutung_frage_praefix=str(allgemein.get("bedeutung_frage_praefix", "")),
        bedeutung_kapitel=bool(allgemein.get("bedeutung_kapitel", False)),
        bedeutung_url_stufen=_stufen(allgemein.get("bedeutung_url_stufen", ["akku", "laptop", "pc", "max"]),
                                     "bedeutung_url_stufen"),
        bedeutung_url_beide=bool(allgemein.get("bedeutung_url_beide", False)),
        bedeutung_url_schwach_unter=float(allgemein.get("bedeutung_url_schwach_unter", float("-inf"))),
        bedeutung_url_zeitlimit=max(0.5, float(allgemein.get("bedeutung_url_zeitlimit", 10))),
        reranker_ki_stufen=_stufen(allgemein.get("reranker_ki_stufen", []), "reranker_ki_stufen"),
        reranker_ki_modell=str(allgemein.get("reranker_ki_modell", "")),
        reranker_ki_kandidaten=min(50, max(2, int(allgemein.get("reranker_ki_kandidaten", 20)))),
        reranker_ki_zeichen=min(4000, max(100, int(allgemein.get("reranker_ki_zeichen", 1600)))),
        reranker_ki_zeitlimit=max(1.0, float(allgemein.get("reranker_ki_zeitlimit", 30))),
        reranker_ki_schwach_unter=min(3, max(0, int(allgemein.get("reranker_ki_schwach_unter", 1)))),
        stufe=_stufe(allgemein.get("stufe", "")),
        hinweise=schluessel_pruefen(roh) + _profil_hinweise(sammlungen),
        quelle=quelle)


def _stufen(werte, schluessel):
    """Liste von Stufen (auch sparsam/stark) -> Tupel der Stufennamen."""
    from .leistung import stufe_von
    if isinstance(werte, str):
        werte = [werte]
    aus = []
    for wert in werte:
        name = stufe_von(str(wert))
        if name is None:
            raise KonfigFehler(f"[allgemein] {schluessel}: nur akku, laptop, pc, max, nicht {wert!r}")
        aus.append(name)
    return tuple(dict.fromkeys(aus))


def _stufe(wert):
    from .leistung import ALT, STUFEN  # leistung braucht nur die Standardbibliothek
    wert = str(wert or "").strip().lower()
    if wert in ("", "auto"):
        return ""
    if wert not in STUFEN and wert not in ALT:
        raise KonfigFehler(f"[allgemein] stufe: auto, {', '.join(STUFEN)} (oder sparsam/stark), nicht {wert!r}")
    return wert


def laden(pfad=None, umgebung=None):
    umgebung = os.environ if umgebung is None else umgebung
    ordner = datenordner(umgebung)
    pfad = Path(pfad or umgebung.get("DOKUMENTENSUCHE_KONFIG") or ordner / "dokumentensuche.toml").expanduser()
    if not pfad.exists():
        raise KonfigFehler(f"Konfiguration fehlt: {pfad} (Vorlage: dokumentensuche.beispiel.toml)")
    return aus_text(pfad.read_text(encoding="utf-8"), ordner, str(pfad), umgebung)
