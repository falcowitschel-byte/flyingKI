# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""0.2.11: Fäden der Rechenbibliotheken je Stufe und Zusammenlegen des Index nach vielen Ersetzungen.
Alle Inhalte sind erfunden."""
import json
import os
import unittest
from unittest import mock

import hilfe
from dokumentensuche import index as idx, leistung
from dokumentensuche.aufbau import Aufbau, aktueller_stand
from dokumentensuche.zustand import DATEINAME, Zustand

WERTE = {"frei_mb": 8000, "netz": True, "akku_prozent": None, "sparmodus": False, "kerne": 16, "gesamt_mb": 32000}


class TestFaeden(unittest.TestCase):
    def test_je_stufe(self):
        for stufe in ("akku", "laptop", "pc", "max"):
            m = leistung.ermitteln(dict(WERTE), {"DOKUMENTENSUCHE_MODUS": stufe})
            self.assertEqual(m["bibliothek"], leistung.STUFEN[stufe]["bibliothek"], stufe)
        self.assertEqual(leistung.STUFEN["akku"]["bibliothek"], 1)
        self.assertLessEqual(leistung.STUFEN["pc"]["bibliothek"], 6)
        wenig = leistung.ermitteln(dict(WERTE, kerne=1), {"DOKUMENTENSUCHE_MODUS": "pc"})
        self.assertEqual((wenig["bibliothek"], wenig["faeden"]), (1, 1), "nie mehr Fäden als Kerne")

    def test_vorrang_des_nutzers(self):
        umgebung = {"OPENBLAS_NUM_THREADS": "3"}
        gesetzt = leistung.bibliotheken_begrenzen({"bibliothek": 2}, umgebung,
                                                  vom_nutzer=frozenset({"OPENBLAS_NUM_THREADS"}))
        self.assertEqual(umgebung["OPENBLAS_NUM_THREADS"], "3")
        self.assertEqual({k: umgebung[k] for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "RAYON_NUM_THREADS")},
                         {"OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2", "RAYON_NUM_THREADS": "2"})
        self.assertNotIn("OPENBLAS_NUM_THREADS", gesetzt)

    def test_modus_setzt_vor_dem_laden(self):
        namen = dict.fromkeys(leistung.BIBLIOTHEKEN, "")
        with mock.patch.dict(os.environ, namen | {"DOKUMENTENSUCHE_MODUS": "laptop"}), \
                mock.patch.object(leistung, "VOM_NUTZER", frozenset()), \
                mock.patch.object(leistung, "bibliotheken_geladen", return_value=False):
            wert = leistung.modus(neu=True)
            self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], str(wert["bibliothek"]))
            self.assertEqual(os.environ["RAYON_NUM_THREADS"], str(wert["bibliothek"]))
        with mock.patch.dict(os.environ, namen | {"DOKUMENTENSUCHE_MODUS": "pc"}), \
                mock.patch.object(leistung, "bibliotheken_geladen", return_value=True):
            leistung.modus(neu=True)
            self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], "", "nach dem Laden wirkt eine Grenze nicht mehr")
        leistung.modus(neu=True)

    def test_geladen(self):
        with mock.patch.dict("sys.modules", {"numpy": object()}):
            self.assertTrue(leistung.bibliotheken_geladen())


class TestVorgaben(unittest.TestCase):
    """Empfohlener Betrieb: Wortsuche mit Profil; Bedeutungssuche, Cross-Encoder und Fragenbrücke nur ausdrücklich."""

    def test_vorgaben(self):
        o = hilfe.Ordner()
        try:
            k = o.konfig('[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
            self.assertFalse(k.an("bedeutung"))
            self.assertFalse(k.an("fragenbruecke"))
            self.assertEqual((k.nachsortierung, k.nachsortierung_fuer(None)), ("aus", "aus"))
            k = o.konfig('[allgemein]\nnachsortierung = "allein"\n[bausteine]\nbedeutung = true\n'
                         '[[sammlung]]\nname = "a"\npfade = ["@/a"]\n', "an.toml")
            self.assertTrue(k.an("bedeutung"))
            self.assertEqual(k.nachsortierung_fuer(None), "allein")
        finally:
            o.aufraeumen()


KONFIG = '''
[[sammlung]]
name = "alles"
pfade = ["@/normen", "@/recht"]
profil = true
'''
FRAGEN = ("Mindestwärmeschutz Wärmebrücken", "U-Wert Berechnungsverfahren", "Feuchteschutz Tauwasser",
          "Förderrichtlinie Einzelmaßnahmen", "Luftdichtheit Prüfung", "Wärmeschutz Nachtrag")
GEAENDERT = ("normen/DIN 4108/DIN 4108-3_2018-10.pdf", "normen/DIN EN ISO 6946/DIN EN ISO 6946_2018-03.pdf",
             "recht/Merkblatt Luftdichtheit.pdf")


def _ergebnis(k):
    """Je Frage [(Pfad, Abschnitt, Wert)] direkt aus dem Index des aktuellen Stands."""
    stand = aktueller_stand(k.datenordner)
    index, zustand = idx.Index(stand / "index"), Zustand(stand / DATEINAME)
    try:
        aus = {}
        for frage in FRAGEN:
            treffer, _ = index.suchen(frage)
            aus[frage] = [(zustand.dokument(d["dok"])["rel"], d["abschnitt"], round(w, 4)) for w, d in treffer]
        return aus
    finally:
        zustand.schliessen()


class TestZusammenlegen(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()
        hilfe.normsammlung(self.o)
        self.k = self.o.konfig(KONFIG)

    def tearDown(self):
        self.o.aufraeumen()

    def _bauen(self, **kw):
        meldungen = []
        zahlen = Aufbau(self.k, melden=meldungen.append).ausfuehren(**kw)
        return zahlen, meldungen

    def _eintraege(self):
        return idx.eintraege(aktueller_stand(self.k.datenordner) / "index")

    def _neu_lesen(self, nachtrag):
        """Drei Dateien ändern sich: ihre alten Abschnitte bleiben als gelöschte Einträge im gemeinsamen Segment."""
        for rel in GEAENDERT:
            seiten = [f"{rel.rsplit('/', 1)[-1]}\nWärmeschutz Nachtrag {nachtrag}\nWärmeschutz Wärmeschutz Wärmeschutz"]
            self.o.datei(rel, hilfe.pdf(seiten))
        return self._bauen()

    def test_wie_frischer_aufbau(self):
        self._bauen()
        self.assertEqual(self._eintraege()[1], 0)
        zahlen, _ = self._neu_lesen("eins")
        self.assertEqual(zahlen["geaendert"], 3)
        gesamt, geloescht = self._eintraege()
        self.assertGreater(geloescht, 0, "ersetzte Einträge bleiben bis zum Zusammenlegen im Index")
        self.assertNotIn("zusammenlegen", zahlen, "unter der Schwelle kein Neuschreiben")
        vorher = _ergebnis(self.k)
        zahlen, meldungen = self._bauen(zusammenlegen=True)
        self.assertEqual(zahlen["zusammenlegen"]["geschrieben"], gesamt - geloescht)
        self.assertTrue(any(m.startswith("Index zusammenlegen:") for m in meldungen), meldungen)
        self.assertEqual(self._eintraege(), (gesamt - geloescht, 0))
        zusammen = _ergebnis(self.k)
        self._bauen(neu=True)
        frisch = _ergebnis(self.k)
        self.assertEqual(zusammen, frisch, "zusammengelegt = frisch aufgebaut")
        self.assertNotEqual(vorher, frisch, "vorher zählten ersetzte Einträge in der Wortstatistik mit")
        self.assertIn("DIN 4108/DIN 4108-3_2018-10.pdf", [p for p, _, _ in frisch["Wärmeschutz Nachtrag"]])
        self.assertTrue(frisch["Mindestwärmeschutz Wärmebrücken"])

    def test_schwelle(self):
        self.assertFalse(idx.zusammenlegen_noetig(100_000, 1_999))
        self.assertFalse(idx.zusammenlegen_noetig(1_000_000, idx.ZUSAMMENLEGEN_AB), "Anteil zu klein")
        self.assertTrue(idx.zusammenlegen_noetig(100_000, idx.ZUSAMMENLEGEN_AB))
        self._bauen()
        with mock.patch.object(idx, "ZUSAMMENLEGEN_AB", 1), mock.patch.object(idx, "ZUSAMMENLEGEN_ANTEIL", 0.0):
            zahlen, _ = self._bauen()
            self.assertNotIn("zusammenlegen", zahlen, "ohne Ersetzungen nichts zu tun")
            zahlen, _ = self._neu_lesen("eins")
        self.assertIn("geschrieben", zahlen["zusammenlegen"])
        self.assertEqual(self._eintraege()[1], 0)

    def test_index_vor_0211(self):
        self._bauen()
        self._neu_lesen("eins")
        stand = aktueller_stand(self.k.datenordner)
        zustand = Zustand(stand / DATEINAME)
        zustand.db.execute("DELETE FROM felder")
        zustand.festschreiben()
        zustand.schliessen()
        vorher = self._eintraege()
        zahlen, meldungen = self._bauen(zusammenlegen=True)
        self.assertEqual(self._eintraege(), vorher, "ohne gespeicherte Felder bleibt der Index unverändert")
        self.assertGreater(zahlen["zusammenlegen"]["ohne_felder"], 0)
        self.assertTrue(any("aufbauen --neu" in m for m in meldungen), meldungen)
        self._bauen(neu=True)
        zahlen, _ = self._neu_lesen("zwei")
        zahlen, _ = self._bauen(zusammenlegen=True)
        self.assertIn("geschrieben", zahlen["zusammenlegen"], "nach dem Neuaufbau geht es")

    def test_fehlende_felder_rollback(self):
        self._bauen()
        self._neu_lesen("eins")
        stand = aktueller_stand(self.k.datenordner)
        vorher, ergebnis = self._eintraege(), _ergebnis(self.k)
        schreiber = idx.Schreiber(stand / "index")
        try:
            self.assertIsNone(schreiber.neu_schreiben(lambda dok: None))
        finally:
            schreiber.schliessen()
        self.assertEqual((self._eintraege(), _ergebnis(self.k)), (vorher, ergebnis))

    def test_felder_und_werte(self):
        werte = {"text": "t", "seite": 2, "abschnitt": 3, "titel": "T", "profil": "P", "dok": "7", "nummern": ["1"],
                 "fragenbruecke": "f", "daten": {"dok": 7, "seite": 2, "abschnitt": 3, "text": "t",
                                                 "fragenbruecke": "f"}}
        felder = idx.felder(werte)
        self.assertEqual(felder, {"titel": "T", "profil": "P", "dok": "7", "nummern": ["1"]})
        self.assertEqual(idx.abschnitt_werte(felder, werte["daten"]), werte)


if __name__ == "__main__":
    unittest.main()


class TestZweiterPfad(unittest.TestCase):
    """Zweiter Ordner einer Sammlung: darf fehlen; eine neue Ausgabe darin zählt für „neueste“; Umzug in den
    ersten Ordner bricht nichts."""

    def setUp(self):
        self.o = hilfe.Ordner()
        hilfe.normsammlung(self.o)
        self.k = self.o.konfig('[[sammlung]]\nname = "normen"\npfade = ["@/normen", "@/neu"]\nprofil = true\n')

    def tearDown(self):
        self.o.aufraeumen()

    def _stand(self):
        Aufbau(self.k, melden=lambda m: None).ausfuehren()
        z = Zustand(aktueller_stand(self.k.datenordner) / DATEINAME)
        try:
            return {d["rel"]: d["stand"] for d in z.dokumente("normen") if "4108-2_" in d["rel"]}
        finally:
            z.schliessen()

    def test_fehlt_kommt_und_zieht_um(self):
        self.assertEqual(self._stand(), {"DIN 4108/DIN 4108-2_2013-02.pdf": "neueste",
                                         "DIN 4108/DIN 4108-2_2003-07.pdf": "ersetzt"})
        neu = hilfe.pdf(["DIN 4108-2\nJanuar 2026\nWärmeschutz und Energie-Einsparung in Gebäuden\n"
                         "Mindestanforderungen"])
        self.o.datei("neu/DIN 4108-2_2026-01.pdf", neu)
        stand = self._stand()
        self.assertEqual(stand["DIN 4108-2_2026-01.pdf"], "neueste")
        self.assertEqual(stand["DIN 4108/DIN 4108-2_2013-02.pdf"], "ersetzt")
        (self.o.wurzel / "neu" / "DIN 4108-2_2026-01.pdf").unlink()
        (self.o.wurzel / "neu").rmdir()
        self.o.datei("normen/DIN 4108/DIN 4108-2_2026-01.pdf", neu)
        stand = self._stand()
        self.assertNotIn("DIN 4108-2_2026-01.pdf", stand)
        self.assertEqual(stand["DIN 4108/DIN 4108-2_2026-01.pdf"], "neueste")
        self.assertEqual(stand["DIN 4108/DIN 4108-2_2013-02.pdf"], "ersetzt")
