# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Dokumentprofil ohne KI und Aktenverzeichnis (CSV mit einer Zeile je Akte).

Das Profil hängt als eigenes Feld an jedem Abschnitt und grenzt ab, wofür ein Dokument zuständig ist.
Normprofil wie in der Normensuche (P/lokal/profil.py): Titel, Überschriften des Inhaltsverzeichnisses,
Anwendungsbereich. Akten: Nummer, Objekt, Leistung, Kunde aus dem Aktenverzeichnis und die Ordnerkette.
"""
import csv
import hashlib
import json
import re
from pathlib import Path, PurePosixPath

PUNKTE = re.compile(r"(?:\.\s?){4,}")
SEITENZAHL = re.compile(r"^\d{1,4}\s+")  # Seitenzahl des vorigen Eintrags im Inhaltsverzeichnis
NUMMER = re.compile(r"^(?:Anhang\s+[A-Z]|[A-Z]?\.?\d{1,2}(?:\.\d{1,2}){0,3})\s+")
ANWENDUNG = re.compile(r"\b1\s+Anwendungsbereich\b")
VORDERE = 15  # Inhaltsverzeichnis und Anwendungsbereich stehen vorn
PROFIL_MAX = 6000


def verzeichnis(text):
    """Überschriften aus einem Inhaltsverzeichnis: Text vor jeder Punktlinie, ohne Seiten- und Abschnittsnummer."""
    aus = []
    for teil in PUNKTE.split(text)[:-1]:
        kopf = NUMMER.sub("", SEITENZAHL.sub("", teil.strip().splitlines()[-1].strip() if teil.strip() else ""))
        if 3 <= len(kopf) <= 140:
            aus.append(kopf)
    return aus


def ist_verzeichnis(text):
    return len(PUNKTE.findall(text)) >= 3


def anwendungsbereich(text):
    """Text des Abschnitts 1 Anwendungsbereich (bis 1 500 Zeichen), nicht die Zeile im Inhaltsverzeichnis."""
    for m in ANWENDUNG.finditer(text):
        rest = text[m.end():]
        if not PUNKTE.match(rest.lstrip()):
            ende = rest.find("2 Normative")
            return rest[:ende if 0 <= ende < 1500 else 1500].strip()
    return ""


def normprofil(titel, abschnitte):
    """Wie P/lokal/profil.profil: Titel, Überschriften aus dem Inhaltsverzeichnis, Anwendungsbereich."""
    ueberschriften, bereich = [], ""
    for text in abschnitte[:VORDERE]:
        if ist_verzeichnis(text):
            ueberschriften += verzeichnis(text)
        elif not bereich:
            bereich = anwendungsbereich(text)
    teile = [titel, " ; ".join(dict.fromkeys(ueberschriften))[:4000], bereich]
    return re.sub(r"\s+", " ", " \n ".join(t for t in teile if t))


def ordnerkette(rel):
    """Ordnernamen lesbar (Unterstriche als Leerzeichen), ohne Dateiname."""
    return " / ".join(o.replace("_", " ") for o in PurePosixPath(rel).parts[:-1])


def erstellen(meta, rel, abschnitte, ueberschriften=(), akte=None, ki=""):
    """Profiltext eines Dokuments. meta aus metadaten.erkennen, abschnitte = Abschnittstexte."""
    name = PurePosixPath(rel).stem.replace("_", " ")
    kopf = [meta.get("bezeichnung") or "", meta.get("titel") or "", name, ordnerkette(rel)]
    if meta.get("kurzname"):
        kopf.append(meta["kurzname"])
    if akte:
        kopf.append(" ".join(v for v in akte.values() if v))
    if meta.get("dokumentart") in ("Norm", "Entwurf", "Beiblatt", "Berichtigung", "Änderung", "Fachbeitrag"):
        deckblatt = abschnitte[0][:600] if abschnitte else ""
        rumpf = normprofil(" ".join(k for k in kopf if k) + " " + deckblatt, abschnitte)
    else:
        rumpf = " ; ".join(dict.fromkeys(u for u in ueberschriften if u))[:2000]
        rumpf = " \n ".join(t for t in (" ".join(k for k in kopf if k), rumpf) if t)
    if ki:
        rumpf += " \n " + ki
    return re.sub(r"\s+", " ", rumpf)[:PROFIL_MAX]


# ---------------------------------------------------------------- Aktenverzeichnis

class Aktenverzeichnis:
    """CSV mit einer Zeile je Akte (z. B. Projektindex). Ordner-Spalte relativ zu einem Grundordner; die
    Zuordnung erfolgt über die Ordnernamen unterhalb des Sammlungsordners."""

    def __init__(self, datei, sammlungsordner, ordner_spalte="Ordnerpfad", nummer_spalte="", felder=(),
                 trennzeichen=";"):
        self.zeilen, self.nach_ordner = [], {}
        self.nummer_spalte = nummer_spalte
        wurzel = Path(sammlungsordner).name
        with open(datei, encoding="utf-8-sig", newline="") as f:
            leser = csv.DictReader(f, delimiter=trennzeichen)
            self.nummer_spalte = nummer_spalte or (leser.fieldnames or [""])[0]
            for zeile in leser:
                teile = [t for t in re.split(r"[\\/]", zeile.get(ordner_spalte) or "") if t]
                if wurzel in teile:
                    teile = teile[teile.index(wurzel) + 1:]
                if not teile:
                    continue
                werte = {k: (zeile.get(k) or "").strip() for k in (felder or zeile.keys()) if k != ordner_spalte}
                werte = {self.nummer_spalte: (zeile.get(self.nummer_spalte) or "").strip()} | werte
                eintrag = {"ordner": "/".join(teile), "werte": werte}
                self.zeilen.append(eintrag)
                self.nach_ordner[tuple(teile)] = eintrag

    def fuer(self, rel):
        """Zeile der Akte, in deren Ordner die Datei liegt (längster passender Ordner), sonst None."""
        teile = PurePosixPath(rel).parts[:-1]
        for n in range(len(teile), 0, -1):
            eintrag = self.nach_ordner.get(tuple(teile[:n]))
            if eintrag:
                return eintrag
        return None

    def klartext(self, eintrag):
        return " – ".join(v for v in eintrag["werte"].values() if v)


# ---------------------------------------------------------------- Begriffe im Profil

MAX_BEGRIFFE_ZEICHEN = 4000  # je Dokument; das Profil ist ohnehin auf PROFIL_MAX begrenzt
MAX_ZEILE = 256 * 1024  # längere Zeilen gelten als fehlerhaft


class ProfilFehler(ValueError):
    """Begriffsdatei des Profils fehlt oder ist unlesbar."""


class Begriffe:
    """Begriffe je Datei einer Sammlung (profil_begriffe): {relativer Pfad mit /: Text}."""

    def __init__(self, eintraege=None, summe="", fehlerhaft=0):
        self.eintraege = eintraege or {}
        self.summe = summe
        self.fehlerhaft = fehlerhaft
        self.verwendet = set()

    def text(self, rel):
        """Begriffe einer Datei als „a ; b ; c“ oder ""; merkt verwendete Einträge."""
        rel = str(rel).replace("\\", "/").strip("/")
        text = self.eintraege.get(rel, "")
        if text:
            self.verwendet.add(rel)
        return text

    def ohne_datei(self):
        """Einträge, deren Datei beim Aufbau nicht vorkam (falscher Pfad oder Datei entfernt)."""
        return sorted(set(self.eintraege) - self.verwendet)


def _begriffe_zeile(zeile):
    """Eine JSONL-Zeile -> (rel, Text) oder None, wenn sie nicht passt."""
    if len(zeile) > MAX_ZEILE:
        return None
    try:
        roh = json.loads(zeile)
        rel = str(roh["datei"]).replace("\\", "/").strip("/")
        liste = roh["begriffe"]
    except (ValueError, TypeError, KeyError):
        return None
    if not rel or not isinstance(liste, list):
        return None
    text = " ; ".join(str(b).strip() for b in liste if str(b).strip())  # Wiederholungen zählen mit
    return rel, text[:MAX_BEGRIFFE_ZEICHEN]


def begriffe_laden(pfad):
    """Begriffsdatei einer Sammlung lesen, eine Zeile je Datei: {"datei": "<relativer Pfad>", "begriffe": [...]}.
    Fehlerhafte Zeilen werden gezählt und übersprungen; doppelte Dateien: die letzte Zeile gilt."""
    try:
        roh = Path(pfad).read_bytes()
    except OSError as fehler:
        raise ProfilFehler(f"Begriffsdatei {pfad} nicht lesbar: {fehler.strerror or fehler}") from fehler
    eintraege, fehlerhaft = {}, 0
    for zeile in roh.decode("utf-8", errors="replace").splitlines():
        if not zeile.strip():
            continue
        eintrag = _begriffe_zeile(zeile)
        if eintrag is None:
            fehlerhaft += 1
        elif eintrag[1]:
            eintraege[eintrag[0]] = eintrag[1]
    return Begriffe(eintraege, hashlib.sha256(roh).hexdigest(), fehlerhaft)


def signatur(sammlung):
    """Was beim Aufbau für das Profil einer Sammlung galt: Prüfsumme der Begriffsdatei, sonst None.
    Ändert sich die Signatur, liest der Aufbau die Dokumente der Sammlung neu."""
    if not sammlung.profil or not sammlung.profil_begriffe:
        return None
    try:
        summe = hashlib.sha256(Path(sammlung.profil_begriffe).read_bytes()).hexdigest()
    except OSError:
        summe = ""
    return {"begriffe": summe}


def ki_begriffe(pfad):
    """KI-Begriffe je Dokument bis 0.2.9 (<Datenordner>/ki/begriffe.jsonl: {"dok": …, "begriffe": [...]}), nur für
    Sammlungen ohne eigene Profil-Einstellung."""
    pfad = Path(pfad)
    if not pfad.exists():
        return {}
    aus = {}
    for zeile in pfad.read_text(encoding="utf-8").splitlines():
        if zeile.strip():
            eintrag = json.loads(zeile)
            aus[eintrag["dok"]] = " ; ".join(eintrag.get("begriffe", []))
    return aus
