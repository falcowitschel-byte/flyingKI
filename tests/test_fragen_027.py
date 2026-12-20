# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""0.2.7: Fragenbrücke (eigenes Wortfeld je Abschnitt), Frageform (Fragewörter, Du-Form, gelockerte Abfrage) und
Cross-Encoder je Sammlung (allein, gemischt, aus)."""
import contextlib
import importlib.util
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

import hilfe
from dokumentensuche import cli, fragenbruecke, index as idx, konfig, rerank, suche
from dokumentensuche.aufbau import Aufbau, aktueller_stand
from dokumentensuche.suche import Dienst

NUMPY = importlib.util.find_spec("numpy") is not None
MERKBLATT = "Merkblatt Luftdichtheit.pdf"
BRUECKE = "Undichtigkeit ; Zugluft\nWie merke ich, dass es im Haus zieht?"



def setUpModule():  # noqa: N802 - Name von unittest vorgegeben
    """Diese Tests prüfen Bausteine, die ab 0.2.11 in der Vorgabe aus sind (Bedeutungssuche, Fragenbrücke,
    Nachsortierung „allein“): hier mit den Vorgaben bis 0.2.10."""
    hilfe.alte_vorgaben_an()


def tearDownModule():  # noqa: N802
    hilfe.alte_vorgaben_aus()

def _zeile(datei, abschnitt, text, pruef=None):
    roh = {"datei": datei, "abschnitt": abschnitt, "text": text}
    if pruef is not None:
        roh["pruef"] = pruef
    return json.dumps(roh, ensure_ascii=False)


def _bauen(o, zusatz_recht="", zusatz="", bruecke=(_zeile(MERKBLATT, 0, BRUECKE),)):
    """Testsammlungen mit Fragenbrücke für die Sammlung recht; -> (konfig, dienst, meldungen)."""
    hilfe.normsammlung(o)
    hilfe.projekte(o)
    o.datei("bruecke.jsonl", "\n".join(bruecke) + "\n")
    text = zusatz + hilfe.KONFIG.replace('klasse = "oeffentlich"\nklassen',
                                         f'klasse = "oeffentlich"\nfragenbruecke = "@/bruecke.jsonl"\n{zusatz_recht}'
                                         'klassen', 1)
    k = o.konfig(text)
    meldungen = []
    Aufbau(k, melden=meldungen.append).ausfuehren(neu=True)
    return k, Dienst(k), meldungen


class TestFormat(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def test_laden_und_pruefwert(self):
        pfad = self.o.datei("b.jsonl", "\n".join([
            _zeile("a\\b.pdf", 0, "Begriff"),
            _zeile("a/b.pdf", 1, "x" * (fragenbruecke.MAX_ZEICHEN + 50)),
            _zeile("a/b.pdf", 2, "alt", pruef=fragenbruecke.pruefwert("anderer Text")),
            _zeile("a/b.pdf", 3, ""),
            '{"datei": "a/b.pdf"}', "kein json", _zeile("a/b.pdf", -1, "negativ"), "",
            '{"datei": "x", "abschnitt": 1, "text": "' + "y" * fragenbruecke.MAX_ZEILE + '"}']))
        b = fragenbruecke.laden(pfad)
        self.assertEqual(b.fehlerhaft, 4)
        self.assertEqual(b.text("a/b.pdf", 0, "egal"), "Begriff", "Backslash wird zu /")
        self.assertEqual(len(b.text("a/b.pdf", 1, "egal")), fragenbruecke.MAX_ZEICHEN)
        self.assertEqual(b.text("a/b.pdf", 2, "neuer Text"), "", "Prüfwert passt nicht: veraltet")
        self.assertEqual(b.text("a/b.pdf", 2, "anderer Text"), "alt")
        self.assertEqual(b.text("a/b.pdf", 3, "x"), "", "leerer Text gilt als fehlend")
        self.assertEqual(b.text("fehlt.pdf", 0, "x"), "")
        self.assertEqual((b.verwendet, b.veraltet), (3, 1))
        self.assertEqual(len(b.summe), 64)
        with self.assertRaises(fragenbruecke.BrueckeFehler):
            fragenbruecke.laden(self.o.wurzel / "gibt-es-nicht.jsonl")

    def test_konfiguration(self):
        k = self.o.konfig('[allgemein]\nnachsortierung = "gemischt"\nlocker_unter = 5\n'
                          '[[sammlung]]\nname = "a"\npfade = ["@/a"]\nfragenbruecke = "@/b.jsonl"\n'
                          'fragenbruecke_gewicht = 1.5\nfragenbruecke_bedeutung = false\nnachsortierung = "aus"\n'
                          '[[sammlung]]\nname = "b"\npfade = ["@/b"]\n')
        self.assertEqual(k.hinweise, [], "neue Schlüssel sind bekannt")
        a, b = k.sammlungen
        self.assertTrue(a.fragenbruecke.endswith("b.jsonl"))
        self.assertEqual((a.fragenbruecke_gewicht, a.fragenbruecke_bedeutung, a.nachsortierung), (1.5, False, "aus"))
        self.assertEqual((b.fragenbruecke, b.fragenbruecke_gewicht, b.nachsortierung), ("", 0.5, ""))
        self.assertEqual((k.nachsortierung, k.locker_unter), ("gemischt", 5))
        self.assertEqual(k.nachsortierung_fuer(["a"]), "aus")
        self.assertEqual(k.nachsortierung_fuer(["b"]), "gemischt", "ohne eigene Einstellung: [allgemein]")
        self.assertEqual(k.nachsortierung_fuer(None), "gemischt", "verschiedene Einstellungen: gemischt")
        self.assertEqual(k.bruecke_gewichte(), {"a": 1.5})
        vorgabe = self.o.konfig('[[sammlung]]\nname = "a"\npfade = ["@/a"]\n', "v.toml")
        self.assertEqual((vorgabe.nachsortierung, vorgabe.locker_unter), ("allein", 0))
        self.assertEqual(vorgabe.nachsortierung_fuer(None), "allein")
        aus = self.o.konfig('[bausteine]\nfragenbruecke = false\n[[sammlung]]\nname = "a"\npfade = ["@/a"]\n'
                            'fragenbruecke = "@/b.jsonl"\n', "aus.toml")
        self.assertEqual(aus.bruecke_gewichte(), {}, "Baustein aus")
        self.assertIsNone(fragenbruecke.signatur(aus, aus.sammlungen[0]))
        for falsch, meldung in (('nachsortierung = "immer"', "nachsortierung"),
                                ("fragenbruecke_gewicht = 11", "fragenbruecke_gewicht"),
                                ('fragenbruecke_gewicht = "viel"', "fragenbruecke_gewicht")):
            with self.assertRaisesRegex(konfig.KonfigFehler, meldung):
                self.o.konfig(f'[[sammlung]]\nname = "a"\npfade = ["@/a"]\n{falsch}\n', "f.toml")
        with self.assertRaisesRegex(konfig.KonfigFehler, "nachsortierung"):
            self.o.konfig('[allgemein]\nnachsortierung = "x"\n[[sammlung]]\nname = "a"\npfade = ["@/a"]\n', "g.toml")


class TestFragenbruecke(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def test_finden_erklaeren_nie_anzeigen(self):
        _, d, meldungen = _bauen(self.o)
        self.assertTrue(d.laden())
        self.assertTrue(d.index.mit_bruecke())
        r = d.suchen("Undichtigkeit")
        self.assertTrue(r["treffer"], meldungen)
        erste = r["treffer"][0]
        self.assertTrue(erste["pfad"].endswith(MERKBLATT))
        self.assertIn("undichtigkeit: nur im Wortfeld der Fragenbrücke", erste["gefunden_ueber"])
        ohne_frage = json.dumps({k: v for k, v in r.items() if k != "frage"}, ensure_ascii=False)
        self.assertNotIn("Zugluft", ohne_frage, "Text der Fragenbrücke erscheint nie in der Antwort")
        self.assertNotIn("Zugluft", json.dumps(d.lesen(erste["quelle"]), ensure_ascii=False))
        # Ohne Fragenbrücke kein Treffer für dieses Wort
        leer = d.suchen("Undichtigkeit", sammlung="normen")
        self.assertFalse(leer["treffer"])

    def test_gewicht_null_und_mehrere_gewichte(self):
        _, d, _ = _bauen(self.o, "fragenbruecke_gewicht = 0\n")
        self.assertFalse(d.suchen("Undichtigkeit")["treffer"], "Gewicht 0: Feld wirkt nicht")
        a = idx.Abfrage(d.index.tantivy, gewichte=None, bruecke={"recht": 0.5, "normen": 1.0})
        teile = a._bruecke("Undichtigkeit")
        self.assertEqual(len(teile), 2, "je Gewicht eine Teilabfrage mit Sammlungsfilter")
        self.assertEqual(a._bruecke("…"), [], "ohne Wort: keine Teilabfrage")
        self.assertEqual(idx.Abfrage(d.index.tantivy)._bruecke("Undichtigkeit"), [])

    def test_aenderung_liest_sammlung_neu(self):
        k, d, _ = _bauen(self.o)
        self.o.datei("bruecke.jsonl", _zeile(MERKBLATT, 0, "Blähdach Wärmepumpe") + "\n")
        meldungen = []
        z = Aufbau(k, melden=meldungen.append).ausfuehren()
        self.assertEqual(z["geaendert"], 3, "alle drei Dateien der Sammlung recht")
        self.assertEqual(z["fragenbruecke"], 1)
        self.assertTrue(any("Fragenbrücke geändert" in m for m in meldungen))
        d = Dienst(k)
        self.assertTrue(d.suchen("Blähdach")["treffer"])
        self.assertFalse(d.suchen("Undichtigkeit")["treffer"])
        # unverändert: nichts neu gelesen
        self.assertEqual(Aufbau(k, melden=lambda _t: None).ausfuehren()["geaendert"], 0)
        # Datei verschwindet: Warnung, Sammlung ohne Fragenbrücke neu gelesen
        (self.o.wurzel / "bruecke.jsonl").unlink()
        meldungen.clear()
        z = Aufbau(k, melden=meldungen.append).ausfuehren()
        self.assertTrue(any("ohne Fragenbrücke" in m for m in meldungen), meldungen)
        self.assertEqual(z["geaendert"], 3)
        self.assertFalse(Dienst(k).suchen("Blähdach")["treffer"])

    def test_veraltete_und_fehlerhafte_eintraege_melden(self):
        _, d, meldungen = _bauen(self.o, bruecke=(_zeile(MERKBLATT, 0, BRUECKE, pruef="0" * 16), "kaputt"))
        self.assertTrue(any("passen nicht mehr" in m for m in meldungen), meldungen)
        self.assertTrue(any("1 Zeilen" in m for m in meldungen), meldungen)
        self.assertFalse(d.suchen("Undichtigkeit")["treffer"])

    def test_alter_index_ohne_feld(self):
        hilfe.normsammlung(self.o)
        hilfe.projekte(self.o)
        k = self.o.konfig(hilfe.KONFIG)
        alt = idx.schema
        with mock.patch.object(idx, "schema", return_value=alt(False)):
            Aufbau(k, melden=lambda _t: None).ausfuehren(neu=True)
        stand = aktueller_stand(k.datenordner)
        d = Dienst(k)
        self.assertTrue(d.suchen("Luftdichtheit")["treffer"], "Index bis 0.1.1 bleibt nutzbar")
        self.assertFalse(d.index.mit_bruecke())
        self.o.datei("recht/Neu.pdf", hilfe.pdf(["Neues Merkblatt Schimmel"]))
        Aufbau(k, melden=lambda _t: None).ausfuehren()
        self.assertEqual(aktueller_stand(k.datenordner), stand, "ohne Fragenbrücke: nur nachgeführt")
        self.assertTrue(Dienst(k).suchen("Schimmel")["treffer"])
        # jetzt mit Fragenbrücke: Neubau mit Feld
        self.o.datei("bruecke.jsonl", _zeile(MERKBLATT, 0, BRUECKE) + "\n")
        k2 = self.o.konfig(hilfe.KONFIG.replace('klasse = "oeffentlich"\nklassen',
                                                'klasse = "oeffentlich"\nfragenbruecke = "@/bruecke.jsonl"\nklassen', 1))
        meldungen = []
        Aufbau(k2, melden=meldungen.append).ausfuehren()
        self.assertTrue(any("neu gebaut" in m for m in meldungen), meldungen)
        self.assertNotEqual(aktueller_stand(k2.datenordner), stand)
        self.assertTrue(Dienst(k2).suchen("Undichtigkeit")["treffer"])

    def test_abschnitte_ausgeben(self):
        k, _, _ = _bauen(self.o, bruecke=())
        umgebung = mock.patch.dict(os.environ, {"DOKUMENTENSUCHE_HOME": str(self.o.daten)})
        umgebung.start()
        self.addCleanup(umgebung.stop)
        ziel = self.o.wurzel / "abschnitte.jsonl"
        fehler = io.StringIO()
        with contextlib.redirect_stderr(fehler):
            rc = cli.main(["--konfig", k.quelle, "abschnitte", "--sammlung", "recht", "--ausgabe", str(ziel)])
        self.assertEqual(rc, 0, fehler.getvalue())
        self.assertIn("Abschnitte nach", fehler.getvalue())
        zeilen = [json.loads(z) for z in ziel.read_text(encoding="utf-8").splitlines()]
        dateien = {z["datei"] for z in zeilen}
        self.assertIn(MERKBLATT, dateien)
        self.assertTrue(all(z["datei"].count("/") <= 1 for z in zeilen), "Pfad relativ zur Sammlung")
        merkblatt = next(z for z in zeilen if z["datei"] == MERKBLATT)
        self.assertEqual(merkblatt["pruef"], fragenbruecke.pruefwert(merkblatt["text"]))
        # Rundweg: Eintrag mit Prüfwert aus der Ausgabe wird verwendet
        self.o.datei("bruecke.jsonl", _zeile(MERKBLATT, merkblatt["abschnitt"], BRUECKE, merkblatt["pruef"]) + "\n")
        z = Aufbau(k, melden=lambda _t: None).ausfuehren()
        self.assertEqual(z["fragenbruecke"], 1)
        self.assertTrue(Dienst(k).suchen("Undichtigkeit")["treffer"])
        aus = io.StringIO()
        with contextlib.redirect_stdout(aus):
            self.assertEqual(cli.main(["--konfig", k.quelle, "abschnitte", "--sammlung", "recht"]), 0)
        self.assertEqual(len(aus.getvalue().splitlines()), len(zeilen))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--konfig", k.quelle, "abschnitte", "--sammlung", "gibtsnicht"]), 2)

    def test_abschnitte_ohne_index(self):
        k = self.o.konfig('[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        dienst, ziel = Dienst(k), io.StringIO()
        with self.assertRaisesRegex(ValueError, "aufbauen"):
            fragenbruecke.ausgeben(dienst, "a", ziel)

    @unittest.skipUnless(NUMPY, "numpy fehlt (Extra semantik)")
    def test_bedeutung_mit_und_ohne_bruecke(self):
        from dokumentensuche import bedeutung
        from test_bedeutung import Ersatz
        ersatz = Ersatz()
        texte = []
        einbetten = ersatz.einbetten

        def merken(t, frage=False):
            texte.extend(t)
            return einbetten(t, frage)
        ersatz.einbetten = merken
        with mock.patch.object(bedeutung, "lokal_modell", return_value=ersatz), \
                mock.patch.object(bedeutung, "netz_modell", return_value=None), \
                mock.patch.object(bedeutung, "verfuegbar", return_value=True):
            k, _, _ = _bauen(self.o)
            self.assertTrue(any("Zugluft" in t for t in texte), "Brücke in der Einbettung")
            texte.clear()
            k2 = self.o.konfig(Path(k.quelle).read_text(encoding="utf-8").replace(
                'fragenbruecke = "', 'fragenbruecke_bedeutung = false\nfragenbruecke = "', 1), "k2.toml")
            z = Aufbau(k2, melden=lambda _t: None).ausfuehren()
            self.assertEqual(z["bedeutung"]["dokumente"], 3, "Umschalten bettet die Sammlung neu ein")
            self.assertTrue(texte)
            self.assertFalse(any("Zugluft" in t for t in texte))


class TestFrageform(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def test_fragewoerter_und_du_form(self):
        worte = [w.lower() for w in idx.begriffe("Warum musst du die Dämmung prüfen, bevor du dämmst?")]
        self.assertEqual(worte, ["musst", "dämmung", "prüfen", "dämmst"])
        self.assertEqual(idx.begriffe("warum du"), ["warum", "du"], "nur Füllwörter: alle behalten")
        self.assertNotIn("dass", idx.suchterme("Woran erkenne ich, dass Tauwasser entsteht?"))

    def test_baustein_fragewoerter_aus(self):
        self.addCleanup(idx.fragewoerter_weglassen, True)
        k = self.o.konfig(hilfe.KONFIG + "\n[bausteine]\nfragewoerter = false\n")
        Dienst(k)
        self.assertIn("warum", [w.lower() for w in idx.begriffe("Warum Dämmung prüfen")])
        Dienst(self.o.konfig(hilfe.KONFIG, "k1.toml"))
        self.assertNotIn("warum", [w.lower() for w in idx.begriffe("Warum Dämmung prüfen")])

    def test_gelockerte_abfrage_hinter_strengen(self):
        k, d = hilfe.alles(self.o, "[allgemein]\nlocker_unter = 20\n")
        frage = "Tauwasser Glaser Feuchteschutz Luftdichtheit"
        r = d.suchen(frage, anzahl=10, vorausschau=False)
        pfade = [t["pfad"] for t in r["treffer"]]
        self.assertTrue(pfade[0].endswith("DIN 4108-3_2018-10.pdf"), pfade)
        self.assertTrue(any(p.endswith(MERKBLATT) for p in pfade), "gelockerte Abfrage ergänzt")
        stufen, gesamt = d.index.suchen_stufen(frage, locker_unter=20)
        self.assertTrue(stufen[0] and stufen[1])
        self.assertEqual(gesamt, len(stufen[0]) + len(stufen[1]))
        streng, _ = d.index.suchen(frage)
        self.assertEqual(len(streng), len(stufen[0]), "ohne locker_unter nur streng")
        self.assertEqual(d.index.suchen_stufen("Luftdichtheit", locker_unter=20)[0][1], [], "ein Begriff: nichts")
        k0 = self.o.konfig(hilfe.KONFIG, "k0.toml")
        pfade0 = [t["pfad"] for t in Dienst(k0).suchen(frage, anzahl=10, vorausschau=False)["treffer"]]
        self.assertFalse(any(p.endswith(MERKBLATT) for p in pfade0), "Vorgabe locker_unter = 0: aus")


class TestNachsortierung(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()

    def _dienst(self, zusatz):
        hilfe.normsammlung(self.o)
        hilfe.projekte(self.o)
        k = self.o.konfig(zusatz + hilfe.KONFIG.replace('name = "normen"\n', 'name = "normen"\n'
                                                       'nachsortierung = "aus"\n', 1))
        Aufbau(k, melden=lambda _t: None).ausfuehren(neu=True)
        return Dienst(k)

    def test_je_sammlung(self):
        d = self._dienst('[allgemein]\nnachsortierung = "allein"\n')
        aufrufe = []

        def umordnen(frage, treffer, ordner, faeden=4, rein=False, genau=False):
            aufrufe.append(rein)
            return list(reversed(treffer)), True
        modus = {"modus": "stark", "stufe": "pc", "hinweis": "Nachsortierung erlaubt", "reranker_erlaubt": True,
                 "faeden": 1, "kandidaten": 40}
        with mock.patch.object(rerank, "umordnen", umordnen), \
                mock.patch.object(suche.leistung, "modus", return_value=dict(modus)), \
                mock.patch.object(Dienst, "reranker_ordner", return_value="modell"):
            r = d.suchen("Wärmeschutz", sammlung="normen")
            self.assertEqual(aufrufe, [], "normen: aus")
            self.assertFalse(r["nachsortiert"])
            self.assertIn("ohne Cross-Encoder", r["hinweis"])
            r = d.suchen("Wärmeschutz", sammlung="recht")
            self.assertTrue(r["nachsortiert"])
            self.assertEqual(len(aufrufe), 1, "recht: Vorgabe allein")
            self.assertNotIn("ohne Cross-Encoder", r["hinweis"])
            d.suchen("Wärmeschutz")
            self.assertEqual(len(aufrufe), 2, "alle Sammlungen, verschiedene Einstellungen: gemischt")
            self.assertFalse(aufrufe[-1], "gemischt: rein=False")
            d.suchen("Wärmeschutz", sammlung="recht", genau=False)
            self.assertEqual(len(aufrufe), 2, "genau=False schaltet ab")


if __name__ == "__main__":
    unittest.main()
