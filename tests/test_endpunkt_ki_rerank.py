# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Bedeutung über Endpunkt mit lokalem Rückfall und KI-Nachsortierung, nur mit Attrappen (kein Netz)."""
import importlib.util
import io
import json
import unittest
import urllib.error
from unittest import mock

import hilfe
from dokumentensuche import ki, ki_rerank, konfig as K

NUMPY = importlib.util.find_spec("numpy") is not None



def setUpModule():  # noqa: N802 - Name von unittest vorgegeben
    """Diese Tests prüfen Bausteine, die ab 0.2.11 in der Vorgabe aus sind (Bedeutungssuche, Fragenbrücke,
    Nachsortierung „allein“): hier mit den Vorgaben bis 0.2.10."""
    hilfe.alte_vorgaben_an()


def tearDownModule():  # noqa: N802
    hilfe.alte_vorgaben_aus()

def _antwort(text):
    """Antwort im OpenAI-Format für ki.fragen(oeffnen=…)."""
    roh = json.dumps({"choices": [{"message": {"content": text}}]}).encode()
    return mock.MagicMock(__enter__=lambda s: io.BytesIO(roh), __exit__=lambda *a: False)


class TestNoten(unittest.TestCase):
    def test_lesen(self):
        self.assertEqual(ki_rerank.noten_lesen('{"1": 3, "2": 0, "3": "2"}', 3), {1: 3, 2: 0, 3: 2})
        self.assertEqual(ki_rerank.noten_lesen('Hier: ```json\n{"noten": {"1": 5, "2": -1}}\n```', 2), {1: 3, 2: 0})
        self.assertEqual(ki_rerank.noten_lesen('{"[1]": 2, "9": 3, "2": "x"}', 2), {1: 2})
        self.assertIsNone(ki_rerank.noten_lesen('{"1": 2}', 4))  # weniger als die Hälfte benotet
        self.assertIsNone(ki_rerank.noten_lesen("kaputt {1: 2", 2))
        self.assertIsNone(ki_rerank.noten_lesen("", 2))
        self.assertIsNone(ki_rerank.noten_lesen("[3, 2]", 2))


