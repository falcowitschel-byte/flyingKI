# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""0.2.10: Normprofil je Sammlung (profil, profil_gewicht, profil_begriffe) und exakte Normnummer zuerst.
Alle Inhalte sind erfunden."""
import json
import unittest
from unittest import mock

import hilfe
from dokumentensuche import index as idx, konfig, profil
from dokumentensuche.aufbau import Aufbau
from dokumentensuche.nummern import eigene_normnummer, normnummern
from dokumentensuche.suche import Dienst, _genaue_nummer_vor, _mischen, _treffer_namen


def _begriffe(*zeilen):
    return "".join(json.dumps(z, ensure_ascii=False) + "\n" for z in zeilen)


ZWEI = '''
[[sammlung]]
name = "a"
pfade = ["@/a"]
{a}
[[sammlung]]
name = "b"
pfade = ["@/b"]
{b}
'''


def _zwei(o, a="", b="", vorn=""):
    """Zwei Sammlungen mit je einem gleichartigen Merkblatt; -> Konfiguration."""
    o.datei("a/Merkblatt Keller.pdf", hilfe.pdf(["Merkblatt\nKellerabdichtung von innen und außen"]))
    o.datei("b/Merkblatt Dach.pdf", hilfe.pdf(["Merkblatt\nDachabdichtung von innen und außen"]))
    return o.konfig(vorn + ZWEI.format(a=a, b=b))


def _bauen(k, meldungen=None):
    return Aufbau(k, melden=(meldungen.append if meldungen is not None else lambda _t: None)).ausfuehren()


def _pfade(dienst, frage, **kw):
    return [t["pfad"].replace("\\", "/").rsplit("/", 1)[-1] for t in dienst.suchen(frage, **kw)["treffer"]]


class TestKonfig(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def test_schluessel_und_vorgaben(self):
        k = self.o.konfig('[allgemein]\nprofil_gewicht = 3.0\n'
                          '[[sammlung]]\nname = "a"\npfade = ["@/a"]\nprofil = true\nprofil_begriffe = "@/b.jsonl"\n'
                          '[[sammlung]]\nname = "b"\npfade = ["@/b"]\nprofil = false\n'
                          '[[sammlung]]\nname = "c"\npfade = ["@/c"]\nprofil_gewicht = 6\n'
                          '[[sammlung]]\nname = "d"\npfade = ["@/d"]\n')
        self.assertEqual(k.hinweise, [], "neue Schlüssel sind bekannt")
        a, b, c, d = k.sammlungen
        self.assertEqual((a.profil, a.profil_gewicht), (True, konfig.PROFIL_GEWICHT))
        self.assertTrue(a.profil_begriffe.endswith("b.jsonl"))
        self.assertEqual((b.profil, b.profil_begriffe), (False, ""))
        self.assertEqual((c.profil, c.profil_gewicht), (True, 6.0), "profil_gewicht allein schaltet ein")
        self.assertIsNone(d.profil, "ohne Schlüssel: Verhalten wie 0.2.9")
        self.assertFalse(d.eigenes_profil())
        self.assertEqual(k.profil_gewichte(), {"a": 4.0, "b": 0.0, "c": 6.0, "d": 3.0})

    def test_fehler_und_hinweise(self):
        for falsch, meldung in (('profil = "ja"', "profil = true oder false"),
                                ("profil_gewicht = 11", "profil_gewicht"),
                                ("profil_gewicht = -1", "profil_gewicht"),
                                ('profil_gewicht = "viel"', "profil_gewicht"),
                                ("profil_gewicht = true", "profil_gewicht"),
                                ("profil_begriffe = 5", "profil_begriffe")):
            with self.subTest(falsch), self.assertRaisesRegex(konfig.KonfigFehler, meldung):
                self.o.konfig(f'[[sammlung]]\nname = "a"\npfade = ["@/a"]\n{falsch}\n', "f.toml")
        with self.assertRaisesRegex(konfig.KonfigFehler, "art"):
            self.o.konfig('[[sammlung]]\nname = "n"\nart = "normen"\nordner = "@/n"\nprofil = true\n', "n.toml")
        k = self.o.konfig('[[sammlung]]\nname = "a"\npfade = ["@/a"]\nprofil = false\nprofil_begriffe = "@/b.jsonl"\n'
                          '[[sammlung]]\nname = "b"\npfade = ["@/b"]\nprofil_gewichte = 2\n', "h.toml")
        self.assertIn("Sammlung a: profil = false, profil_begriffe wird nicht verwendet.", k.hinweise)
        self.assertTrue(any("profil_gewichte" in h and "profil_gewicht" in h.split("Meinten Sie")[-1]
                            for h in k.hinweise), k.hinweise)

    def test_alte_schluessel(self):
        k = self.o.konfig('[allgemein]\nprofil_gewicht = 12\nki_begriffe = false\n'
                          '[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        self.assertEqual((k.profil_gewicht, k.ki_begriffe), (12.0, False), "[allgemein] bleibt wie bis 0.2.9")
        self.assertEqual(k.profil_gewichte(), {"a": 12.0})


class TestBegriffsdatei(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def test_laden(self):
        pfad = self.o.datei("b.jsonl", _begriffe(
            {"datei": "Ordner\\A.pdf", "begriffe": ["eins", " zwei ", "", "eins"]},
            {"datei": "/B.pdf", "begriffe": []},
            {"datei": "C.pdf", "begriffe": "kein Feld"},
            {"dok": "a:0:D.pdf", "begriffe": ["altes Format"]}) + "kein json\n\n")
        b = profil.begriffe_laden(pfad)
        self.assertEqual(b.fehlerhaft, 3)
        self.assertEqual(b.text("Ordner/A.pdf"), "eins ; zwei ; eins", "Pfad mit /, Wiederholung zählt mit")
        self.assertEqual(b.text("B.pdf"), "", "leere Liste")
        self.assertEqual(b.ohne_datei(), [])
        self.assertEqual(len(b.summe), 64)
        with self.assertRaises(profil.ProfilFehler):
            profil.begriffe_laden(self.o.wurzel / "fehlt.jsonl")


class TestProfilJeSammlung(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def _dateien(self, a_wort="Zauberwort", b_wort="Zauberwort"):
        self.o.datei("a.jsonl", _begriffe({"datei": "Merkblatt Keller.pdf", "begriffe": [a_wort, "Grundwasser"]}))
        self.o.datei("b.jsonl", _begriffe({"datei": "Merkblatt Dach.pdf", "begriffe": [b_wort]}))

    def test_mit_und_ohne_begriffe(self):
        self._dateien()
        k = _zwei(self.o, a='profil = true\nprofil_begriffe = "@/a.jsonl"', b="profil = true")
        meldungen = []
        zahlen = _bauen(k, meldungen)
        self.assertEqual(zahlen["profil_begriffe"], 1)
        self.assertIn("a: Begriffe im Profil für 1 Dateien", meldungen)
        d = Dienst(k)
        self.assertEqual(_pfade(d, "Zauberwort"), ["Merkblatt Keller.pdf"], "nur über die Begriffe")
        self.assertEqual(_pfade(d, "Kellerabdichtung"), ["Merkblatt Keller.pdf"], "Profil ohne Begriffe wie bisher")
        self.assertEqual(_pfade(d, "Grundwasser"), ["Merkblatt Keller.pdf"])
        d.schliessen()

    def test_gewicht_je_sammlung(self):
        self._dateien()
        begriffe = '\nprofil_begriffe = "@/{}.jsonl"'
        for ga, gb, erste in ((6, 1, "Merkblatt Keller.pdf"), (1, 6, "Merkblatt Dach.pdf")):
            with self.subTest(a=ga, b=gb):
                o = hilfe.Ordner()
                try:
                    o.datei("a.jsonl", (self.o.wurzel / "a.jsonl").read_text(encoding="utf-8"))
                    o.datei("b.jsonl", (self.o.wurzel / "b.jsonl").read_text(encoding="utf-8"))
                    k = _zwei(o, a=f"profil_gewicht = {ga}" + begriffe.format("a"),
                              b=f"profil_gewicht = {gb}" + begriffe.format("b"))
                    _bauen(k)
                    d = Dienst(k)
                    treffer = d.suchen("Zauberwort")["treffer"]
                    self.assertEqual(len(treffer), 2)
                    self.assertTrue(treffer[0]["pfad"].endswith(erste))
                    self.assertGreater(treffer[0]["bewertung"], treffer[1]["bewertung"] * 3)
                    d.schliessen()
                finally:
                    o.aufraeumen()

    def test_abgeschaltet_fragt_feld_nicht_ab(self):
        self._dateien()
        an = 'profil = true\nprofil_begriffe = "@/{}.jsonl"'
        k = _zwei(self.o, a=an.format("a"), b=an.format("b"))
        _bauen(k)
        d = Dienst(k)
        self.assertEqual(len(d.suchen("Zauberwort")["treffer"]), 2)
        d.schliessen()
        # gleicher Index, b abgeschaltet: das Feld enthält das Wort noch, wird für b aber nicht abgefragt
        aus = self.o.konfig(ZWEI.format(a=an.format("a"), b="profil = false"), "aus.toml")
        d = Dienst(aus)
        self.assertEqual(_pfade(d, "Zauberwort"), ["Merkblatt Keller.pdf"])
        self.assertEqual(d.index.abfrage.profil, {4.0: ["a"]})
        d.schliessen()
        alle_aus = self.o.konfig(ZWEI.format(a="profil = false", b="profil = false"), "alle.toml")
        d = Dienst(alle_aus)
        self.assertTrue(d.laden())
        felder = []
        echt = idx.Abfrage.feld
        with mock.patch.object(idx.Abfrage, "feld", autospec=True,
                               side_effect=lambda s, f, *a, **kw: felder.append(f) or echt(s, f, *a, **kw)):
            self.assertEqual(d.suchen("Zauberwort")["treffer"], [])
        self.assertTrue(felder)
        self.assertNotIn("profil", felder)
        d.schliessen()

    def test_gleiches_gewicht_wie_bisher(self):
        """Ohne neue Schlüssel und bei gleichem Gewicht überall: Abfrage ohne Filter, Werte wie 0.2.9."""
        k = _zwei(self.o, vorn="[allgemein]\nprofil_gewicht = 2.5\n")
        _bauen(k)
        d = Dienst(k)
        d.laden()
        self.assertEqual((d.index.abfrage.profil, d.index.abfrage.gewichte["profil"]), ({}, 2.5))
        alt = idx.Abfrage(d.index.tantivy, gewichte={"profil": 2.5})
        for frage in ("Merkblatt", "Kellerabdichtung außen", "Dach"):
            neu = d.index.roh(d.index.abfrage.suche(frage), 20)[0]
            bisher = d.index.roh(alt.suche(frage), 20)[0]
            self.assertEqual([(w, x["dok"], x["abschnitt"]) for w, x in neu],
                             [(w, x["dok"], x["abschnitt"]) for w, x in bisher])
        d.schliessen()

    def test_alte_ki_begriffe(self):
        """Sammlungen ohne eigene Einstellung nehmen wie bisher <Datenordner>/ki/begriffe.jsonl, die anderen nicht."""
        k = _zwei(self.o, b="profil = true")
        (k.datenordner / "ki").mkdir(parents=True, exist_ok=True)
        (k.datenordner / "ki" / "begriffe.jsonl").write_text(_begriffe(
            {"dok": "a:0:Merkblatt Keller.pdf", "begriffe": ["Altbegriff"]},
            {"dok": "b:0:Merkblatt Dach.pdf", "begriffe": ["Altbegriff"]}), encoding="utf-8")
        _bauen(k)
        d = Dienst(k)
        self.assertEqual(_pfade(d, "Altbegriff"), ["Merkblatt Keller.pdf"])
        self.assertTrue(Dienst(k)._ki_neuer(0))
        d.schliessen()
        nur_neu = self.o.konfig(ZWEI.format(a="profil = true", b="profil = true"), "neu.toml")
        self.assertFalse(Dienst(nur_neu)._ki_neuer(0), "Hinweis „aufbauen --neu“ nur bei alter Datei")

    def test_neuaufbau_bei_geaenderter_datei(self):
        self._dateien()
        k = _zwei(self.o, a='profil = true\nprofil_begriffe = "@/a.jsonl"')
        _bauen(k)
        d = Dienst(k)
        self.assertEqual(_pfade(d, "Zauberwort"), ["Merkblatt Keller.pdf"])
        meldungen = []
        zahlen = _bauen(k, meldungen)
        self.assertEqual((zahlen["neu"], zahlen["geaendert"]), (0, 0), "Datei unverändert: nichts neu lesen")
        self.assertFalse(any("Begriffe im Profil" in m for m in meldungen))
        self._dateien(a_wort="Hexenwerk")
        meldungen = []
        zahlen = _bauen(k, meldungen)
        self.assertIn("a: Begriffe im Profil geändert, 1 Dateien werden neu gelesen", meldungen)
        self.assertEqual((zahlen["geaendert"], zahlen["unveraendert"]), (1, 1), "nur Sammlung a neu gelesen")
        self.assertEqual(_pfade(d, "Hexenwerk"), ["Merkblatt Keller.pdf"])
        self.assertEqual(_pfade(d, "Zauberwort"), [])
        # Datei fehlt: Warnung, Aufbau ohne Begriffe
        (self.o.wurzel / "a.jsonl").unlink()
        meldungen = []
        _bauen(k, meldungen)
        self.assertTrue(any(m.startswith("Warnung: Begriffsdatei") and "ohne Begriffe" in m for m in meldungen),
                        meldungen)
        self.assertEqual(_pfade(d, "Hexenwerk"), [])
        # Schlüssel entfernt: wieder wie 0.2.9, die Sammlung wird erneut gelesen
        self._dateien()
        _bauen(k)
        ohne = self.o.konfig(ZWEI.format(a="", b=""), "ohne.toml")
        meldungen = []
        _bauen(ohne, meldungen)
        self.assertIn("a: Begriffe im Profil geändert, 1 Dateien werden neu gelesen", meldungen)
        self.assertEqual(_pfade(Dienst(ohne), "Zauberwort"), [])
        d.schliessen()


NUMMERN = '''
[[sammlung]]
name = "normen"
pfade = ["@/normen"]

[[sammlung]]
name = "wissen"
pfade = ["@/wissen"]
'''


def _nummern_sammlung(o):
    """6946 selbst kurz; 13788, Beiblatt 2 und Blatt 3 erwähnen die gesuchte Nummer oft (wie die echten Normen)."""
    o.datei("normen/DIN EN ISO 6946/DIN EN ISO 6946_2018-03.pdf", hilfe.pdf([
        "DIN EN ISO 6946\nMärz 2018\nBauteile Wärmedurchlasswiderstand und Wärmedurchgangskoeffizient"]))
    verweise = "\n".join(f"Abschnitt {n}: Wärmedurchlasswiderstand nach DIN EN ISO 6946, DIN EN ISO 6946 Tabelle {n}"
                         for n in range(1, 9))
    o.datei("wissen/Bauphysik/DIN EN ISO 13788_2013-05.pdf", hilfe.pdf([
        "DIN EN ISO 13788\nMai 2013\nWärme- und feuchtetechnisches Verhalten\n" + verweise]))
    o.datei("normen/DIN 4108/DIN 4108-2_2013-02.pdf", hilfe.pdf([
        "DIN 4108-2\nFebruar 2013\nWärmeschutz Mindestanforderungen"]))
    o.datei("normen/DIN 4108/DIN 4108 Beiblatt 2_2019-06.pdf", hilfe.pdf([
        "DIN 4108 Beiblatt 2\nJuni 2019\nWärmebrücken\n"
        + "\n".join(f"Beispiel {n} erfüllt DIN 4108-2 und DIN 4108-2 Abschnitt 5" for n in range(1, 9))]))
    o.datei("normen/VDI 2035/VDI 2035 Blatt 1_2021-03.pdf", hilfe.pdf([
        "VDI 2035 Blatt 1\nMärz 2021\nSteinbildung in Heizungsanlagen"]))
    o.datei("normen/VDI 2035/VDI 2035 Blatt 3_2014-07.pdf", hilfe.pdf([
        "VDI 2035 Blatt 3\nJuli 2014\nAbgasseitige Korrosion\n"
        + "\n".join(f"Hinweis {n}: siehe VDI 2035 Blatt 1, VDI 2035 Blatt 1 Tabelle {n}" for n in range(1, 9))]))


class TestGenaueNummer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = hilfe.Ordner()
        _nummern_sammlung(cls.o)
        cls.k = cls.o.konfig(NUMMERN)
        _bauen(cls.k)
        cls.d = Dienst(cls.k)

    @classmethod
    def tearDownClass(cls):
        cls.d.schliessen()
        cls.o.aufraeumen()

    def test_6946_vor_13788(self):
        """Fehler 0.2.9: über alle Sammlungen stand DIN EN ISO 13788 (verweist oft auf 6946) auf Platz 1."""
        for frage in ("DIN EN ISO 6946", "din en iso 6946", "ISO 6946", "DIN EN ISO 6946 U-Wert"):
            with self.subTest(frage):
                namen = _pfade(self.d, frage)
                self.assertEqual(namen[0], "DIN EN ISO 6946_2018-03.pdf", namen)
                self.assertIn("DIN EN ISO 13788_2013-05.pdf", namen, "die erwähnende Norm bleibt Treffer")
        namen = _pfade(self.d, "DIN EN ISO 6946", sammlung="wissen")
        self.assertEqual(namen, ["DIN EN ISO 13788_2013-05.pdf"], "ohne die 6946 bleibt die Reihenfolge")

    def test_teil_und_blatt(self):
        self.assertEqual(_pfade(self.d, "DIN 4108-2")[0], "DIN 4108-2_2013-02.pdf")
        self.assertEqual(_pfade(self.d, "DIN 4108 Teil 2")[0], "DIN 4108-2_2013-02.pdf")
        self.assertEqual(_pfade(self.d, "DIN 4108 Beiblatt 2")[0], "DIN 4108 Beiblatt 2_2019-06.pdf")
        self.assertEqual(_pfade(self.d, "VDI 2035 Blatt 1")[0], "VDI 2035 Blatt 1_2021-03.pdf")
        self.assertEqual(_pfade(self.d, "VDI 2035-1")[0], "VDI 2035 Blatt 1_2021-03.pdf")
        self.assertEqual(_pfade(self.d, "VDI 2035 Blatt 3")[0], "VDI 2035 Blatt 3_2014-07.pdf")

    def test_ohne_nummer_unveraendert(self):
        mit = self.d.suchen("Wärmedurchlasswiderstand")["treffer"]
        with mock.patch("dokumentensuche.suche.normnummern", return_value=[]):
            ohne = self.d.suchen("Wärmedurchlasswiderstand")["treffer"]
        self.assertEqual([t["quelle"] for t in mit], [t["quelle"] for t in ohne])


class TestNummernRegel(unittest.TestCase):
    def test_erkennen(self):
        fall = {"DIN EN ISO 6946": (("DIN", "EN", "ISO"), "6946", "", ""),
                "VDI 2035 Blatt 1": (("VDI",), "2035", "1", ""),
                "DIN 4108 Teil 2": (("DIN",), "4108", "2", ""),
                "DIN 4108-8.2022": (("DIN",), "4108", "8", ""),
                "VDI 6023 Blatt 1.1": (("VDI",), "6023", "1.1", ""),
                "DIN 4108 Bbl. 2": (("DIN",), "4108", "", "beiblatt"),
                "DIN EN ISO 7730 Ber 1.2007-06": (("DIN", "EN", "ISO"), "7730", "", "berichtigung"),
                "DIN EN 1264-4 A1": (("DIN", "EN"), "1264", "4", "änderung"),
                "DIN TS 18599-10": (("DIN", "TS"), "18599", "10", "")}
        for text, (reihe, nummer, teil, zusatz) in fall.items():
            with self.subTest(text):
                n = normnummern(text)[0]
                self.assertEqual((n.reihe, n.nummer, n.teil, n.zusatz), (reihe, nummer, teil, zusatz))
        self.assertEqual(normnummern("Heizlast nach Norm"), [])
        self.assertIsNone(eigene_normnummer("180905_DIN-4108-3"), "Nummer nicht am Anfang")

    def test_passt(self):
        def passt(gesucht, eigene):
            return normnummern(gesucht)[0].passt_zu(eigene_normnummer(eigene))
        self.assertTrue(passt("DIN EN ISO 6946", "DIN EN ISO 6946_2018-03-00_DE (1)"))
        self.assertTrue(passt("ISO 6946", "DIN EN ISO 6946"))
        self.assertTrue(passt("DIN EN ISO 6946 Berichtigung", "DIN EN ISO 6946 Berichtigung 1"))
        self.assertTrue(passt("VDI 2035 Blatt 1", "VDI 2035-1"))
        self.assertFalse(passt("DIN EN ISO 6946", "DIN EN ISO 6946 Berichtigung 1"))
        self.assertFalse(passt("DIN EN ISO 6946", "DIN EN ISO 13788"))
        self.assertFalse(passt("DIN 4108-2", "DIN 4108 Beiblatt 2"))
        self.assertFalse(passt("DIN 4108-2", "DIN 4108-3"))
        self.assertFalse(passt("DIN 4108", "DIN 4108-2"))
        self.assertFalse(passt("DIN EN ISO 6946", "EN ISO 6946"), "gesuchte Reihe länger als die eigene")
        self.assertFalse(normnummern("DIN 4108-2")[0].passt_zu(None))

    def test_normensuche_gemischt(self):
        """Treffer der Normensuche (ohne Pfad) und eigene Treffer: genaue Nummer vorn, sonst Reihenfolge wie bisher."""
        eigene = [{"quelle": "D1", "bezeichnung": "DIN EN ISO 13788", "titel": "", "pfad": "/x/DIN EN ISO 13788.pdf"},
                  {"quelle": "D2", "bezeichnung": "", "titel": "Kommentar", "pfad": "/x/Notiz.docx"}]
        fremde = [{"quelle": "N1", "bezeichnung": "DIN EN ISO 6946 Berichtigung 1", "titel": "", "pfad": ""},
                  {"quelle": "N2", "bezeichnung": "DIN EN ISO 6946", "titel": "", "pfad": ""}]
        liste = _mischen(eigene, fremde)
        self.assertEqual([t["quelle"] for t in liste], ["D1", "N1", "D2", "N2"])
        vorn = _genaue_nummer_vor(liste, normnummern("DIN EN ISO 6946"), _treffer_namen)
        self.assertEqual([t["quelle"] for t in vorn], ["N2", "D1", "N1", "D2"])
        self.assertIs(_genaue_nummer_vor(liste, [], _treffer_namen), liste)
        self.assertIs(_genaue_nummer_vor(liste, normnummern("DIN 1946-6"), _treffer_namen), liste)


if __name__ == "__main__":
    unittest.main()
