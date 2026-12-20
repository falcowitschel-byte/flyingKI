# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Aufbau und Nachführung des Index. Nur Geändertes wird neu gelesen (Größe, Änderungszeit, Prüfsumme).

Ablage im Datenordner: aktuell (Name des gültigen Stands), stand-N/index (Tantivy), stand-N/zustand.sqlite.
Ein Neubau entsteht in einem neuen stand-N und wird erst am Ende umgeschaltet; Suchen laufen bis dahin auf dem
alten Stand weiter. Die Nachführung schreibt in den gültigen Stand (Tantivy-Commit ist atomar).
"""
import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import replace
from pathlib import Path, PurePosixPath

from . import index as idx
from . import bedeutung, fragenbruecke, ki, leistung, metadaten, profil, text, zerlegung
from .nummern import finden, muster_mit
from .profil import Aktenverzeichnis
from .quellen import NormenAdapter, quelle_fuer
from .verknuepfung import verknuepfen, verweise_finden
from .zustand import DATEINAME as ZUSTAND_DATEI, Zustand

FESTSCHREIBEN_ALLE = 400  # Dokumente
FESTSCHREIBEN_SEKUNDEN = 120


class Belegt(RuntimeError):
    """Ein anderer Aufbau läuft."""


def _lebt(pid):
    """Läuft der Prozess noch? Unter Windows nie os.kill(pid, 0): Signal 0 ist dort Strg+C an die Prozessgruppe."""
    if os.name == "nt":  # pragma: no cover - nur Windows (Logik in _lebt_windows getestet)
        return _lebt_windows(pid, *_kernel32())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - fremder Prozess
        return True
    except OSError:  # pragma: no cover - unbekannter Fehler: lieber belegt
        return True
    return True


ZUGRIFF_VERWEIGERT, NOCH_AKTIV, NUR_ABFRAGEN = 5, 259, 0x1000  # Windows: ERROR_ACCESS_DENIED, STILL_ACTIVE, Rechte


def _kernel32():  # pragma: no cover - nur Windows
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetExitCodeProcess.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k, ctypes.get_last_error


def _lebt_windows(pid, kernel32, letzter_fehler):
    """OpenProcess + GetExitCodeProcess: läuft, solange der Rückgabewert STILL_ACTIVE ist."""
    import ctypes
    if not 0 < pid <= 0xFFFFFFFF:
        return False
    griff = kernel32.OpenProcess(NUR_ABFRAGEN, False, pid)
    if not griff:
        return letzter_fehler() == ZUGRIFF_VERWEIGERT  # Prozess eines anderen Benutzers läuft
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(griff, ctypes.byref(code)):
            return True
        return code.value == NOCH_AKTIV
    finally:
        kernel32.CloseHandle(griff)


class Sperre:
    def __init__(self, ordner):
        self.datei = Path(ordner) / "aufbau.sperre"

    def __enter__(self):
        if self.datei.exists():
            inhalt = self.datei.read_text().strip()
            if inhalt.isdigit() and _lebt(int(inhalt)) and int(inhalt) != os.getpid():
                raise Belegt(f"Aufbau läuft bereits (Prozess {inhalt})")
        self.datei.write_text(str(os.getpid()))
        return self

    def __exit__(self, *_):
        self.datei.unlink(missing_ok=True)


# ---------------------------------------------------------------- Stände

def aktueller_stand(datenordner):
    zeiger = Path(datenordner) / "aktuell"
    if not zeiger.exists():
        return None
    ordner = Path(datenordner) / zeiger.read_text().strip()
    return ordner if (ordner / "index" / "meta.json").exists() and (ordner / ZUSTAND_DATEI).exists() else None


def _neuer_stand(datenordner):
    nummern = [int(m.group(1)) for p in Path(datenordner).glob("stand-*") if (m := re.match(r"stand-(\d+)$", p.name))]
    ordner = Path(datenordner) / f"stand-{max(nummern, default=0) + 1}"
    ordner.mkdir(mode=0o700, parents=True)  # Inhalte nur für den Eigentümer
    return ordner


def _umschalten(datenordner, ordner):
    zeiger = Path(datenordner) / "aktuell"
    neu = zeiger.with_suffix(".neu")
    neu.write_text(ordner.name)
    os.replace(neu, zeiger)
    aufraeumen(datenordner)


def aufraeumen(datenordner):
    """Alte Stände löschen (unter Windows evtl. noch geöffnet: dann beim nächsten Mal)."""
    gueltig = aktueller_stand(datenordner)
    for alt in Path(datenordner).glob("stand-*"):
        if gueltig is None or alt.resolve() != gueltig.resolve():
            shutil.rmtree(alt, ignore_errors=True)


# ---------------------------------------------------------------- Verarbeitung eines Dokuments

class Verarbeiter:
    def __init__(self, konfig, sammlung):
        self.konfig, self.sammlung = konfig, sammlung
        self.muster = muster_mit(konfig.nummernmuster)
        self.korrekturen = metadaten.korrekturen_laden(sammlung.korrekturen)
        self.akten = None
        if sammlung.aktenverzeichnis and Path(sammlung.aktenverzeichnis["datei"]).exists():
            a = sammlung.aktenverzeichnis
            self.akten = Aktenverzeichnis(a["datei"], sammlung.pfade[0] if sammlung.pfade else "",
                                          a["ordner_spalte"], a["nummer_spalte"], a["felder"], a["trennzeichen"])
        # Begriffe im Profil: eigene Datei der Sammlung (ab 0.2.10, nach relativem Pfad) oder, ohne eigene
        # Profil-Einstellung, wie bis 0.2.9 <Datenordner>/ki/begriffe.jsonl (nach Dokumentschlüssel)
        self.ki, self.begriffe = {}, None
        if sammlung.eigenes_profil():
            if sammlung.profil and sammlung.profil_begriffe:
                self.begriffe = profil.begriffe_laden(sammlung.profil_begriffe)
        elif konfig.ki_begriffe:
            self.ki = profil.ki_begriffe(Path(konfig.datenordner) / "ki" / "begriffe.jsonl")
        self.bruecke = None
        if konfig.an("fragenbruecke") and sammlung.fragenbruecke:
            self.bruecke = fragenbruecke.laden(sammlung.fragenbruecke)
        self.ocr = None
        if konfig.ocr:
            from . import ocr
            self.ocr = ocr
        self.ocr_faeden = 1

    def inhalt(self, eintrag, quelle):
        if self.sammlung.art == "paperless":
            return quelle.lesen(eintrag)
        grenze = text.grenze_fuer(eintrag.endung, self.konfig.max_zeichen, self.konfig.max_zeichen_tabelle)
        if eintrag.endung not in self.konfig.text_endungen or eintrag.groesse > self.konfig.max_datei_mb * 2**20:
            inhalt = text.Inhalt()
        else:
            inhalt = text.lesen(eintrag.pfad, eintrag.endung, grenze)
        if self.ocr and eintrag.groesse <= self.konfig.max_datei_mb * 2**20:
            inhalt = self.ocr.lesen(eintrag.pfad, eintrag.endung, grenze, inhalt, self.ocr_faeden) or inhalt
        return inhalt

    def grenze_text(self, endung):
        """Für Warnungen: welche Einstellung hat gegriffen?"""
        if endung in text.TABELLEN and self.konfig.max_zeichen_tabelle and (
                not self.konfig.max_zeichen or self.konfig.max_zeichen_tabelle < self.konfig.max_zeichen):
            return f"max_zeichen_tabelle = {self.konfig.max_zeichen_tabelle}"
        return f"max_zeichen = {self.konfig.max_zeichen}"

    def dokument(self, nr, eintrag, inhalt):
        """-> (meta, abschnitte für den Index, nummern, verweise)"""
        rel = eintrag.rel
        akte = self.akten.fuer(rel) if self.akten else None
        werte = akte["werte"] if akte else None
        teile = text.abschnitte(inhalt.seiten, self.sammlung.abschnitt_zeichen or self.konfig.abschnitt_zeichen) \
            or [(0, "")]  # ohne Text: über Name, Ordner und Profil findbar
        erste = next((t for _, t in inhalt.seiten if t), "")
        volltext = "\n".join(t for _, t in inhalt.seiten)
        kopfzeilen = "\n".join(t[:120] for _, t in inhalt.seiten[1:5])
        meta = metadaten.erkennen(rel, erste[:3000], volltext[:20000], akte is not None, kopfzeilen,
                                  normen=self.konfig.an("normen"))
        meta = metadaten.korrigieren(rel, meta, self.korrekturen)
        titel = self._titel(meta, inhalt, rel)
        if inhalt.absender and not meta.get("kern") and inhalt.titel.strip():
            meta["bezeichnung"] = titel  # E-Mail: in Listen der Betreff statt der Dateinummer
        datum = inhalt.datum or text.datum_aus_name(PurePosixPath(rel).name) or text.datum_aus_zeit(eintrag.mtime)
        nummern = self._nummern(rel, volltext, werte, meta)
        verweise = []
        if self.konfig.an("verknuepfungen"):
            eigene = (meta["kern"], meta["teil"]) if meta.get("kern") else None
            verweise = verweise_finden(volltext, eigene)
        profiltext = profil.erstellen(meta | {"titel": titel}, rel, [t for _, t in teile], inhalt.ueberschriften,
                                      werte, self._begriffe(eintrag))
        meta.update(sammlung=self.sammlung.name, pfad=eintrag.pfad, rel=rel, groesse=eintrag.groesse,
                    mtime=eintrag.mtime, endung=eintrag.endung, klasse=self.sammlung.klasse_fuer(rel), titel=titel,
                    datum=datum, seiten=max((s for s, _ in inhalt.seiten), default=0), abschnitte=len(teile),
                    akte=werte, fehler=inhalt.fehler, gekuerzt=inhalt.gekuerzt, absender=inhalt.absender)
        bezeichnung, titeltext, pfadtext = self._indexfelder(meta, rel, titel, erste, werte)
        gemeinsam = {"bezeichnung": bezeichnung, "titel": titeltext, "pfad": pfadtext, "profil": profiltext,
                     "dok": str(nr), "sammlung": self.sammlung.name, "dokumentart": meta["dokumentart"],
                     "klasse": meta["klasse"], "endung": eintrag.endung, "nummern": [n for n, _ in nummern],
                     "kern": meta.get("kern"), "teil": meta.get("teil"), "datum": datum}
        kapitel = text.kapitel([t for _, t in teile])
        bruecke = [self.bruecke.text(rel, i, t) if self.bruecke else "" for i, (_, t) in enumerate(teile)]
        abschnitte = [gemeinsam | {"text": inhalt_text, "seite": seite, "abschnitt": i, fragenbruecke.FELD: bruecke[i],
                                   "daten": {"dok": nr, "seite": seite, "abschnitt": i, "text": inhalt_text,
                                             "verzeichnis": profil.ist_verzeichnis(inhalt_text)}
                                   | ({"kapitel": kapitel[i]} if kapitel[i] else {})
                                   | ({fragenbruecke.FELD: bruecke[i]} if bruecke[i] else {})}
                      for i, (seite, inhalt_text) in enumerate(teile)]
        return meta, abschnitte, sorted(nummern), verweise

    def _begriffe(self, eintrag):
        if self.begriffe is not None:
            return self.begriffe.text(eintrag.rel)
        return self.ki.get(eintrag.schluessel, "")

    @staticmethod
    def _titel(meta, inhalt, rel):
        if meta.get("kern") and not meta.get("titel"):
            return meta["bezeichnung"]
        if inhalt.absender and inhalt.titel.strip():  # E-Mail: Betreff statt Dateiname
            return inhalt.titel.strip()[:200]
        return (meta.get("titel") or (inhalt.titel if text.titel_brauchbar(inhalt.titel) else "")
                or PurePosixPath(rel).stem.replace("_", " "))

    def _nummern(self, rel, volltext, werte, meta):
        nummern = finden(" ".join([rel.replace("_", " "), volltext]), self.muster)
        if werte:
            nummern |= finden(" ".join(werte.values()), self.muster)
        if meta.get("kern"):
            nummern.add((meta["bezeichnung"], "Norm"))
        return nummern

    def _indexfelder(self, meta, rel, titel, erste, werte):
        """-> (bezeichnung, titeltext, pfadtext) für die Felder des Index"""
        pfad = PurePosixPath(rel)
        name = pfad.stem.replace("_", " ")
        if werte:
            bezeichnung = werte.get(self.akten.nummer_spalte, "")
        else:
            bezeichnung = meta.get("bezeichnung") if meta.get("kern") or meta.get("kurzname") else ""
        pfadtext = (str(pfad.parent).replace("_", " ") + " " + name).strip(". ")
        if meta["dokumentart"] in metadaten.NORM_ARTEN:  # wie Normensuche: Ordner, Dateiname, Deckblatt
            titeltext = f"{pfad.parent.name} {name} {erste[:500]}".replace("_", " ")
        else:
            titeltext = f"{titel} {name}" if titel != name else name
        return bezeichnung, titeltext, pfadtext

    def akten_eintraege(self):
        """Ein Eintrag je Akte (Ordner) aus dem Aktenverzeichnis: findbar über Nummer, Objekt, Kunde, Leistung."""
        if not self.akten:
            return []
        wurzel = Path(self.sammlung.pfade[0])
        aus = []
        for z in self.akten.zeilen:
            nummer = z["werte"].get(self.akten.nummer_spalte) or z["ordner"]
            aus.append((f"{self.sammlung.name}:akte:{nummer}", z, str(wurzel / z["ordner"])))
        return aus

    def akte_dokument(self, nr, zeile, pfad):
        klartext = self.akten.klartext(zeile)
        rel = zeile["ordner"] + "/"
        nummer = zeile["werte"].get(self.akten.nummer_spalte, "")
        nummern = finden(klartext + " " + rel.replace("_", " "), self.muster)
        name = PurePosixPath(zeile["ordner"]).name.replace("_", " ")
        meta = {"dokumentart": "Akte", "bezeichnung": nummer, "nummer": nummer, "kern": "", "teil": "", "zusatz": "",
                "ausgabe": "", "ausgabe_quelle": "", "kurzname": "", "sammlung": self.sammlung.name, "pfad": pfad,
                "rel": rel, "groesse": len(klartext), "mtime": 0, "endung": "akte",
                "klasse": self.sammlung.klasse_fuer(rel), "titel": klartext[:200], "datum": 0, "seiten": 0,
                "abschnitte": 1, "akte": zeile["werte"], "fehler": ""}
        profiltext = profil.erstellen(meta, rel + "akte", [], (), zeile["werte"])
        abschnitt = {"text": klartext, "bezeichnung": nummer, "titel": klartext, "pfad": rel.replace("/", " / ")
                     .replace("_", " ") + " " + name, "profil": profiltext, "dok": str(nr),
                     "sammlung": self.sammlung.name, "dokumentart": "Akte", "klasse": meta["klasse"], "endung": "akte",
                     "nummern": [n for n, _ in nummern], "datum": 0, "seite": 0, "abschnitt": 0,
                     "daten": {"dok": nr, "seite": 0, "abschnitt": 0, "text": klartext, "verzeichnis": False}}
        register = [{"nummer": n, "art": a, "klartext": klartext if a == "BV" or n == nummer else "", "pfad": pfad}
                    for n, a in nummern]
        return meta, [abschnitt], sorted(nummern), register


# ---------------------------------------------------------------- Aufbau

PROFIL_META = "profilbegriffe"  # Zustand: Signatur der Begriffsdatei je Sammlung


def _dateien(bekannt):
    """Dokumentnummern der Dateien einer Sammlung (ohne die Einträge je Akte)."""
    return {werte[0] for schluessel, werte in bekannt.items() if ":akte:" not in schluessel}


class Aufbau:
    def __init__(self, konfig, melden=None, modus=None):
        self.konfig = konfig
        self.melden = melden or (lambda _text: None)
        leistung.einstellen(konfig)
        zerlegung.einstellen(konfig.teilwoerter)
        self.modus = modus or leistung.modus()
        self.zahlen = {"neu": 0, "geaendert": 0, "unveraendert": 0, "entfernt": 0, "fehler": 0, "abschnitte": 0,
                       "gekuerzt": 0}
        self.gekuerzt = []  # [(rel, wo)] für die Zusammenfassung
        self.nachlesen = set()  # Dokumente, die wegen höherer Zeichengrenze neu gelesen werden

    def ausfuehren(self, neu=False, nur=None, zusammenlegen=False):
        """Aufbauen oder nachführen. zusammenlegen: Index auch unter der Schwelle neu schreiben, sobald er ersetzte
        Einträge enthält (sonst ab index.ZUSAMMENLEGEN_AB und ZUSAMMENLEGEN_ANTEIL)."""
        ordner = Path(self.konfig.datenordner)
        t0 = time.monotonic()
        with Sperre(ordner):
            stand = aktueller_stand(ordner)
            umschalten = neu or stand is None
            if not umschalten:
                z = Zustand(stand / ZUSTAND_DATEI)
                if z.meta("schema") != idx.SCHEMA_VERSION:
                    umschalten = True
                z.schliessen()
            if not umschalten and self._bruecke_braucht_neubau(stand):
                self.melden("Fragenbrücke: der Index stammt aus einer Version ohne dieses Feld und wird neu gebaut")
                umschalten = True
            if umschalten:
                stand = _neuer_stand(ordner)
            self._drosseln()
            zustand = Zustand(stand / ZUSTAND_DATEI)
            self._grenzen_pruefen(zustand)
            aufbau = self.modus["aufbau"]
            schreiber = idx.Schreiber(stand / "index", aufbau["faeden"], aufbau["heap_mb"])
            try:
                for sammlung in self.konfig.sammlungen:
                    if nur and sammlung.name not in nur:
                        continue
                    self._sammlung(sammlung, zustand, schreiber)
                schreiber.festschreiben()
                self._zusammenlegen(schreiber, zustand, zusammenlegen)
                schreiber.schliessen()
                zustand.meta_setzen("schema", idx.SCHEMA_VERSION)
                zustand.festschreiben()
                self.melden("Verknüpfungen und Register …")
                verknuepfen(zustand, verweise=self.konfig.an("verknuepfungen"),
                            register=self.konfig.an("vervollstaendigung"))
                zustand.meta_setzen("grenzen", self._grenzen())
                self._bedeutung(stand, zustand)
                zustand.meta_setzen("letzter_aufbau", time.time())
                zustand.meta_setzen("pruefung", {"zeit": time.time(), "ausstehend": 0, "neu": 0, "geaendert": 0,
                                                 "entfernt": 0})
                zustand.meta_setzen("letzter_lauf", self.zahlen | {
                    "zeit": time.time(), "sekunden": round(time.monotonic() - t0, 1), "neu_gebaut": umschalten,
                    "sammlungen": sorted(nur) if nur else [s.name for s in self.konfig.sammlungen]})
                zustand.festschreiben()
            finally:
                zustand.schliessen()
            if umschalten:
                _umschalten(ordner, stand)
        self.zahlen["sekunden"] = round(time.monotonic() - t0, 1)
        return self.zahlen

    def _zusammenlegen(self, schreiber, zustand, erzwingen=False):
        """Nach vielen Ersetzungen den Index aus Zustand und gespeicherten Abschnitten neu schreiben (ohne Dateien zu
        lesen), damit ersetzte Einträge nicht mehr in der Wortstatistik zählen. Selten: erst ab ZUSAMMENLEGEN_AB
        gelöschten Einträgen und ZUSAMMENLEGEN_ANTEIL; ein normaler Nachführlauf liest nur meta.json."""
        gesamt, geloescht = schreiber.eintraege()
        if not geloescht or not (erzwingen or idx.zusammenlegen_noetig(gesamt, geloescht)):
            return
        offen = zustand.ohne_felder()
        if offen:
            self.zahlen["zusammenlegen"] = {"geloescht": geloescht, "eintraege": gesamt, "ohne_felder": offen}
            self.melden(f"Index: {geloescht} von {gesamt} Einträgen ersetzt. Zusammenlegen erst nach einem "
                        f"vollständigen Neuaufbau (`dokumentensuche aufbauen --neu`): {offen} Dokumente stammen aus "
                        "einer Version vor 0.2.11")
            return
        self.melden(f"Index zusammenlegen: {geloescht} von {gesamt} Einträgen ersetzt …")
        t0 = time.monotonic()
        geschrieben = schreiber.neu_schreiben(zustand.felder)
        self.zahlen["zusammenlegen"] = {"geloescht": geloescht, "eintraege": gesamt, "geschrieben": geschrieben,
                                        "sekunden": round(time.monotonic() - t0, 1)}
        if geschrieben is None:
            self.melden("Index zusammenlegen: Felder eines Dokuments fehlen, Index unverändert")

    def _bruecke_braucht_neubau(self, stand):
        """Eine Sammlung hat eine Fragenbrücke, der vorhandene Index (bis 0.1.1) aber kein Feld dafür?"""
        if not any(fragenbruecke.signatur(self.konfig, s) for s in self.konfig.sammlungen):
            return False
        return not idx.hat_feld(idx.oeffnen(stand / "index").schema, fragenbruecke.FELD)

    def _bruecke_pruefen(self, sammlung, zustand, bekannt):
        """Neue, geänderte oder entfernte Fragenbrücke: alle Dokumente der Sammlung neu lesen.
        -> Signatur, die nach dem Lesen der Sammlung gespeichert wird."""
        neu = fragenbruecke.signatur(self.konfig, sammlung)
        if neu != (zustand.meta("fragenbruecken") or {}).get(sammlung.name):
            dateien = _dateien(bekannt)
            self.nachlesen |= dateien
            if dateien:
                self.melden(f"{sammlung.name}: Fragenbrücke geändert, {len(dateien)} Dateien werden neu gelesen")
        return neu

    def _profil_pruefen(self, sammlung, zustand, bekannt):
        """Neue, geänderte oder entfernte Begriffsdatei des Profils: alle Dokumente der Sammlung neu lesen (wie bei der
        Fragenbrücke). -> (Signatur zum Speichern, Sammlung wird ganz neu gelesen)"""
        neu = profil.signatur(sammlung)
        if neu == (zustand.meta(PROFIL_META) or {}).get(sammlung.name):
            return neu, False
        dateien = _dateien(bekannt)
        self.nachlesen |= dateien
        if dateien:
            self.melden(f"{sammlung.name}: Begriffe im Profil geändert, {len(dateien)} Dateien werden neu gelesen")
        return neu, True

    def _profil_melden(self, verarbeiter, ganz):
        b = verarbeiter.begriffe
        if b is None:
            return
        name = verarbeiter.sammlung.name
        self.zahlen["profil_begriffe"] = self.zahlen.get("profil_begriffe", 0) + len(b.verwendet)
        if b.fehlerhaft:
            self.melden(f"Hinweis: {name}: {b.fehlerhaft} Zeilen der Begriffsdatei sind kein gültiges JSON mit datei "
                        "und begriffe und wurden übersprungen")
        if ganz:
            ohne = b.ohne_datei()
            self.melden(f"{name}: Begriffe im Profil für {len(b.verwendet)} Dateien"
                        + (f"; {len(ohne)} Einträge ohne passende Datei, z. B. {ohne[0]}" if ohne else ""))

    @staticmethod
    def _signatur_merken(sammlung, zustand, signatur, schluessel="fragenbruecken"):
        signaturen = zustand.meta(schluessel) or {}
        if signatur is None:
            signaturen.pop(sammlung.name, None)
        else:
            signaturen[sammlung.name] = signatur
        zustand.meta_setzen(schluessel, signaturen)

    def _bruecke_melden(self, verarbeiter):
        b = verarbeiter.bruecke
        if b is None:
            return
        self.zahlen["fragenbruecke"] = self.zahlen.get("fragenbruecke", 0) + b.verwendet
        name = verarbeiter.sammlung.name
        if b.veraltet:
            self.melden(f"Hinweis: {name}: {b.veraltet} Einträge der Fragenbrücke passen nicht mehr zum Abschnitt "
                        "(Prüfwert) und bleiben leer; Fragenbrücke für diese Abschnitte neu erzeugen")
        if b.fehlerhaft:
            self.melden(f"Hinweis: {name}: {b.fehlerhaft} Zeilen der Fragenbrücke sind kein gültiges JSON mit datei, "
                        "abschnitt und text und wurden übersprungen")

    def _bedeutung(self, stand, zustand):
        """Vektoren der Bedeutungssuche nachführen: lokales Modell (bedeutung/) und Endpunkt (bedeutung-netz/),
        je nachdem, was eingestellt ist. Fällt der Endpunkt aus, bleiben die lokalen Vektoren nutzbar."""
        if not self.konfig.an("bedeutung"):
            return
        aufbau = self.modus["aufbau"]
        dokumente = {d["nr"]: d for d in zustand.dokumente()}
        quellen = []
        try:
            quellen.append((bedeutung.lokal_modell(self.konfig, aufbau["faeden"]), bedeutung.ORDNER, "bedeutung"))
            quellen.append((bedeutung.netz_modell(self.konfig), bedeutung.ORDNER_NETZ, "bedeutung_netz"))
        except (bedeutung.BedeutungFehler, OSError, ValueError, RuntimeError) as fehler:
            self.melden(f"Bedeutungssuche nicht verfügbar: {fehler}")
        url = self.konfig.bedeutung_url
        for rechner, ordner, schluessel in quellen:
            if rechner is None:
                continue
            if ordner == bedeutung.ORDNER_NETZ and not ki.lokal(url) and not self.konfig.bedeutung_bestaetigt:
                self.melden(f"Hinweis: Für die Bedeutungssuche gehen Textabschnitte an {ki.anbieter(url)}; die "
                            "Daten verlassen diesen Rechner. bedeutung_bestaetigt = true blendet diesen Hinweis aus.")
            self.melden(f"Bedeutungssuche: Abschnitte einbetten ({rechner.name}) …")
            try:
                self.zahlen[schluessel] = bedeutung.aktualisieren(
                    stand, idx.Index(stand / "index"), dokumente, rechner, self.melden,
                    kopf=bedeutung.KOPF_KAPITEL if self.konfig.bedeutung_kapitel else True,
                    paket=16 if aufbau["faeden"] > 1 or ordner == bedeutung.ORDNER_NETZ else 4, ordner=ordner,
                    bruecke=self._bruecke_bedeutung())
            except (bedeutung.BedeutungFehler, OSError, ValueError, RuntimeError) as fehler:
                self.melden(f"Bedeutungssuche: Einbetten mit {rechner.name} abgebrochen ({fehler}); "
                            "beim nächsten Aufbau erneut")

    def _bruecke_bedeutung(self):
        """Sammlungen, deren Fragenbrücke in die Bedeutungs-Einbettung geht."""
        return frozenset(s.name for s in self.konfig.sammlungen
                         if fragenbruecke.signatur(self.konfig, s) and s.fragenbruecke_bedeutung)

    def _grenzen(self):
        return {"max_zeichen": self.konfig.max_zeichen, "max_zeichen_tabelle": self.konfig.max_zeichen_tabelle}

    def _grenzen_pruefen(self, zustand):
        """Höhere Zeichengrenze als beim letzten Aufbau: abgeschnittene Dateien neu lesen."""
        alt = zustand.meta("grenzen") or {"max_zeichen": 400_000, "max_zeichen_tabelle": 400_000}  # wie 0.1.0
        erhoeht = [alt_wert for k, alt_wert in alt.items()
                   if alt_wert and (not self._grenzen().get(k) or self._grenzen()[k] > alt_wert)]
        if not erhoeht or not zustand.zahlen()["dokumente"]:
            return
        for sammlung in self.konfig.sammlungen:
            self.nachlesen |= zustand.gekuerzte(sammlung.name, min(erhoeht))
        if self.nachlesen:
            self.melden(f"Zeichengrenze erhöht: {len(self.nachlesen)} möglicherweise gekürzte Dateien werden neu "
                        "gelesen")

    def _drosseln(self):
        if self.modus["modus"] != leistung.SPARSAM:
            return
        if hasattr(os, "nice"):
            try:
                os.nice(10)
            except OSError:  # pragma: no cover
                pass

    def _sammlung(self, sammlung, zustand, schreiber):
        quelle = quelle_fuer(sammlung, self.konfig)
        if isinstance(quelle, NormenAdapter):
            zustand.register_extra_setzen(sammlung.name, quelle.register())
            return
        verarbeiter = self._verarbeiter(sammlung)
        verarbeiter.ocr_faeden = self.modus["aufbau"]["faeden"]
        bekannt = zustand.bekannt(sammlung.name)
        signatur = self._bruecke_pruefen(verarbeiter.sammlung, zustand, bekannt)
        profil_signatur, profil_neu = self._profil_pruefen(verarbeiter.sammlung, zustand, bekannt)
        gesehen = set()
        letzter, seit = time.monotonic(), 0
        pause = self.modus["aufbau"]["pause_ms"] / 1000
        for eintrag in quelle.eintraege():
            gesehen.add(eintrag.schluessel)
            if self._einlesen(eintrag, bekannt.get(eintrag.schluessel), quelle, verarbeiter, zustand, schreiber):
                seit += 1
                if pause:
                    time.sleep(pause)
            if seit >= FESTSCHREIBEN_ALLE or time.monotonic() - letzter > FESTSCHREIBEN_SEKUNDEN:
                schreiber.festschreiben()
                zustand.festschreiben()
                self.melden(f"{sammlung.name}: {self.zahlen['neu'] + self.zahlen['geaendert']} gelesen")
                letzter, seit = time.monotonic(), 0
        self._akten(verarbeiter, bekannt, gesehen, zustand, schreiber)
        for schluessel in set(bekannt) - gesehen:
            schreiber.loeschen(str(bekannt[schluessel][0]))
            zustand.entfernen(bekannt[schluessel][0])
            self.zahlen["entfernt"] += 1
        self._bruecke_melden(verarbeiter)
        self._profil_melden(verarbeiter, profil_neu)
        schreiber.festschreiben()
        self._signatur_merken(verarbeiter.sammlung, zustand, signatur)
        self._signatur_merken(verarbeiter.sammlung, zustand, profil_signatur, PROFIL_META)
        zustand.festschreiben()

    def _verarbeiter(self, sammlung):
        """Verarbeiter einer Sammlung; fehlt die Datei der Fragenbrücke oder die Begriffsdatei, ohne sie."""
        while True:
            try:
                return Verarbeiter(self.konfig, sammlung)
            except fragenbruecke.BrueckeFehler as fehler:
                self.melden(f"Warnung: {fehler}; die Sammlung {sammlung.name} wird ohne Fragenbrücke aufgebaut")
                sammlung = replace(sammlung, fragenbruecke="")
            except profil.ProfilFehler as fehler:
                self.melden(f"Warnung: {fehler}; die Sammlung {sammlung.name} wird ohne Begriffe im Profil aufgebaut")
                sammlung = replace(sammlung, profil_begriffe="")

    def _akten(self, verarbeiter, bekannt, gesehen, zustand, schreiber):
        """Ein Dokument je Akte; neu geschrieben nur, wenn sich die Zeile im Aktenverzeichnis geändert hat."""
        name, register = verarbeiter.sammlung.name, []
        for schluessel, zeile, pfad in verarbeiter.akten_eintraege():
            gesehen.add(schluessel)
            alt = bekannt.get(schluessel)
            summe = hashlib.sha256(json.dumps(zeile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            nr = alt[0] if alt else zustand.nummer_fuer(schluessel, name)
            meta, abschnitte, nummern, reg = verarbeiter.akte_dokument(nr, zeile, pfad)
            register += [r for r in reg if r["klartext"]]
            if not alt or alt[3] != summe:
                meta["pruefsumme"] = summe
                self._schreiben(nr, meta, abschnitte, nummern, [], zustand, schreiber, alt is None)
        zustand.register_extra_setzen(name, register)

    def _einlesen(self, eintrag, alt, quelle, verarbeiter, zustand, schreiber):
        if alt and alt[0] in self.nachlesen:
            alt = (alt[0], alt[1], alt[2], "")  # Prüfsumme vergessen: neu lesen
        if alt and alt[1] == eintrag.groesse and alt[2] == eintrag.mtime and alt[3]:
            self.zahlen["unveraendert"] += 1
            return False
        try:
            summe = quelle.pruefsumme(eintrag)
        except OSError as fehler:
            self.zahlen["fehler"] += 1
            return self._unlesbar(eintrag, alt, fehler, verarbeiter, zustand, schreiber)
        if alt and alt[3] == summe:
            zustand.zeit_setzen(alt[0], eintrag.groesse, eintrag.mtime)
            self.zahlen["unveraendert"] += 1
            return False
        nr = alt[0] if alt else zustand.nummer_fuer(eintrag.schluessel, verarbeiter.sammlung.name)
        inhalt = verarbeiter.inhalt(eintrag, quelle)
        if inhalt.fehler and not inhalt.zeichen():
            self.zahlen["fehler"] += 1
        meta, abschnitte, nummern, verweise = verarbeiter.dokument(nr, eintrag, inhalt)
        meta["pruefsumme"] = summe
        if inhalt.gekuerzt:
            self.zahlen["gekuerzt"] += 1
            self.gekuerzt.append((eintrag.rel, inhalt.gekuerzt))
            self.melden(f"Warnung: {verarbeiter.sammlung.name}/{eintrag.rel}: Text gekürzt {inhalt.gekuerzt} "
                        f"({verarbeiter.grenze_text(eintrag.endung)}); der Rest ist nicht durchsuchbar. Grenze "
                        "erhöhen und `dokumentensuche aufbauen` liest die Datei neu.")
        self._schreiben(nr, meta, abschnitte, nummern, verweise, zustand, schreiber, alt is None)
        text.speicher_freigeben()
        return True

    def _unlesbar(self, eintrag, alt, fehler, verarbeiter, zustand, schreiber):
        """Datei ohne Leserecht: nur über Name und Ordner findbar, mit Hinweis. Ohne Prüfsumme gespeichert, damit
        sie nicht als ausstehend zählt und beim nächsten Lauf erneut versucht wird, sobald sie lesbar ist."""
        if alt and not alt[3] and alt[1] == eintrag.groesse and alt[2] == eintrag.mtime:
            return False  # schon als unlesbar eingetragen
        nr = alt[0] if alt else zustand.nummer_fuer(eintrag.schluessel, verarbeiter.sammlung.name)
        inhalt = text.Inhalt(fehler=f"nicht lesbar: {fehler.strerror or fehler}")
        meta, abschnitte, nummern, verweise = verarbeiter.dokument(nr, eintrag, inhalt)
        meta["pruefsumme"] = ""
        self._schreiben(nr, meta, abschnitte, nummern, verweise, zustand, schreiber, alt is None)
        return True

    def _schreiben(self, nr, meta, abschnitte, nummern, verweise, zustand, schreiber, neu):
        schreiber.loeschen(str(nr))
        for a in abschnitte:
            schreiber.hinzufuegen(a)
        zustand.speichern(nr, meta, nummern, verweise, idx.felder(abschnitte[0]) if abschnitte else {})
        self.zahlen["neu" if neu else "geaendert"] += 1
        self.zahlen["abschnitte"] += len(abschnitte)


# ---------------------------------------------------------------- Prüfung ohne Lesen

def pruefen(konfig):
    """Zählt neue, geänderte und entfernte Dateien (nur Größe/Änderungszeit, ohne Lesen) und merkt sich das."""
    stand = aktueller_stand(konfig.datenordner)
    if stand is None:
        return None
    zustand = Zustand(stand / ZUSTAND_DATEI)
    try:
        neu = geaendert = entfernt = 0
        for sammlung in konfig.sammlungen:
            if sammlung.art != "ordner":
                continue
            bekannt = zustand.bekannt(sammlung.name)
            gesehen = set()
            for e in quelle_fuer(sammlung, konfig).eintraege():
                gesehen.add(e.schluessel)
                alt = bekannt.get(e.schluessel)
                if alt is None:
                    neu += 1
                elif alt[1] != e.groesse or alt[2] != e.mtime:
                    geaendert += 1
            entfernt += sum(1 for s in bekannt if s not in gesehen and ":akte:" not in s)
        ergebnis = {"zeit": time.time(), "neu": neu, "geaendert": geaendert, "entfernt": entfernt,
                    "ausstehend": neu + geaendert + entfernt}
        zustand.meta_setzen("pruefung", ergebnis)
        zustand.festschreiben()
        return ergebnis
    finally:
        zustand.schliessen()
