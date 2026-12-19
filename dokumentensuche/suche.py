# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Suchdienst für CLI, MCP und Oberfläche: suchen, vervollständigen, lesen, verknüpfung, status.

Jede Antwort trägt modus und hinweis (Leistungsmodus) sowie stand (fehlender oder veralteter Index:
„Datenbank vorbereiten …“).
"""
import json
import os
import re
import threading
import time
from pathlib import Path

from . import aufbau, bedeutung, index as idx, ki, ki_rerank, leistung, rerank, zerlegung
from .fragenbruecke import FELD as BRUECKE
from .nummern import Eintrag, Register, eigene_normnummer, finden, muster_mit, normnummern
from .quellen import NormenAdapter
from .verknuepfung import Netz
from .zustand import DATEINAME as ZUSTAND_DATEI, Zustand

JE_DOKUMENT = 3
VORAB = 40  # so viele Abschnitte sortiert der Reranker nach
KANDIDATEN_WORT = 600  # Abschnitte aus der Wortsuche; gebündelt wird über alle, damit genug Dokumente erscheinen
TEXT_MAX = 4000  # eingefügte Absätze; die Wortsuche nimmt daraus die seltensten Begriffe
UMFORMULIERUNGEN = 4  # optionale weitere Fassungen derselben Frage (Rangfusion in einem Aufruf)
RRF_K = 60
KANDIDATEN_FUSION = 100  # je Weg (Wort, Bedeutung) so viele Abschnitte in die Rangfusion
KANDIDATEN_BEDEUTUNG = 100
BEDEUTUNG_ZEILE = {"bedeutung": "über Bedeutung gefunden (ähnlicher Inhalt, andere Wörter)",
                   "beide": "auch über Bedeutung"}
GEWICHT_BEDEUTUNG = 1.0  # Gewicht der Bedeutungsliste in der Rangfusion (Wortsuche 1)
ABDECKUNG_STEIL = 1.0  # Gewicht sinkt mit dem Anteil der Suchbegriffe, die schon die Wort-Treffer enthalten
# Mit Reranker und Bedeutung: fehlt den besten Wort-Abschnitten mindestens dieser Anteil der Suchbegriffe, ordnet der
# Reranker die ungewichtete Fusion allein; sonst Mischung mit der Fusion. 0 = immer allein (0.1.1: am Prüfsatz besser
# als 0.5, Stand z-granite-rr; 0.5 war Tempo-Einstellung). Eingefügte Absätze siehe _lokal.
REIN_AB = 0.0
ABDECKUNG_TOP = 3  # so viele beste Wort-Abschnitte zählen für die Abdeckung
NACHSORTIEREN_HYBRID = 20  # Reranker über die fusionierten besten Abschnitte
SCHWACH_RERANKER = -5.3  # unter diesem Reranker-Wert gilt die beste Fundstelle als unsicher (an Fangfragen geprüft)
# Ebenso, wenn der beste Bedeutungs-Abschnitt dem Modell weniger ähnlich ist als „schwach_unter“ in bedeutung.json
# (je Modell, denn jedes Modell hat eigene Ähnlichkeitswerte)
SCHWACH_TEXT = ("Keine sichere Fundstelle: die besten Abschnitte passen nur entfernt zur Frage. "
                "Treffer prüfen oder anders fragen.")
NUR_BEDEUTUNG_TEXT = ("Kein Abschnitt enthält die Suchbegriffe; Treffer nur über ähnliche Bedeutung, "
                      "bitte prüfen.")
LESEN_ZEICHEN = 12000  # lesen ohne Seite: längere Dokumente nur Anfang und Inhaltsübersicht (ganz=True: alles)
INHALT_ZEILEN = 60  # so viele Kapitel in der Inhaltsübersicht
FILTER_FELDER = ("sammlung", "dokumentart")  # unbekannte Werte melden statt stillschweigend 0 Treffer
VERALTET_STUNDEN = 24
BEFEHL_AUFBAU = "dokumentensuche aufbauen"
BETRIEB_DATEI = "betrieb.json"  # optional, von einem Zeitplan geschrieben (letzter Lauf, übersprungen, Fehler)
NETZ_PAUSE_S = 60  # nach einem Ausfall des Bedeutungs-Endpunkts so lange gleich lokal suchen
_netz_pause = {}


def _gleiche_ausgabe(treffer, dok):
    if treffer is not None and f"D{dok}" not in treffer.setdefault("gleiche_ausgabe_auch", []):
        treffer["gleiche_ausgabe_auch"].append(f"D{dok}")


def _abschnitt_dazu(treffer, daten):
    if len(treffer["abschnitte"]) < JE_DOKUMENT:
        treffer["abschnitte"].append(daten["abschnitt"])
        if daten["seite"] and daten["seite"] not in treffer["seiten"]:
            treffer["seiten"].append(daten["seite"])


class Dienst:
    def __init__(self, konfig):
        self.konfig = konfig
        idx.fragewoerter_weglassen(konfig.an("fragewoerter"))
        leistung.einstellen(konfig)
        zerlegung.einstellen(konfig.teilwoerter)
        self._sperre = threading.RLock()
        self._je_faden = threading.local()  # Meldungen der laufenden Suche (Rückfall, KI), je Anfrage
        self._kennung = None
        self.index = self.zustand = self.netz = self.register = self.ablage = self.ablage_netz = None
        self.synonyme = self._synonyme()
        self.gewichte = {"profil": konfig.profil_gewicht}
        self.adapter = {s.name: NormenAdapter(s) for s in konfig.sammlungen if s.art == "normen"}
        self.muster = muster_mit(konfig.nummernmuster)

    @property
    def _meldungen(self):
        if not hasattr(self._je_faden, "meldungen"):
            self._je_faden.meldungen = {}
        return self._je_faden.meldungen

    @_meldungen.setter
    def _meldungen(self, wert):
        self._je_faden.meldungen = wert

    def _synonyme(self):
        """Mitgelieferte Grundliste, eigene Datei und von Hand bestätigte KI-Vorschläge (Baustein synonyme)."""
        if not self.konfig.an("synonyme"):
            return {}
        return idx.synonyme_laden(idx.VORGABE_SYNONYME, self.konfig.synonyme,
                                  gruppen=ki.bestaetigte_gruppen(self._synonymdatei()))

    def _synonymdatei(self):
        return Path(self.konfig.datenordner) / "ki" / "synonyme.toml"

    def synonymvorschlaege(self):
        return ki.synonyme_laden(self._synonymdatei())

    def synonym_entscheiden(self, nr, entscheidung):
        gruppen = ki.entscheiden(self._synonymdatei(), nr, entscheidung)
        self.synonyme = self._synonyme()
        with self._sperre:
            if self.index is not None:
                self.index.abfrage.synonyme = self.synonyme
        return gruppen

    def suchvorschlaege(self, antwort):
        return ki.suchvorschlaege(self.konfig, antwort["frage"], antwort["treffer"])

    # -- Laden
    def _kennung_lesen(self):
        stand = aufbau.aktueller_stand(self.konfig.datenordner)
        if stand is None:
            return None, None
        meta = stand / "index" / "meta.json"
        return stand, (str(stand), meta.stat().st_mtime_ns)

    def laden(self):
        """Index, Zustand, Netz und Register laden bzw. nach einem Aufbau neu laden."""
        with self._sperre:
            stand, kennung = self._kennung_lesen()
            if kennung == self._kennung:
                return self.index is not None
            if self.zustand:
                self.zustand.schliessen()
            self.index = self.zustand = self.netz = self.register = self.ablage = self.ablage_netz = None
            self._kennung = kennung
            if stand is None:
                return False
            self.index = idx.Index(stand / "index", self.synonyme, self.gewichte, self.konfig.bruecke_gewichte(),
                                   self.konfig.profil_gewichte())
            self.zustand = Zustand(stand / ZUSTAND_DATEI)
            dokumente = self.zustand.dokumente()
            verweise = self.zustand.db.execute("SELECT von, nach, art, anzahl FROM verweise").fetchall()
            self.netz = Netz(dokumente, verweise)
            self.register = self._register()
            if self.konfig.an("bedeutung") and bedeutung.verfuegbar():
                if (stand / bedeutung.ORDNER / bedeutung.INFO).exists():
                    self.ablage = bedeutung.Ablage(stand)
                if (stand / bedeutung.ORDNER_NETZ / bedeutung.INFO).exists():
                    self.ablage_netz = bedeutung.Ablage(stand, bedeutung.ORDNER_NETZ)
            return True

    def schliessen(self):
        """Datenbank des Stands schließen (Befehlszeile; der Server lädt bei neuem Stand selbst neu)."""
        with self._sperre:
            if self.zustand:
                self.zustand.schliessen()
            self.index = self.zustand = self.netz = self.register = self.ablage = self.ablage_netz = None
            self._kennung = None

    def _register(self):
        if not self.konfig.an("vervollstaendigung"):
            return Register(())
        return Register(Eintrag(z["nummer"], z["art"], z["klartext"], z["pfad"] or "", z["anzahl"] or 0,
                                z["sammlung"] or "") for z in self.zustand.db.execute("SELECT * FROM register"))

    # -- Stand
    def stand(self):
        bereit = self.laden()
        if not bereit:
            return {"bereit": False, "hinweis": f"Datenbank vorbereiten: noch kein Index, `{BEFEHL_AUFBAU}`"}
        pruefung = self.zustand.meta("pruefung") or {}
        letzter = self.zustand.meta("letzter_aufbau") or 0
        aus = {"bereit": True, "letzter_aufbau": _zeit(letzter), "letzte_pruefung": _zeit(pruefung.get("zeit"))}
        if pruefung.get("ausstehend"):
            aus["hinweis"] = (f"Datenbank vorbereiten: {pruefung['ausstehend']} neue oder geänderte Dateien, "
                              f"`{BEFEHL_AUFBAU}`")
        elif self._ki_neuer(letzter):
            aus["hinweis"] = f"Datenbank vorbereiten: neue KI-Begriffe, `{BEFEHL_AUFBAU} --neu`"
        elif time.time() - max(letzter, pruefung.get("zeit") or 0) > VERALTET_STUNDEN * 3600:
            aus["hinweis"] = f"Stand ungeprüft seit über {VERALTET_STUNDEN} h: `dokumentensuche status` prüft"
        return aus

    def _ki_neuer(self, letzter):
        """Neue KI-Begriffe in <Datenordner>/ki/begriffe.jsonl (nur für Sammlungen ohne eigene Profil-Einstellung;
        eine eigene Begriffsdatei liest der nächste Aufbau von selbst)?"""
        if not any(not s.eigenes_profil() and s.art != "normen" for s in self.konfig.sammlungen):
            return False
        datei = Path(self.konfig.datenordner) / "ki" / "begriffe.jsonl"
        return self.konfig.ki_begriffe and datei.exists() and datei.stat().st_mtime > letzter

    def _rahmen(self, inhalt, t0, modus=None):
        modus = modus or leistung.modus()
        stand = self.stand()
        return inhalt | {"modus": modus["modus"], "stufe": modus.get("stufe") or "", "hinweis": modus["hinweis"],
                         "stand": stand,
                         "dauer_ms": round((time.perf_counter() - t0) * 1000, 1)}

    # -- Suchen
    def suchen(self, text, sammlung=None, dokumentart=None, klasse=None, anzahl=10, vorausschau=True,
               genau=None, umformulierungen=None):
        t0 = time.perf_counter()
        text = (text or "").strip()
        if not text or len(text) > TEXT_MAX or not 1 <= anzahl <= 50:
            raise ValueError(f"Suchtext mit 1–{TEXT_MAX} Zeichen und 1–50 Treffer angeben")
        weitere = [u.strip()[:400] for u in (umformulierungen or []) if u and u.strip()][:UMFORMULIERUNGEN]
        self._meldungen = {}
        modus = leistung.modus()
        anzahl = max(anzahl, modus.get("anzahl_min", 0))  # Stufe max: eher mehr Treffer, damit nichts fehlt
        # KI-Nachsortierung: reranker_ki_stufen entscheidet (genau=False schaltet sie für diese Suche ab), nicht der
        # Baustein reranker und nicht die Stufenvorgabe des Cross-Encoders
        self._meldungen["ki_erlaubt"] = genau is None or bool(genau)
        genau = modus["reranker_erlaubt"] if genau is None else genau
        genau = genau and self.konfig.an("reranker")
        vorausschau = vorausschau and self.konfig.an("verknuepfungen")
        treffer, gesamt, nachsortiert, akte, schwach, filter_hinweis = [], 0, False, None, "", ""
        if self.laden():
            sammlung, dokumentart, filter_hinweis = self._filter_pruefen(sammlung, dokumentart)
            treffer, gesamt, nachsortiert, schwach = self._lokal(text, sammlung, dokumentart, klasse, anzahl,
                                                                 vorausschau, genau, modus, weitere)
            akte = self.akte(text)
        fremde = self._adapter(text, sammlung, anzahl)
        # Nummer einer Akte gefragt: eigene Treffer zuerst, Normen nur zum Auffüllen
        treffer = treffer + fremde if akte else _mischen(treffer, fremde)
        treffer = _genaue_nummer_vor(treffer, normnummern(text), _treffer_namen)
        ki.protokollieren(self.konfig, text, treffer)
        aus = self._ergebnis(text, treffer[:anzahl], gesamt, nachsortiert,
                             {"akte": akte, "schwach": "" if akte else schwach, "filter_hinweis": filter_hinweis})
        return self._rahmen(aus, t0, modus | {"hinweis": self._hinweis(modus, genau, nachsortiert)})

    def _hinweis(self, modus, genau, nachsortiert):
        """Hinweis der Antwort: Stufe, Nachsortierung und Meldungen dieser Suche (Bedeutung, KI)."""
        hinweis = modus["hinweis"]
        if genau and self._meldungen.get("nachsortierung") == "aus":
            hinweis = hinweis.replace("Nachsortierung erlaubt",
                                      "ohne Cross-Encoder (Einstellung nachsortierung der Sammlung)")
        elif genau and not nachsortiert:
            hinweis = hinweis.replace("Nachsortierung erlaubt", "ohne Nachsortierung (kein Modell installiert)")
        meldungen = self._meldungen
        return "; ".join([hinweis] + [meldungen[k] for k in ("bedeutung", "ki") if meldungen.get(k)])

    def _ergebnis(self, text, treffer, gesamt, nachsortiert, zusatz):
        """Antwort der Suche; leere Zusätze (Akte, schwach, Filterhinweis) entfallen."""
        meldungen = self._meldungen
        aus = {"treffer": treffer, "gesamt": gesamt, "nachsortiert": nachsortiert, "frage": text}
        if meldungen.get("quelle"):
            aus["bedeutung_quelle"] = meldungen["quelle"]
        if "ki_nachsortiert" in meldungen:
            aus["ki_nachsortiert"] = meldungen["ki_nachsortiert"]
        return aus | {k: v for k, v in zusatz.items() if v}

    def akte(self, text, dateien=12):
        """Akte zu einer Nummer in der Frage (BV-…): Klartext, Ordner und eine kurze Dateiliste, passende zuerst."""
        if not self.register:
            return None
        for nummer, _ in sorted(finden(text, self.muster)):
            eintrag = self.register.genau(nummer)
            ordner = eintrag.pfad if eintrag else ""
            if not ordner or not any(m.get("endung") == "akte" and m.get("pfad") == ordner
                                     for m in self.netz.dok.values()):
                continue
            # Pfade sind native Pfade: unter Windows mit \\ getrennt
            unter = (ordner + os.sep, ordner + "/")
            inhalt = _passende_zuerst([m["pfad"] for m in self.netz.dok.values() if m.get("endung") != "akte"
                                       and (m.get("pfad") or "").startswith(unter)],
                                      ordner, idx.suchterme(text.replace(nummer, " ")))
            return {"nummer": eintrag.nummer, "klartext": eintrag.klartext, "ordner": ordner,
                    "anzahl_dateien": len(inhalt), "dateien": [p[len(ordner) + 1:] for p in inhalt[:dateien]]}
        return None

    def _filter_pruefen(self, sammlung, dokumentart):
        """Unbekannte Sammlungen oder Dokumentarten weglassen und melden (sonst stillschweigend 0 Treffer).
        Groß-/Kleinschreibung egal. -> (sammlung, dokumentart, hinweis)"""
        werte, hinweise = {"sammlung": sammlung, "dokumentart": dokumentart}, []
        for feld in FILTER_FELDER:
            if werte[feld]:
                werte[feld], hinweis = self._filter_feld(feld, werte[feld])
                hinweise += [hinweis] if hinweis else []
        return werte["sammlung"], werte["dokumentart"], "; ".join(hinweise)

    def _filter_feld(self, feld, roh):
        """Ein Filterfeld prüfen -> (bekannte Werte mit Komma oder None, Hinweis oder '')."""
        liste = [w.strip() for w in roh.split(",")] if isinstance(roh, str) else [str(w) for w in roh]
        bekannt = {str(m.get(feld)).lower(): str(m.get(feld)) for m in self.netz.dok.values() if m.get(feld)}
        if feld == "sammlung":
            bekannt |= {s.name.lower(): s.name for s in self.konfig.sammlungen}
        gut = [bekannt[w.lower()] for w in liste if w and w.lower() in bekannt]
        falsch = [w for w in liste if w and w.lower() not in bekannt]
        hinweis = ""
        if falsch:
            hinweis = (f"{feld} {', '.join(repr(w) for w in falsch)} gibt es nicht"
                       + ("" if gut else ", ohne diesen Filter gesucht")
                       + f". Vorhanden: {', '.join(sorted(set(bekannt.values()))[:20]) or '–'}")
        return ",".join(gut) or None, hinweis

    def _filter(self, sammlung, dokumentart, klasse):
        filter_ = {}
        if sammlung:
            filter_["sammlung"] = [s.strip() for s in sammlung.split(",")] if isinstance(sammlung, str) else sammlung
        if dokumentart:
            filter_["dokumentart"] = [d.strip() for d in dokumentart.split(",")]
        if klasse:
            filter_["klasse"] = klasse
        return filter_

    def _nummern(self, text):
        """Nummern in der Frage, dazu die Nummer, deren Klartext die Frage genau ist."""
        nummern = sorted({n for n, _ in finden(text, self.muster)})
        exakt = self.register.genau(text) if self.register else None
        if exakt and exakt.nummer not in nummern:
            nummern.append(exakt.nummer)
        return nummern

    def _lokal(self, text, sammlung, dokumentart, klasse, anzahl, vorausschau, genau, modus, weitere=()):
        filter_ = self._filter(sammlung, dokumentart, klasse)
        wort, gesamt = self._wortsuche(text, filter_, self._nummern(text))
        listen = [wort] + [self._wortsuche(u, filter_, sorted({n for n, _ in finden(u, self.muster)}))[0]
                           for u in weitere]
        dicht, weitere_dicht, schwelle = self._bedeutungssuche(text, filter_, modus)
        art, mit_reranker, mit_ki = self._nachsortierer(filter_, genau, modus)
        abschnitte, modus, rein = self._vor_nachsortierung(text, wort, listen, (dicht, weitere_dicht), modus,
                                                           mit_reranker or mit_ki)
        # Eingefügter Absatz (mehr Begriffe, als die Wortsuche nutzt): Der Reranker sieht so eine lange Frage nur
        # gekürzt neben dem Abschnitt und ordnet allein schlecht; dann Mischung mit der Fusion
        rein = rein and len(idx.begriffe(text)) <= idx.LANG_BEGRIFFE and (art == "allein" or not mit_reranker)
        ohne_note = NUR_BEDEUTUNG_TEXT if dicht and not wort else ""
        schwach = SCHWACH_TEXT if dicht and dicht[0]["wert"] < schwelle else ohne_note
        nachsortiert = False
        if mit_reranker and abschnitte:
            abschnitte, nachsortiert, staerke = self._nachsortieren(text, abschnitte, bool(dicht), modus, rein)
            if staerke is not None and staerke < SCHWACH_RERANKER:
                schwach = SCHWACH_TEXT
        if mit_ki and abschnitte:
            abschnitte, benotet, schwach = self._ki_umordnen(text, abschnitte, schwach, ohne_note)
            nachsortiert = nachsortiert or benotet
        # Normnummer gefragt: Dokumente mit genau dieser eigenen Nummer vor Dokumenten, die sie nur erwähnen
        abschnitte = _genaue_nummer_vor(abschnitte, normnummern(text), self._dokument_namen)
        # gebündelt wird über alle Kandidaten: viele gute Abschnitte eines Dokuments verdrängen sonst andere Dokumente
        return self._buendeln(text, abschnitte, anzahl, vorausschau), gesamt, nachsortiert, schwach

    def _dokument_namen(self, abschnitt):
        """Kennung, Titel und Dateiname des Dokuments eines Abschnitts."""
        m = self.netz.dok.get(abschnitt["dok"], {})
        return m.get("bezeichnung"), m.get("titel"), _dateiname(m.get("rel") or m.get("pfad"))

    def _nachsortierer(self, filter_, genau, modus):
        """Cross-Encoder je Sammlung: allein (ordnet die besten Abschnitte neu), gemischt (Rangfusion) oder aus;
        dazu die KI-Nachsortierung -> (art, mit_reranker, mit_ki)."""
        art = self.konfig.nachsortierung_fuer(filter_.get("sammlung"))
        self._meldungen["nachsortierung"] = art
        mit_reranker = bool(genau and art != "aus" and self.reranker_ordner())
        mit_ki = bool(self._meldungen.get("ki_erlaubt") and ki_rerank.aktiv(self.konfig, modus.get("stufe")))
        return art, mit_reranker, mit_ki

    def _vor_nachsortierung(self, text, wort, listen, bedeutung, modus, nachsortieren):
        """Rangfusion von Wort- und Bedeutungssuche vor der Nachsortierung -> (Abschnitte, Modus, rein)."""
        dicht, weitere_dicht = bedeutung
        luecke = 1.0 - self._abdeckung(text, wort[:ABDECKUNG_TOP]) if dicht else 0.0
        rein = nachsortieren and luecke >= REIN_AB  # die KI-Nachsortierung zählt wie ein Reranker
        # Gewicht der Bedeutung sinkt, wenn die besten Wort-Treffer schon alle Suchbegriffe enthalten
        gewicht = GEWICHT_BEDEUTUNG * (1.0 if rein else min(1.0, luecke * ABDECKUNG_STEIL))
        abschnitte = self._fusion(wort, listen, dicht, gewicht, weitere_dicht)
        zusatz = _zweiter_durchgang(abschnitte, wort, dicht, modus) if nachsortieren and dicht else 0
        if zusatz:
            modus = modus | {"nachsortieren": modus.get("nachsortieren", NACHSORTIEREN_HYBRID) + zusatz}
        return abschnitte, modus, rein

    def _ki_umordnen(self, text, abschnitte, schwach, ohne_note):
        """KI-Nachsortierung -> (Abschnitte, benotet, schwach)."""
        abschnitte, benotet, meldung, note = ki_rerank.umordnen(self.konfig, text, abschnitte, self._ki_darf)
        self._meldungen["ki_nachsortiert"] = benotet
        if meldung:
            self._meldungen["ki"] = meldung
        # Hat die KI benotet, entscheidet allein ihre Note über „Keine sichere Fundstelle“ (an den
        # Entwicklungsfragen: alle Fangfragen Note 0, echte mindestens 1; Reranker- und Ähnlichkeitsschwelle
        # gaben dort Fehlalarme)
        grenze = self.konfig.reranker_ki_schwach_unter
        if benotet and note is not None and grenze:
            schwach = SCHWACH_TEXT if note < grenze else ohne_note
        return abschnitte, benotet, schwach

    def _ki_darf(self, abschnitt):
        """Darf der Text dieses Abschnitts an die eingestellte KI (Einstellung ki der Sammlung)?"""
        try:
            ki.pruefen_weitergabe(self.konfig, self.netz.dok.get(abschnitt["dok"], {}).get("sammlung"))
        except ki.Gesperrt:
            return False
        return True

    @staticmethod
    def _fusion(wort, listen, dicht, gewicht, weitere_dicht=()):
        """Wort- und Bedeutungslisten per Rangfusion; Wort-Abschnitte jenseits der Fusion hinten angehängt."""
        gewichte = [1.0] * len(listen)
        if dicht and gewicht > 0:
            listen = [liste[:KANDIDATEN_FUSION] for liste in listen] + [dicht] + [d for d in weitere_dicht if d]
            gewichte += [gewicht] * (1 + sum(1 for d in weitere_dicht if d))
        if len(listen) == 1:
            return wort
        abschnitte = _rrf(listen, gewichte=gewichte)
        gesehen = {(a["dok"], a["daten"]["abschnitt"]) for a in abschnitte}
        return abschnitte + [a for a in wort if (a["dok"], a["daten"]["abschnitt"]) not in gesehen]

    def _nachsortieren(self, text, abschnitte, dicht, modus, rein=False):
        """Reranker -> (Abschnitte, nachsortiert, Spitzenwert oder None)."""
        genau = bool(modus.get("reranker_genau"))
        if dicht:  # Kandidaten aus beiden Wegen: die besten der Fusion, allein oder gemischt nachsortiert
            n = modus.get("nachsortieren") or NACHSORTIEREN_HYBRID
            kopf, nachsortiert = rerank.umordnen(text, abschnitte[:n], self.reranker_ordner(), modus["faeden"],
                                                 rein=rein, genau=genau)
            werte = [t["rerank"] for t in kopf if "rerank" in t]
            spitze = max(werte) if nachsortiert and werte else None
            return kopf + abschnitte[n:], nachsortiert, spitze
        vorne = max(VORAB, modus["kandidaten"])
        kopf, nachsortiert = rerank.umordnen(text, abschnitte[:vorne], self.reranker_ordner(), modus["faeden"],
                                             genau=genau)
        return kopf + abschnitte[vorne:], nachsortiert, None

    def _schwelle_bedeutung(self, rechner=None):
        """„schwach_unter“ des Modells (bedeutung.json bzw. bedeutung_url_schwach_unter), sonst keine Schwelle."""
        if rechner is None:
            try:
                rechner = bedeutung.modell(self.konfig, leistung.modus()["faeden"])
            except (bedeutung.BedeutungFehler, OSError, ValueError, RuntimeError):
                return float("-inf")
        return float((getattr(rechner, "einstellung", None) or {}).get("schwach_unter", float("-inf")))

    def _abdeckung(self, text, abschnitte):
        """Anteil der Suchbegriffe, die der beste der Abschnitte enthält (Abschnitt oder Titel)."""
        beste = 0.0
        for a in abschnitte:
            m = self.netz.dok.get(a["dok"], {})
            titel = f"{m.get('titel') or ''} {m.get('bezeichnung') or ''}"
            zeilen, _ = idx.erklaeren(text, a["text"], [("Titel", titel)])
            if zeilen:
                beste = max(beste, sum(not z.endswith("nicht im Abschnitt") for z in zeilen) / len(zeilen))
        return beste

    def _erlaubt(self, filter_):
        """Dokumentnummern, die zum Filter passen (für die Bedeutungssuche), oder None ohne Filter."""
        if not filter_:
            return None
        aus = set()
        for nr, m in self.netz.dok.items():
            if all(str(m.get(feld) or "").lower() in {str(w).lower() for w in
                                                       (wert if isinstance(wert, (list, tuple, set)) else [wert])}
                   for feld, wert in filter_.items()):
                aus.add(nr)
        return aus

    def _bedeutungssuche(self, text, filter_, modus=None):
        """Abschnitte nach Bedeutung -> (Liste, weitere Listen, Schwelle). Endpunkt (bedeutung_url) in den Stufen aus
        bedeutung_url_stufen, sonst und bei Ausfall das lokale Modell (mit Hinweis); bedeutung_url_beide: beide.
        Ohne Modell oder Vektoren leere Liste."""
        modus = modus or leistung.modus()
        netz_an = self.ablage_netz is not None and self.ablage_netz.anzahl and self.konfig.bedeutung_url \
            and modus.get("stufe") in self.konfig.bedeutung_url_stufen
        listen, schwelle = [], float("-inf")
        if netz_an:
            liste, rechner = self._netz_suchen(text, filter_)
            if liste is not None:
                listen.append(liste)
                schwelle = self._schwelle_bedeutung(rechner)
                self._meldungen["quelle"] = rechner.name
        if not listen or self.konfig.bedeutung_url_beide:
            liste, rechner = self._dicht(self.ablage, lambda: bedeutung.lokal_modell(self.konfig, modus["faeden"]),
                                         text, filter_)
            if liste is not None:
                if not listen:
                    schwelle = self._schwelle_bedeutung(rechner)
                    self._meldungen.setdefault("quelle", rechner.name)
                listen.append(liste)
            elif netz_an and not listen and "bedeutung" in self._meldungen:
                self._meldungen["bedeutung"] = self._meldungen["bedeutung"].replace(
                    "lokale Bedeutungssuche", "ohne Bedeutungssuche (kein lokales Modell)")
        if not listen:
            return [], [], schwelle
        return listen[0], listen[1:], schwelle

    def _netz_suchen(self, text, filter_):
        """Bedeutungssuche über den Endpunkt; Ausfall merken (NETZ_PAUSE_S) und Hinweis setzen. -> (Liste, Rechner)"""
        url = self.konfig.bedeutung_url
        grund = "zuletzt nicht erreichbar" if time.monotonic() < _netz_pause.get(url, 0) else ""
        if not grund:
            try:
                rechner = bedeutung.netz_modell(self.konfig)
                liste, rechner = self._dicht(self.ablage_netz, lambda: rechner, text, filter_, fehler_melden=True,
                                             zeitlimit=self.konfig.bedeutung_url_zeitlimit)
                if liste is not None:
                    return liste, rechner
                grund = "Modell passt nicht zu den Vektoren (aufbauen)"
            except (bedeutung.BedeutungFehler, OSError, ValueError, RuntimeError, KeyError) as fehler:
                _netz_pause[url] = time.monotonic() + NETZ_PAUSE_S
                grund = f"nicht erreichbar ({type(fehler).__name__})"
        self._meldungen["bedeutung"] = (f"Bedeutungsdienst {ki.anbieter(url)} {grund}: lokale Bedeutungssuche")
        return None, None

    def _dicht(self, ablage, rechner_holen, text, filter_, fehler_melden=False, zeitlimit=None):
        """Frage einbetten und in einer Ablage suchen -> (Liste oder None, Rechner)."""
        if ablage is None or not ablage.anzahl:
            return None, None
        try:
            rechner = rechner_holen()
            if rechner is None or rechner.name != ablage.info.get("modell"):
                return None, rechner
            if zeitlimit:
                frage = rechner.einbetten([text[:2000]], frage=True, zeitlimit=zeitlimit)[0]
            else:
                frage = rechner.einbetten([text[:2000]], frage=True)[0]
        except (bedeutung.BedeutungFehler, OSError, ValueError, RuntimeError, KeyError):
            if fehler_melden:
                raise
            return None, None
        funde = ablage.suchen(frage, KANDIDATEN_BEDEUTUNG, self._erlaubt(filter_))
        daten = self.index.abschnitte_von([(d, a) for d, a, _ in funde])
        aus = []
        for dok, abschnitt, wert in funde:
            d, meta = daten.get((dok, abschnitt)), self.netz.dok.get(dok)
            if d is None or meta is None:
                continue
            aus.append({"wert": wert, "dok": dok, "daten": d, "text": d["text"], "ueber": "bedeutung",
                        "titel": meta.get("bezeichnung") or meta.get("titel") or ""})
        return aus, rechner

    def _wortsuche(self, text, filter_, nummern):
        """Wort-Treffer nach Wert; Treffer der gelockerten Abfrage (locker_unter) stehen hinter den strengen."""
        stufen, gesamt = self.index.suchen_stufen(text, filter_, nummern, KANDIDATEN_WORT, self.konfig.locker_unter)
        abschnitte = []
        for roh in stufen:
            stufe = []
            for wert, daten in roh:
                meta = self.netz.dok.get(daten["dok"])
                if meta is None:
                    continue
                stufe.append({"wert": wert * idx.faktor(meta, daten), "dok": daten["dok"], "daten": daten,
                              "text": daten["text"], "ueber": "wort",
                              "titel": meta.get("bezeichnung") or meta.get("titel") or ""})
            abschnitte += sorted(stufe, key=lambda a: (-a["wert"], a["dok"], a["daten"]["abschnitt"]))
        return abschnitte, gesamt

    def reranker_ordner(self):
        """Eingestellter Modellordner, sonst der von `zusatz reranker` (<Datenordner>/modelle/reranker)."""
        if self.konfig.reranker_ordner:
            return self.konfig.reranker_ordner
        ordner = Path(self.konfig.datenordner) / "modelle" / "reranker"
        return str(ordner) if (ordner / rerank.MODELL).exists() else ""

    def _gleich(self, nr):
        """Schlüssel für Dubletten: gleiche Datei (Prüfsumme) oder gleiche Ausgabe derselben Norm."""
        m = self.netz.dok[nr]
        if m.get("kern") and m.get("ausgabe"):
            return ("ausgabe", m["bezeichnung"], m["ausgabe"], m["dokumentart"], 0)
        if m.get("kern") and m.get("seiten"):  # Ausgabe unbekannt: gleiche Norm mit gleicher Seitenzahl = Kopie
            return ("ohne_ausgabe", m["bezeichnung"], "", m["dokumentart"], m["seiten"])
        return ("datei", m.get("pruefsumme") or nr, "", "", 0)

    def _buendeln(self, text, abschnitte, anzahl, vorausschau):
        dokumente, erste = {}, {}
        for a in abschnitte:
            nr = erste.setdefault(self._gleich(a["dok"]), a["dok"])
            if nr != a["dok"]:
                _gleiche_ausgabe(dokumente.get(nr), a["dok"])
                continue
            if nr not in dokumente:
                if len(dokumente) >= anzahl:
                    continue
                dokumente[nr] = self._treffer(nr, a, text, vorausschau)
            _abschnitt_dazu(dokumente[nr], a["daten"])
        return self._neuere_vor(list(dokumente.values()), abschnitte, text, anzahl, vorausschau)

    def _neuere_vor(self, treffer, abschnitte, text, anzahl, vorausschau):
        """Ist eine ersetzte Ausgabe getroffen und passt die neueste Ausgabe derselben Kette auch zur Frage,
        steht die neueste direkt davor."""
        for alt in [t for t in treffer if t["stand"] == "ersetzt" and t["quelle"].startswith("D")]:
            neu = self.netz.neuere(self.netz.dok.get(int(alt["quelle"][1:]), {}))
            if not neu:
                continue
            quelle = neu[0]["quelle"]
            vorhanden = next((t for t in treffer if t["quelle"] == quelle), None)
            if vorhanden is None:
                bester = next((a for a in abschnitte if f"D{a['dok']}" == quelle), None)
                if bester is None:
                    continue
                vorhanden = self._treffer(bester["dok"], bester, text, vorausschau)
                _abschnitt_dazu(vorhanden, bester["daten"])
            elif treffer.index(vorhanden) < treffer.index(alt):
                continue
            else:
                treffer.remove(vorhanden)
            treffer.insert(treffer.index(alt), vorhanden)
        return treffer[:anzahl]

    def _erklaerung(self, m, a, frage):
        """Wie der Abschnitt gefunden wurde -> (Zeilen, Stämme für den Auszug)."""
        felder = [("Titel", f"{m.get('titel') or ''} {m.get('bezeichnung') or ''}"),
                  ("Dateiname oder Ordner", m.get("rel") or m.get("pfad") or ""),
                  ("Wortfeld der Fragenbrücke", a["daten"].get(BRUECKE) or "")]
        ueber, terme = idx.erklaeren(frage, a["daten"]["text"], felder, self.synonyme)
        if a.get("ueber") in BEDEUTUNG_ZEILE:
            ueber.append(BEDEUTUNG_ZEILE[a["ueber"]])
        return ueber, terme

    @staticmethod
    def _zusaetze(t, m):
        if m.get("akte"):
            t["akte"] = m["akte"]
        if m.get("absender"):  # E-Mail
            t["bezeichnung"] = m.get("titel") or t["bezeichnung"]  # Betreff (auch in Indizes vor 0.1.1)
            t["von"] = m["absender"]
            t["datum"] = _datum(m.get("datum"))

    def _treffer(self, nr, a, frage, vorausschau):
        m = self.netz.dok[nr]
        daten = a["daten"]
        ueber, terme = self._erklaerung(m, a, frage)
        akte = m.get("endung") == "akte"
        t = {"quelle": f"D{nr}", "titel": m.get("titel") or "", "bezeichnung": m.get("bezeichnung") or "",
             "kern": m.get("kern") or "",
             "dokumentart": m.get("dokumentart"), "ausgabe": m.get("ausgabe") or "", "stand": m.get("stand") or "",
             "sammlung": m["sammlung"], "klasse": m.get("klasse"), "pfad": m.get("pfad") or "",
             "ordner": m.get("pfad") if akte or not m.get("pfad") else str(Path(m["pfad"]).parent),
             "seite": daten["seite"] or None, "seiten": [], "abschnitte": [],
             "auszug": idx.markieren(daten["text"], terme), "bewertung": round(a["wert"], 3),
             "gefunden_ueber": ueber, "hinweise": self._hinweise(m, daten)}
        self._zusaetze(t, m)
        if vorausschau:
            voraus = self.netz.vorausschau(m, daten["text"], daten["seite"], self.index)
            if voraus:
                t["vorausschau"] = voraus
        return t

    @staticmethod
    def _hinweise(m, daten):
        h = []
        if daten.get("verzeichnis"):
            h.append("Inhaltsverzeichnis, Fundstelle auf der genannten Seite öffnen")
        if m.get("stand") == "ersetzt":
            h.append("Neuere Ausgabe liegt in der Sammlung (siehe vorausschau)")
        if m.get("stand") == "Entwurf":
            h.append("Entwurf, nicht die gültige Fassung")
        if m.get("dokumentart") in ("Beiblatt", "Berichtigung", "Änderung", "Fachbeitrag"):
            h.append(f"{m['dokumentart']}, nicht die Norm selbst")
        if m.get("ausgabe_quelle") == "Deckblatt":
            h.append("Ausgabe automatisch vom Deckblatt gelesen, prüfen")
        if not daten.get("text"):
            h.append("Ohne Textebene (Scan oder Bild): nur über Namen und Ordner gefunden")
        if m.get("gekuerzt"):
            h.append(f"Text gekürzt {m['gekuerzt']}: spätere Teile nicht durchsuchbar (max_zeichen erhöhen)")
        if m.get("fehler"):
            h.append("Lesefehler: " + m["fehler"][:120])
        return h

    def _adapter(self, text, sammlung, anzahl):
        aus = []
        for name, adapter in self.adapter.items():
            if sammlung and name not in str(sammlung).split(","):
                continue
            try:
                aus += adapter.suchen(text, anzahl)
            except (OSError, ValueError, RuntimeError, ImportError) as fehler:
                aus.append({"quelle": "-", "sammlung": name, "titel": "Normensuche nicht erreichbar",
                            "hinweise": [str(fehler)[:200]]})
        return aus

    # -- Vervollständigen, lesen, verknüpfen
    def vervollstaendigen(self, text, anzahl=8):
        t0 = time.perf_counter()
        vorschlaege = []
        if self.laden() and text and text.strip():
            vorschlaege = [e.ausgabe() for e in self.register.vorschlaege(text[:80], anzahl)]
        return self._rahmen({"vorschlaege": vorschlaege}, t0)

    def _nr(self, quelle):
        """Dokumentnummer aus „D123“, „123“ oder einem Dateinamen (auch ohne Endung oder mit Teilpfad)."""
        roh = str(quelle or "").strip()
        if not roh:
            raise ValueError("quelle angeben: D123 (aus suchen) oder Dateiname")
        if not self.laden():
            raise ValueError("Dokument nicht im Index")
        if re.fullmatch(r"[Dd]?\d+", roh):
            nr = int(roh.lstrip("Dd"))
            if nr not in self.netz.dok:
                raise ValueError(f"Dokument {roh} nicht im Index")
            return nr
        return self._nr_aus_name(roh)

    def _nr_aus_name(self, name):
        gesucht = name.replace("\\", "/").strip("/").lower()
        stufen = ({}, {}, {})  # 0 = ganzer Name bzw. Pfadende, 1 = Name ohne Endung, 2 = Name enthält (ab 3 Zeichen)
        for nr, m in self.netz.dok.items():
            pfad = str(m.get("pfad") or m.get("rel") or "").replace("\\", "/").lower()
            datei = pfad.rsplit("/", 1)[-1]
            if datei == gesucht or (("/" in gesucht) and pfad.endswith("/" + gesucht)):
                stufen[0][nr] = m
            elif _ohne_endung(datei) == _ohne_endung(gesucht):
                stufen[1][nr] = m
            elif len(gesucht) >= 3 and gesucht in datei:
                stufen[2][nr] = m
        for treffer in stufen:
            if len(treffer) == 1:
                return next(iter(treffer))
            if len(treffer) > 1:
                liste = "; ".join(f"D{nr} {m.get('pfad') or ''}" for nr, m in sorted(treffer.items())[:8])
                raise ValueError(f"Dateiname „{name}“ passt zu mehreren Dokumenten, quelle als D123 angeben: {liste}")
        raise ValueError(f"Dokument „{name}“ nicht im Index: quelle als D123 (aus suchen) oder Dateiname angeben")

    def lesen(self, quelle, seite=None, ganz=False):
        """Text einer Seite; ohne Seite das ganze Dokument, bei langen Dokumenten (über LESEN_ZEICHEN) nur den
        Anfang mit Inhaltsübersicht und Hinweis (ganz=True liefert trotzdem alles)."""
        t0 = time.perf_counter()
        if str(quelle).upper().startswith("N") and self.adapter:
            adapter = next(iter(self.adapter.values()))
            return self._rahmen({"normen": adapter.seite(quelle.upper(), int(seite or 1))}, t0)
        nr = self._nr(quelle)
        m = self.netz.dok[nr]
        teile = self.index.abschnitte(str(nr), seite)
        if seite is not None and not teile:
            raise ValueError("Seite nicht im Index")
        kopf = {k: m.get(k) for k in ("titel", "bezeichnung", "dokumentart", "ausgabe", "stand", "sammlung",
                                      "klasse", "pfad", "seiten", "akte")}
        gezeigt = teile if seite is not None or ganz else _anfang(teile, LESEN_ZEICHEN)
        aus = kopf | {"quelle": f"D{nr}", "seite": seite, "text": "\n\n".join(t["text"] for t in gezeigt),
                      "abschnitte": [{"abschnitt": t["abschnitt"], "seite": t["seite"]} for t in gezeigt]}
        if len(gezeigt) < len(teile):
            seiten = [t["seite"] for t in gezeigt if t["seite"]]
            bis = f"Seiten {seiten[0]}–{seiten[-1]}" if seiten else f"{len(gezeigt)} Abschnitte"
            aus["gekuerzt"] = True
            aus["inhalt"] = _inhalt(teile)
            uebersicht = " und die Inhaltsübersicht" if aus["inhalt"] else ""
            zeichen = f"{sum(len(t['text']) for t in teile):,}".replace(",", ".")
            aus["lesen_hinweis"] = (f"Langes Dokument ({m.get('seiten') or '?'} Seiten, {zeichen} Zeichen): "
                                    f"gezeigt nur der Anfang ({bis}){uebersicht}. Einzelne Seiten "
                                    "mit seite=… lesen (Seitenzahlen aus suchen oder der Übersicht).")
        return self._rahmen(aus, t0)

    def verknuepfung(self, quelle, anzahl=15):
        t0 = time.perf_counter()
        if not self.konfig.an("verknuepfungen"):
            raise ValueError("Baustein verknuepfungen ist abgeschaltet")
        nr = self._nr(quelle)
        return self._rahmen(self.netz.verknuepfung(nr, anzahl), t0)

    def status(self, pruefen=False):
        t0 = time.perf_counter()
        if pruefen:
            aufbau.pruefen(self.konfig)
            self._kennung = None
        bereit = self.laden()
        inhalt = {"datenordner": str(self.konfig.datenordner), "konfig_hinweise": self.konfig.hinweise,
                  "sammlungen": [{"name": s.name, "art": s.art, "klasse": s.klasse} for s in self.konfig.sammlungen]}
        if bereit:
            inhalt |= self.zustand.zahlen() | {"abschnitte_im_index": self.index.anzahl(),
                                               "register": len(self.register),
                                               "pruefung": self.zustand.meta("pruefung"),
                                               "letzter_lauf": self.zustand.meta("letzter_lauf")}
            inhalt["bedeutung"] = self._bedeutung_status()
        betrieb = self.betrieb()
        if betrieb:
            inhalt["betrieb"] = betrieb
        return self._rahmen(inhalt, t0)

    def _bedeutung_status(self):
        if not self.konfig.an("bedeutung"):
            return "abgeschaltet"
        if not bedeutung.verfuegbar():
            return "nicht installiert (Extra semantik)"
        lokal = self._bedeutung_status_lokal() if (self.ablage is not None or not self.konfig.bedeutung_url) \
            else None
        if not self.konfig.bedeutung_url:
            return lokal
        if self.ablage_netz is None or not self.ablage_netz.anzahl:
            netz = f"Endpunkt eingestellt, Vektoren fehlen: `{BEFEHL_AUFBAU}`"
        else:
            info = self.ablage_netz.info
            netz = {"modell": info.get("modell"), "vektoren": self.ablage_netz.anzahl,
                    "stufen": list(self.konfig.bedeutung_url_stufen),
                    "mb": round(self.ablage_netz.anzahl * (int(info.get("dim", 0)) + 12) / 2**20, 1)}
        return netz if lokal is None else {"endpunkt": netz, "lokal": lokal}

    def _bedeutung_status_lokal(self):
        if self.ablage is None or not self.ablage.anzahl:
            if self.konfig.bedeutung_url or (bedeutung.modellordner(self.konfig) / bedeutung.MODELL).exists():
                return f"Modell bereit, Vektoren fehlen: `{BEFEHL_AUFBAU}`"
            return "kein Modell (dokumentensuche zusatz bedeutung)"
        info = self.ablage.info
        return {"modell": info.get("modell"), "vektoren": self.ablage.anzahl,
                "mb": round(self.ablage.anzahl * (int(info.get("dim", 0)) + 12) / 2**20, 1)}

    def betrieb(self):
        """Statusdatei eines Zeitplans (z. B. systemd-Timer), falls vorhanden: <Datenordner>/betrieb.json."""
        datei = Path(self.konfig.datenordner) / BETRIEB_DATEI
        try:
            daten = json.loads(datei.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return daten if isinstance(daten, dict) else None


def _passende_zuerst(pfade, ordner, woerter):
    """Dateien einer Akte: zuerst die, deren Name oder Unterordner Suchwörter enthält."""
    def passend(pfad):
        return -len(woerter & {zerlegung.stamm(w) for w in zerlegung.woerter(pfad[len(ordner):])})
    return sorted(pfade, key=lambda p: (passend(p), p))


def _ohne_endung(name):
    return name.rsplit(".", 1)[0] if "." in name.rsplit("/", 1)[-1] else name


def _zweiter_durchgang(abschnitte, wort, dicht, modus):
    """Stufe max: die besten reinen Wort- und Bedeutungstreffer, die die Fusion nicht unter die Abschnitte für den
    Reranker gebracht hat, direkt dahinter einreihen (abschnitte wird geändert). -> Zahl der eingereihten."""
    je = modus.get("zweiter_durchgang") or 0
    n = modus.get("nachsortieren") or NACHSORTIEREN_HYBRID
    if not je or len(abschnitte) <= n:
        return 0
    vorne = {(a["dok"], a["daten"]["abschnitt"]) for a in abschnitte[:n]}
    dazu = []
    for liste in (wort, dicht):
        neu = [a for a in liste[:n + je] if (a["dok"], a["daten"]["abschnitt"]) not in vorne][:je]
        vorne |= {(a["dok"], a["daten"]["abschnitt"]) for a in neu}
        dazu += neu
    if not dazu:
        return 0
    schluessel = {(a["dok"], a["daten"]["abschnitt"]) for a in dazu}
    fusion = {(a["dok"], a["daten"]["abschnitt"]): a for a in abschnitte}
    dazu = [fusion.get((a["dok"], a["daten"]["abschnitt"]), a) for a in dazu]
    rest = [a for a in abschnitte[n:] if (a["dok"], a["daten"]["abschnitt"]) not in schluessel]
    abschnitte[n:] = dazu + rest
    return len(dazu)


def _anfang(teile, zeichen):
    """Abschnitte vom Anfang, ganze Seiten, bis etwa `zeichen` Zeichen (mindestens ein Abschnitt)."""
    aus, summe = [], 0
    for t in teile:
        if aus and summe + len(t["text"]) > zeichen and t["seite"] != aus[-1]["seite"]:
            break
        if aus and summe > 2 * zeichen:  # sehr lange Seite ohne Seitenwechsel
            break
        aus.append(t)
        summe += len(t["text"])
    return aus


def _inhalt(teile, zeilen=INHALT_ZEILEN):
    """Inhaltsübersicht aus den erkannten Kapitelüberschriften: [{kapitel, seite}] (erste Fundstelle je Kapitel,
    ohne Seiten des Inhaltsverzeichnisses)."""
    aus, gesehen = [], set()
    for t in teile:
        kapitel = "" if t.get("verzeichnis") else (t.get("kapitel") or "").strip()
        if kapitel and kapitel not in gesehen:
            gesehen.add(kapitel)
            aus.append({"kapitel": kapitel[:120], "seite": t.get("seite")})
    if len(aus) > zeilen:  # gleichmäßig ausdünnen, Anfang und Ende bleiben
        schritt = len(aus) / zeilen
        aus = [aus[int(i * schritt)] for i in range(zeilen - 1)] + [aus[-1]]
    return aus


def _rrf(listen, k=RRF_K, gewichte=None):
    """Rangfusion mehrerer Abschnittslisten (Reciprocal Rank Fusion); wert = Summe gewicht/(k + Rang)."""
    summe, eintrag = {}, {}
    for liste, gewicht in zip(listen, gewichte or [1.0] * len(listen)):
        for rang, a in enumerate(liste, 1):
            schluessel = (a["dok"], a["daten"]["abschnitt"])
            summe[schluessel] = summe.get(schluessel, 0.0) + gewicht / (k + rang)
            if schluessel in eintrag and eintrag[schluessel].get("ueber") != a.get("ueber"):
                eintrag[schluessel] = eintrag[schluessel] | {"ueber": "beide"}
            eintrag.setdefault(schluessel, a)
    aus = [eintrag[s] | {"wert": w} for s, w in summe.items()]
    aus.sort(key=lambda a: (-a["wert"], a["dok"], a["daten"]["abschnitt"]))
    return aus


def _dateiname(pfad):
    return Path(str(pfad or "").replace("\\", "/")).stem


def _treffer_namen(treffer):
    """Kennung, Titel und Dateiname eines Treffers (auch aus der Normensuche, dort ohne Pfad)."""
    return treffer.get("bezeichnung"), treffer.get("titel"), _dateiname(treffer.get("pfad"))


def _genaue_nummer_vor(liste, gesucht, namen):
    """Einträge, deren eigene Normnummer (Kennung, Titel oder Dateiname beginnt damit) genau einer gesuchten Nummer
    entspricht, nach vorn; sonst bleibt die Reihenfolge. Ohne Normnummer in der Frage unverändert.
    Ursache (0.2.9): Das Feld nummern enthält jede im Text erwähnte Nummer; eine Norm, die oft auf DIN EN ISO 6946
    verweist (DIN EN ISO 13788), bekam denselben Nummernbonus und mehr Textpunkte als die 6946 selbst."""
    if not gesucht:
        return liste
    merk = {}

    def genau(eintrag):
        schluessel = namen(eintrag)
        if schluessel not in merk:
            eigene = [eigene_normnummer(n) for n in schluessel if n]
            merk[schluessel] = any(g.passt_zu(e) for g in gesucht for e in eigene)
        return merk[schluessel]
    vorn = [e for e in liste if genau(e)]
    return vorn + [e for e in liste if not genau(e)] if vorn else liste


def _mischen(eigene, fremde):
    """Treffer zweier Quellen abwechselnd nach Rang, damit beide sichtbar bleiben."""
    if not fremde:
        return eigene
    aus = []
    for i in range(max(len(eigene), len(fremde))):
        aus += eigene[i:i + 1] + fremde[i:i + 1]
    return aus


def _datum(wert):
    """JJJJMMTT -> TT.MM.JJJJ"""
    wert = int(wert or 0)
    return f"{wert % 100:02d}.{wert // 100 % 100:02d}.{wert // 10000}" if wert else ""


def _zeit(sekunden):
    if not sekunden:
        return None
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(sekunden))


def als_json(daten):
    return json.dumps(daten, ensure_ascii=False, indent=2)
