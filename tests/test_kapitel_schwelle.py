# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""0.1.1 Nachtrag: Kapitelüberschriften je Abschnitt, Enthaltung über die Ähnlichkeit (schwach_unter),
lange Eingaben ohne alleinige Nachsortierung, Reranker-Pakete nach Länge."""
import importlib.util
import json
import types
import unittest

import hilfe
from dokumentensuche import rerank, text

NUMPY = importlib.util.find_spec("numpy") is not None



def setUpModule():  # noqa: N802 - Name von unittest vorgegeben
    """Diese Tests prüfen Bausteine, die ab 0.2.11 in der Vorgabe aus sind (Bedeutungssuche, Fragenbrücke,
    Nachsortierung „allein“): hier mit den Vorgaben bis 0.2.10."""
    hilfe.alte_vorgaben_an()


def tearDownModule():  # noqa: N802
    hilfe.alte_vorgaben_aus()

class TestKapitel(unittest.TestCase):
    def test_ueberschrift(self):
        self.assertEqual(text.ueberschrift("Seite 276 4.14.1. Anwendungsbereich und Umfang"),
                         "4.14.1. Anwendungsbereich und Umfang")
        self.assertEqual(text.ueberschrift("3.5. Sanktionsvorschriften"), "3.5. Sanktionsvorschriften")
        self.assertEqual(text.ueberschrift("4.2.1 Allgemeines"), "4.2.1 Allgemeines")
        self.assertEqual(text.ueberschrift("13b.2. Bauleistungen"), "13b.2. Bauleistungen")
        for keine in ("2.1. Rechnungsarten ........................ 4",  # Inhaltsverzeichnis
                      "1.000 Euro nicht übersteigt",  # Betrag
                      "12 Die Rechnung muss enthalten",  # Randnummer
                      "2.2. Leistungen nach Satz 1,",  # Satzteil
                      "Abschnitt 3a.1 Absatz 3"):
            self.assertEqual(text.ueberschrift(keine), "", keine)

    def test_kapitel_je_abschnitt(self):
        teile = ["Einleitung ohne Gliederung",
                 "1.1. Erstes Kapitel\nText eins",
                 "weiter im ersten Kapitel " * 10 + "\n1.2. Zweites Kapitel\nText",
                 "noch im zweiten",
                 "2.1. Drittes Kapitel\nText"]
        self.assertEqual(text.kapitel(teile), ["", "1.1. Erstes Kapitel", "1.1. Erstes Kapitel",
                                               "1.2. Zweites Kapitel", "2.1. Drittes Kapitel"])

    def test_zu_wenig_ueberschriften(self):
        # nur eine zitierte Nummer: kein gegliedertes Dokument
        self.assertEqual(text.kapitel(["2.2.4 Kleinbetragsrechnungen", "Text", "Text"]), ["", "", ""])


class TestRerankPakete(unittest.TestCase):
    def test_reihenfolge_bleibt(self):
        texte = [("x" * (n % 7 + 1)) + f" {n}" for n in range(20)]
        sitzung = types.SimpleNamespace(
            get_inputs=lambda: [types.SimpleNamespace(name="input_ids")],
            run=lambda _, feed: [__import__("numpy").array([[float(z[1])] for z in feed["input_ids"]])])
        tok = types.SimpleNamespace(encode_batch=lambda paare: [
            types.SimpleNamespace(ids=[0, int(t.split()[-1])], attention_mask=[1, 1], type_ids=[0, 0])
            for _, t in paare])
        if importlib.util.find_spec("numpy") is None:
            self.skipTest("numpy fehlt")
        self.assertEqual(rerank.bewerten(sitzung, tok, "f", texte), [float(n) for n in range(20)])


@unittest.skipUnless(NUMPY, "numpy fehlt (Extra semantik)")
class TestSchwelleUndLang(unittest.TestCase):
    def setUp(self):
        from dokumentensuche import bedeutung
        from test_bedeutung import Ersatz
        self.b = bedeutung
        self.ersatz = Ersatz()
        self._alt = (bedeutung.modell, bedeutung.lokal_modell, bedeutung.netz_modell, bedeutung.verfuegbar)
        bedeutung.modell = lambda konfig, faeden=1: self.ersatz if konfig.an("bedeutung") else None
        bedeutung.lokal_modell = bedeutung.modell
        bedeutung.netz_modell = lambda konfig: None
        bedeutung.verfuegbar = lambda: True
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.b.modell, self.b.lokal_modell, self.b.netz_modell, self.b.verfuegbar = self._alt
        self.o.aufraeumen()

    def test_schwach_unter(self):
        from dokumentensuche.suche import SCHWACH_TEXT
        _, d = hilfe.alles(self.o)
        self.assertNotEqual(d.suchen("Sonneneintragskennwert").get("schwach"), SCHWACH_TEXT)
        self.ersatz.einstellung = {"schwach_unter": 1.5}  # über jeder Ähnlichkeit: immer unsicher
        self.assertEqual(d.suchen("Sonneneintragskennwert")["schwach"], SCHWACH_TEXT)
        self.ersatz.einstellung = {"schwach_unter": -1.0}
        self.assertNotIn("schwach", d.suchen("Sonneneintragskennwert"))

    def test_lange_eingabe_nicht_allein_nachsortiert(self):
        from dokumentensuche import index as idx
        _, d = hilfe.alles(self.o)
        gesehen = []
        d.reranker_ordner = lambda: "attrappe"
        d._nachsortieren = lambda text_, abschnitte, dicht, modus, rein=False: (
            gesehen.append(rein) or (abschnitte, True, 1.0))
        d.suchen("Wärmeschutz Dämmung", genau=True)
        lang = " ".join(f"Begriff{i} Wärmeschutz" for i in range(idx.LANG_BEGRIFFE + 2))
        d.suchen(lang, genau=True)
        self.assertEqual(gesehen, [True, False])

    def test_kapitel_in_kopfzeile_nur_mit_schalter(self):
        from dokumentensuche.aufbau import aktueller_stand
        self.assertEqual(self.b.kopfzeile({"bezeichnung": "UStAE"}, 3, "1.2. Titel"), "UStAE › 1.2. Titel › Seite 3")
        k, _ = hilfe.alles(self.o, "[allgemein]\nbedeutung_kapitel = true\n")
        self.assertTrue(k.bedeutung_kapitel)
        info = json.loads((aktueller_stand(k.datenordner) / "bedeutung" / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["kopf"], self.b.KOPF_KAPITEL)


if __name__ == "__main__":
    unittest.main()
