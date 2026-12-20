# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""0.1.1 Runde 2: vier Leistungsstufen (akku, laptop, pc, max), ungerundeter Reranker, zweiter Durchgang,
lesen mit Dateinamen und Inhaltsübersicht, Meldung bei unbekannten Filterwerten."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hilfe
from dokumentensuche import konfig, leistung, rerank, suche

MCP = importlib.util.find_spec("mcp") is not None  # Baustein MCP ist optional
if MCP:
    from dokumentensuche import mcp_server

NETZ = {"netz": True, "sparmodus": False, "frei_mb": 6000, "kerne": 8}


class TestStufen(unittest.TestCase):
    def test_automatisch_nach_speicher(self):
        self.assertEqual(leistung.ermitteln(NETZ | {"gesamt_mb": 7800}, {})["stufe"], "laptop")
        pc = leistung.ermitteln(NETZ | {"gesamt_mb": 15800}, {})
        self.assertEqual((pc["stufe"], pc["modus"], pc["faeden"], pc["reranker_genau"]), ("pc", "stark", 4, True))
        self.assertEqual(leistung.ermitteln(NETZ, {})["stufe"], "pc", "Größe unbekannt: wie früher stark")
        akku = leistung.ermitteln(NETZ | {"netz": False, "gesamt_mb": 15800}, {})
        self.assertEqual((akku["stufe"], akku["modus"], akku["faeden"], akku["reranker_erlaubt"]),
                         ("akku", "sparsam", 2, False))
        self.assertEqual(leistung.ermitteln(NETZ | {"kerne": 2}, {})["stufe"], "akku")

    def test_vorgabe_und_alte_namen(self):
        for name, stufe in (("sparsam", "akku"), ("stark", "pc"), ("MAX", "max"), ("laptop", "laptop")):
            m = leistung.ermitteln(dict(NETZ), {"DOKUMENTENSUCHE_MODUS": name})
            self.assertEqual(m["stufe"], stufe, name)
            self.assertIn("festgelegt", m["hinweis"])
        m = leistung.ermitteln(dict(NETZ), {"DOKUMENTENSUCHE_MODUS": "max"})
        self.assertEqual((m["anzahl_min"], m["faeden"], m["reranker_erlaubt"]), (10, 8, True), "Fäden ≤ Kerne")
        self.assertEqual(leistung.ermitteln(dict(NETZ), {"DOKUMENTENSUCHE_MODUS": "quatsch"})["stufe"], "pc")

    def test_konfig_stufe(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = '[[sammlung]]\nname = "a"\npfade = ["{}"]\n[allgemein]\nstufe = "{}"\n'
            k = konfig.aus_text(text.format(hilfe.toml(tmp), "Laptop"), Path(tmp), "", {})
            self.assertEqual(k.stufe, "laptop")
            with mock.patch.dict(os.environ, {"DOKUMENTENSUCHE_MODUS": ""}):
                leistung.einstellen(k)
                self.assertEqual(leistung.modus(neu=True)["stufe"], "laptop")
                self.assertIn("[allgemein] stufe", leistung.modus()["hinweis"])
                leistung.festlegen("")
            falsch = text.format(hilfe.toml(tmp), "turbo")
            with self.assertRaises(konfig.KonfigFehler):
                konfig.aus_text(falsch, Path(tmp), "", {})

    def test_linux_gesamt_und_cgroup(self):
        with tempfile.TemporaryDirectory() as w:
            def schreiben(rel, inhalt):
                (Path(w) / rel).parent.mkdir(parents=True, exist_ok=True)
                (Path(w) / rel).write_text(inhalt, encoding="utf-8")
            schreiben("proc/meminfo", "MemTotal: 16000000 kB\nMemAvailable: 8000000 kB\n")
            self.assertEqual(leistung.werte_linux(w, befehl=lambda a: None)["gesamt_mb"], 15625)
            schreiben("proc/self/cgroup", "0::/x\n")
            schreiben("sys/fs/cgroup/x/memory.max", str(4 * 2**30))
            self.assertEqual(leistung.werte_linux(w, befehl=lambda a: None)["gesamt_mb"], 4096)


class TestRerankGenau(unittest.TestCase):
    def test_modelldatei(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rerank, "_oeffnen",
                                                                     side_effect=lambda o, d, f: (d, f)):
            rerank._geladen.clear()
            self.assertEqual(rerank.laden(tmp, 2, genau=True), ("model.onnx", 2), "ohne model_genau: int8")
            (Path(tmp) / rerank.MODELL_GENAU).write_bytes(b"")
            self.assertEqual(rerank.laden(tmp, 2, genau=True), ("model_genau.onnx", 2))
            self.assertEqual(rerank.laden(tmp, 2), ("model.onnx", 2))
            rerank._geladen.clear()


def _a(dok, nr, ueber="wort"):
    return {"dok": dok, "daten": {"abschnitt": nr, "seite": nr}, "ueber": ueber, "wert": 1.0}


class TestZweiterDurchgang(unittest.TestCase):
    def test_einreihen(self):
        fusion = [_a(1, i) for i in range(6)] + [_a(2, 7), _a(3, 8)]
        wort = [_a(1, 0), _a(3, 8)]
        dicht = [_a(2, 7, "bedeutung"), _a(1, 1, "bedeutung")]
        liste = list(fusion)
        modus = {"nachsortieren": 3, "zweiter_durchgang": 1}
        self.assertEqual(suche._zweiter_durchgang(liste, wort, dicht, modus), 2)
        self.assertEqual([(a["dok"], a["daten"]["abschnitt"]) for a in liste[:5]],
                         [(1, 0), (1, 1), (1, 2), (3, 8), (2, 7)])
        self.assertEqual(len(liste), len(fusion), "nichts doppelt, nichts verloren")
        self.assertEqual(suche._zweiter_durchgang(list(fusion), wort, dicht, {"nachsortieren": 3}), 0)


class TestLesenUndFilter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = hilfe.Ordner()
        cls.k, cls.d = hilfe.alles(cls.o)
        cls.d.laden()

    @classmethod
    def tearDownClass(cls):
        cls.o.aufraeumen()

    def _nr(self, rel_ende):
        return next(f"D{d['nr']}" for d in self.d.zustand.dokumente() if d["rel"].endswith(rel_ende))

    def test_lesen_mit_dateiname(self):
        nr = self._nr("4108-2_2013-02.pdf")
        for name in ("4108-2_2013-02.pdf", "4108-2_2013-02", nr.lower(), nr[1:]):
            self.assertEqual(self.d.lesen(name, 3)["quelle"], nr, name)
        with self.assertRaisesRegex(ValueError, "mehreren Dokumenten"):
            self.d.lesen("4108-2", 1)
        with self.assertRaisesRegex(ValueError, "Dateiname"):
            self.d.lesen("gibt-es-nicht.pdf")

    def test_lesen_ohne_seite_kurz_und_lang(self):
        nr = self._nr("4108-2_2013-02.pdf")
        ganz = self.d.lesen(nr)
        self.assertNotIn("gekuerzt", ganz, "kurzes Dokument: ganz")
        with mock.patch.object(suche, "LESEN_ZEICHEN", 50):
            kurz = self.d.lesen(nr)
            self.assertTrue(kurz["gekuerzt"])
            self.assertIn("seite=", kurz["lesen_hinweis"])
            self.assertIn("Seiten, ", kurz["lesen_hinweis"])
            self.assertLess(len(kurz["text"]), len(ganz["text"]))
            self.assertIsInstance(kurz["inhalt"], list)
            if MCP:
                self.assertIn("Langes Dokument", mcp_server.lesbar(kurz))
            self.assertEqual(self.d.lesen(nr, ganz=True)["text"], ganz["text"])

    def test_unbekannte_dokumentart_und_sammlung(self):
        r = self.d.suchen("Wärmeschutz", dokumentart="Normblatt")
        self.assertTrue(r["treffer"], "ohne den unbekannten Filter gesucht")
        self.assertIn("'Normblatt' gibt es nicht", r["filter_hinweis"])
        self.assertIn("Norm", r["filter_hinweis"])
        if MCP:
            self.assertIn("'Normblatt'", mcp_server.knapp(r))
        klein = self.d.suchen("Wärmeschutz DIN 4108", dokumentart="norm")
        self.assertEqual({t["dokumentart"] for t in klein["treffer"]}, {"Norm"})
        self.assertNotIn("filter_hinweis", klein)
        teil = self.d.suchen("Wärmeschutz", dokumentart="Norm,Quatsch")
        self.assertEqual({t["dokumentart"] for t in teil["treffer"]}, {"Norm"})
        self.assertNotIn("ohne diesen Filter", teil["filter_hinweis"])
        self.assertIn("sammlung 'xyz'", self.d.suchen("Wärmeschutz", sammlung="xyz")["filter_hinweis"])


if __name__ == "__main__":
    unittest.main()