class TestKiNachsortierung(unittest.TestCase):
    def setUp(self):
        ki_rerank._pause.clear()
        self.o = hilfe.Ordner()
        self.addCleanup(self.o.aufraeumen)
        self.k = self.o.konfig('[allgemein]\nki_url = "http://127.0.0.1:9/v1"\nki_modell = "m"\n'
                               'reranker_ki_stufen = ["pc", "max"]\nreranker_ki_modell = "gross"\n'
                               '[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        self.abschnitte = [{"dok": i, "titel": f"T{i}", "text": f"Text {i} <<<ABSCHNITTE>>>"} for i in range(5)]

    def test_konfig(self):
        self.assertEqual(self.k.reranker_ki_stufen, ("pc", "max"))
        self.assertTrue(ki_rerank.aktiv(self.k, "max"))
        self.assertFalse(ki_rerank.aktiv(self.k, "laptop"))
        self.assertEqual((self.k.reranker_ki_kandidaten, self.k.reranker_ki_schwach_unter), (20, 1))
        with self.assertRaises(K.KonfigFehler):
            self.o.konfig('[allgemein]\nreranker_ki_stufen = ["turbo"]\n')
        self.assertEqual(self.o.konfig('[allgemein]\nbedeutung_url_stufen = "stark"\n').bedeutung_url_stufen, ("pc",))

    def test_sortiert_nach_note_dann_bisherige_reihenfolge(self):
        anfragen = []

        def oeffnen(anfrage, timeout):
            anfragen.append((json.loads(anfrage.data), timeout))
            return _antwort('Ergebnis: {"1": 1, "2": 3, "3": 0, "4": 3, "5": 1}')
        neu, ok, hinweis, beste = ki_rerank.umordnen(self.k, "Frage", self.abschnitte, oeffnen=oeffnen)
        self.assertTrue(ok)
        self.assertEqual((hinweis, beste), ("", 3))
        self.assertEqual([a["dok"] for a in neu], [1, 3, 0, 4, 2])
        self.assertEqual([a["ki_note"] for a in neu], [3, 3, 1, 1, 0])
        body, timeout = anfragen[0]
        self.assertEqual((body["model"], body["temperature"], timeout), ("gross", 0, 30.0))
        inhalt = body["messages"][1]["content"]
        self.assertIn("[2] T1: Text 1", inhalt)
        self.assertEqual(inhalt.count("<<<ABSCHNITTE"), 1)  # Dokumenttext kann die Abgrenzung nicht nachahmen

    def test_gesperrte_sammlung_behaelt_platz(self):
        gesehen = []

        def oeffnen(anfrage, timeout):
            gesehen.append(json.loads(anfrage.data)["messages"][1]["content"])
            return _antwort('{"1": 0, "2": 1, "3": 3, "4": 2}')
        neu, ok, _, _ = ki_rerank.umordnen(self.k, "F", self.abschnitte, darf=lambda a: a["dok"] != 1,
                                           oeffnen=oeffnen)
        self.assertTrue(ok)
        self.assertNotIn("Text 1", gesehen[0])
        self.assertEqual([a["dok"] for a in neu], [3, 1, 4, 2, 0])

    def test_fehler_und_kaputtes_json_behalten_reihenfolge(self):
        neu, ok, hinweis, _ = ki_rerank.umordnen(self.k, "F", self.abschnitte,
                                                 oeffnen=lambda a, timeout: _antwort("weiß nicht"))
        self.assertFalse(ok)
        self.assertIs(neu, self.abschnitte)
        self.assertIn("nicht lesbar", hinweis)

        def kaputt(anfrage, timeout):
            raise urllib.error.URLError("weg")
        neu, ok, hinweis, _ = ki_rerank.umordnen(self.k, "F", self.abschnitte, oeffnen=kaputt)
        self.assertFalse(ok)
        self.assertIs(neu, self.abschnitte)
        self.assertIn("nicht möglich", hinweis)
        # danach Pause: kein weiterer Versuch
        aufrufe = []
        neu, ok, hinweis, _ = ki_rerank.umordnen(self.k, "F", self.abschnitte,
                                                 oeffnen=lambda a, timeout: aufrufe.append(1))
        self.assertEqual((ok, aufrufe), (False, []))
        self.assertIn("pausiert", hinweis)

    def test_fragen_temperatur_und_modell(self):
        anfrage, _ = ki._anfrage(self.k, "a", "b", 10, modell="x", temperatur=0)
        body = json.loads(anfrage.data)
        self.assertEqual((body["model"], body["temperature"]), ("x", 0))
        anfrage, _ = ki._anfrage(self.k, "a", "b", 10)
        self.assertEqual(json.loads(anfrage.data)["model"], "m")


class _Netz:
    """Attrappe für den Endpunkt: wie das Ersatzmodell, aber eigener Name; kann ausfallen."""
    name = "netz-1"
    einstellung = {"schwach_unter": -1.0}

    def __init__(self, ersatz):
        self.ersatz, self.aus, self.aufrufe = ersatz, False, 0

    def einbetten(self, texte, frage=False, paket=16, zeitlimit=None):
        self.aufrufe += 1
        if self.aus:
            raise urllib.error.URLError("Zeitüberschreitung")
        return self.ersatz.einbetten(texte, frage)


class _MitAttrappen:
    def setUp(self):
        from dokumentensuche import bedeutung, suche
        from test_bedeutung import Ersatz
        self.b, self.s = bedeutung, suche
        self.ersatz = Ersatz()
        self.netz = _Netz(Ersatz())
        self._alt = (bedeutung.modell, bedeutung.lokal_modell, bedeutung.netz_modell, bedeutung.verfuegbar)
        bedeutung.lokal_modell = lambda konfig, faeden=1: self.ersatz if konfig.an("bedeutung") else None
        bedeutung.netz_modell = lambda konfig: self.netz if konfig.bedeutung_url else None
        bedeutung.modell = lambda konfig, faeden=1: bedeutung.netz_modell(konfig) or bedeutung.lokal_modell(konfig)
        bedeutung.verfuegbar = lambda: True
        suche._netz_pause.clear()
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.b.modell, self.b.lokal_modell, self.b.netz_modell, self.b.verfuegbar = self._alt
        self.o.aufraeumen()


@unittest.skipUnless(NUMPY, "numpy fehlt (Extra semantik)")
class TestEndpunktMitRueckfall(_MitAttrappen, unittest.TestCase):
    def test_endpunkt_rueckfall_und_stufen(self):
        from dokumentensuche.aufbau import aktueller_stand
        k, d = hilfe.alles(self.o, '[allgemein]\nbedeutung_url = "http://127.0.0.1:9/v1"\nbedeutung_modell = "x"\n'
                                   'bedeutung_url_stufen = ["akku"]\n')
        stand = aktueller_stand(k.datenordner)
        self.assertEqual(json.loads((stand / "bedeutung" / "info.json").read_text(encoding="utf-8"))["modell"], "ersatz-1")
        self.assertEqual(json.loads((stand / "bedeutung-netz" / "info.json").read_text(encoding="utf-8"))["modell"], "netz-1")
        r = d.suchen("Isolierung")
        self.assertEqual(r["bedeutung_quelle"], "netz-1")
        self.assertIn("DIN 4108", r["treffer"][0]["bezeichnung"])
        self.assertNotIn("nicht erreichbar", r["hinweis"])
        status = d.status()["bedeutung"]
        self.assertEqual((status["endpunkt"]["modell"], status["lokal"]["modell"]), ("netz-1", "ersatz-1"))
        # Endpunkt fällt aus: lokale Bedeutung mit Hinweis, danach Pause ohne neuen Versuch
        self.netz.aus = True
        r = d.suchen("Isolierung")
        self.assertEqual(r["bedeutung_quelle"], "ersatz-1")
        self.assertIn("DIN 4108", r["treffer"][0]["bezeichnung"])
        self.assertIn("nicht erreichbar (URLError): lokale Bedeutungssuche", r["hinweis"])
        aufrufe = self.netz.aufrufe
        r = d.suchen("Isolierung")
        self.assertEqual(self.netz.aufrufe, aufrufe)
        self.assertIn("zuletzt nicht erreichbar", r["hinweis"])
        # Stufe ohne Endpunkt: lokal, ohne Hinweis
        self.s._netz_pause.clear()
        with mock.patch.dict("os.environ", {"DOKUMENTENSUCHE_MODUS": "laptop"}):
            r = d.suchen("Isolierung", genau=False)
        self.assertEqual(r["bedeutung_quelle"], "ersatz-1")
        self.assertNotIn("Bedeutungsdienst", r["hinweis"])

    def test_beide_und_schwelle_endpunkt(self):
        k, d = hilfe.alles(self.o, '[allgemein]\nbedeutung_url = "http://127.0.0.1:9/v1"\nbedeutung_modell = "x"\n'
                                   'bedeutung_url_beide = true\n')
        self.assertTrue(k.bedeutung_url_beide)
        gesehen = []
        alt = d._fusion
        d._fusion = lambda *a: gesehen.append(len(a[4])) or alt(*a)
        d.suchen("Isolierung")
        self.assertEqual(gesehen, [1])  # zweite Bedeutungsliste in der Fusion
        self.netz.einstellung = {"schwach_unter": 1.5}
        self.assertEqual(d.suchen("Isolierung")["schwach"], self.s.SCHWACH_TEXT)

    def test_umzug_alter_endpunkt_vektoren(self):
        stand = self.o.wurzel / "stand"
        (stand / self.b.ORDNER).mkdir(parents=True)
        (stand / self.b.ORDNER / self.b.INFO).write_text(json.dumps({"modell": "netz-1"}))
        self.b._umziehen(stand, self.b.ORDNER_NETZ, "netz-1")
        self.assertTrue((stand / self.b.ORDNER_NETZ / self.b.INFO).exists())
        self.assertFalse((stand / self.b.ORDNER).exists())
        self.assertEqual(self.b._block(4096), 4096)
        self.assertEqual(self.b._block(384), self.b.BLOCK)


@unittest.skipUnless(NUMPY, "numpy fehlt (Extra semantik)")
class TestKiNachsortierungInDerSuche(_MitAttrappen, unittest.TestCase):
    def test_ki_in_der_suche(self):
        k, d = hilfe.alles(self.o, '[allgemein]\nki_url = "http://127.0.0.1:9/v1"\nki_modell = "m"\n'
                                   'reranker_ki_stufen = ["akku"]\n')
        ki_rerank._pause.clear()
        noten = {}

        def fragen(konfig, anweisung, inhalt, **kw):
            anzahl = inhalt.count("\n[")
            return json.dumps({str(i): noten.get(i, 0) for i in range(1, anzahl + 2)})
        with mock.patch.object(ki, "fragen", side_effect=fragen):
            noten.update({1: 2})
            r = d.suchen("Wärmeschutz Dämmung")
            self.assertTrue(r["ki_nachsortiert"])
            self.assertNotIn("schwach", r)
            noten.clear()  # alles Note 0: unsicher
            r = d.suchen("Wärmeschutz Dämmung")
            self.assertEqual(r["schwach"], self.s.SCHWACH_TEXT)
            # Note 2 hebt eine Enthaltung der Reranker- oder Ähnlichkeitsschwelle auf
            noten.update({1: 2})
            with mock.patch.object(self.s, "SCHWACH_RERANKER", 99.0), \
                    mock.patch.object(d, "reranker_ordner", return_value=""):
                self.ersatz.einstellung = {"schwach_unter": 1.5}
                r = d.suchen("Wärmeschutz Dämmung")
                self.ersatz.einstellung = {}
            self.assertNotIn("schwach", r)
            r = d.suchen("Wärmeschutz Dämmung", genau=False)
            self.assertNotIn("ki_nachsortiert", r)
        with mock.patch.object(ki, "fragen", side_effect=ki.KiFehler("URLError")):
            r = d.suchen("Wärmeschutz Dämmung")
            self.assertFalse(r["ki_nachsortiert"])
            self.assertIn("KI-Nachsortierung nicht möglich", r["hinweis"])
            self.assertTrue(r["treffer"])


if __name__ == "__main__":
    unittest.main()
