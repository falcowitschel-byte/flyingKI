# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Bedeutungssuche mit einem kleinen Ersatzmodell (ohne Download): Ablage, schrittweiser Aufbau, Mischung mit der
Wortsuche, Erklärung „über Bedeutung“, Endpunkt (OpenAI-kompatibel) und Abschalten."""
import hashlib
import importlib.util
import json
import os
import threading
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import hilfe

NUMPY = importlib.util.find_spec("numpy") is not None

# Begriffe gleicher Bedeutung teilen eine Achse; alles andere verteilt sich über Hash-Achsen
ACHSEN = {"isolierung": 0, "dämmung": 0, "wärmedämmung": 0, "wärmeschutz": 0, "sonnenschutz": 1,
          "sonneneintragskennwert": 1, "sommerlicher": 1}
BREITE = 64



def setUpModule():  # noqa: N802 - Name von unittest vorgegeben
    """Diese Tests prüfen Bausteine, die ab 0.2.11 in der Vorgabe aus sind (Bedeutungssuche, Fragenbrücke,
    Nachsortierung „allein“): hier mit den Vorgaben bis 0.2.10."""
    hilfe.alte_vorgaben_an()


def tearDownModule():  # noqa: N802
    hilfe.alte_vorgaben_aus()

class Ersatz:
    name = "ersatz-1"

    def __init__(self):
        import numpy as np
        self.np, self.aufrufe = np, 0

    def einbetten(self, texte, frage=False):
        self.aufrufe += 1
        np = self.np
        aus = np.zeros((len(texte), BREITE), dtype=np.float32)
        for i, t in enumerate(texte):
            for w in t.lower().replace(",", " ").replace(".", " ").split():
                achse = ACHSEN.get(w)
                if achse is None:
                    achse = 2 + int(hashlib.sha256(w.encode()).hexdigest(), 16) % (BREITE - 2)
                    aus[i, achse] += 0.2
                else:
                    aus[i, achse] += 1.0
            aus[i, BREITE - 1] += 0.01
        return aus / np.linalg.norm(aus, axis=1, keepdims=True)


@unittest.skipUnless(NUMPY, "numpy fehlt (Extra semantik)")
class TestBedeutung(unittest.TestCase):
    def setUp(self):
        from dokumentensuche import bedeutung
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

    def test_aufbau_suche_und_schrittweise(self):
        from dokumentensuche.aufbau import Aufbau, aktueller_stand
        from dokumentensuche.suche import Dienst, NUR_BEDEUTUNG_TEXT
        k, d = hilfe.alles(self.o)
        self.assertTrue(d.laden())
        stand = aktueller_stand(k.datenordner)
        info = json.loads((stand / "bedeutung" / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["modell"], "ersatz-1")
        self.assertEqual(info["anzahl"], d.index.anzahl())
        self.assertTrue(info["kopf"])
        # „Isolierung“ steht in keinem Dokument: nur die Bedeutungssuche findet die Wärmeschutz-Norm
        r = d.suchen("Isolierung")
        self.assertTrue(r["treffer"])
        erste = r["treffer"][0]
        self.assertIn("über Bedeutung gefunden (ähnlicher Inhalt, andere Wörter)", erste["gefunden_ueber"])
        self.assertEqual(r["schwach"], NUR_BEDEUTUNG_TEXT)
        self.assertIn("DIN 4108", erste["bezeichnung"])
        # Wortsuche bleibt vorn, wenn das Wort vorkommt
        self.assertEqual(d.suchen("Sonneneintragskennwert")["treffer"][0]["bezeichnung"], "DIN 4108-2")
        status = d.status()["bedeutung"]
        self.assertEqual(status["vektoren"], info["anzahl"])
        # Filter gilt auch für die Bedeutung
        self.assertTrue(all(t["sammlung"] == "akten" for t in d.suchen("Isolierung", sammlung="akten")["treffer"]))
        # nichts geändert: kein neues Einbetten
        z = Aufbau(k, melden=lambda _t: None).ausfuehren()
        self.assertEqual(z["bedeutung"]["eingebettet"], 0)
        # eine Datei geändert, eine entfernt
        self.o.datei("recht/Merkblatt Luftdichtheit.pdf", hilfe.pdf(["Merkblatt\nLuftdichtheit neu\nZweite Zeile"]))
        os.utime(self.o.wurzel / "recht/Merkblatt Luftdichtheit.pdf", (2_000_000_000, 2_000_000_000))
        (self.o.wurzel / "normen/DIN 4108/DIN 4108-3_2018-10.pdf").unlink()
        z = Aufbau(k, melden=lambda _t: None).ausfuehren()
        self.assertEqual(z["bedeutung"]["dokumente"], 1)
        d2 = Dienst(k)
        self.assertTrue(d2.laden())
        self.assertEqual(d2.ablage.anzahl, d2.index.anzahl())

    def test_generationen_und_geoeffnete_dateien(self):
        """Jede Nachführung schreibt neue Dateien; nicht löschbare alte (Windows: noch geöffnet) bleiben bis später."""
        from dokumentensuche.aufbau import Aufbau, aktueller_stand
        k, d = hilfe.alles(self.o)
        ordner = aktueller_stand(k.datenordner) / self.b.ORDNER
        erste = json.loads((ordner / self.b.INFO).read_text(encoding="utf-8"))["generation"]
        self.assertTrue(all((ordner / n).exists() for n in self.b.dateien(erste)))
        self.assertTrue(d.suchen("Isolierung")["treffer"])  # Ablage geladen, Vektordatei offen (memmap)
        echt = Path.unlink

        def gesperrt(pfad, *argumente, **schalter):
            if pfad.name in self.b.dateien(erste):
                raise PermissionError(32, "Datei wird verwendet")
            return echt(pfad, *argumente, **schalter)

        def aendern(text, zeit):
            self.o.datei("recht/Merkblatt Luftdichtheit.pdf", hilfe.pdf([f"Merkblatt\n{text}"]))
            os.utime(self.o.wurzel / "recht/Merkblatt Luftdichtheit.pdf", (zeit, zeit))
        aendern("Luftdichtheit neu", 2_000_000_000)
        with mock.patch.object(Path, "unlink", gesperrt):
            z = Aufbau(k, melden=lambda _t: None).ausfuehren()
        self.assertEqual(z["bedeutung"]["dokumente"], 1)
        zweite = json.loads((ordner / self.b.INFO).read_text(encoding="utf-8"))["generation"]
        self.assertEqual(zweite, erste + 1)
        self.assertTrue((ordner / self.b.dateien(erste)[0]).exists(), "geöffnete alte Datei bleibt")
        self.assertTrue(d.suchen("Isolierung")["treffer"], "Dienst lädt die neue Generation")
        d.schliessen()  # gibt die geöffneten Vektordateien frei (unter Windows sonst weiter gesperrt)
        aendern("Luftdichtheit dritte Fassung", 2_000_000_100)
        Aufbau(k, melden=lambda _t: None).ausfuehren()
        reste = sorted(p.name for p in ordner.iterdir() if p.name != self.b.INFO)
        self.assertEqual(reste, sorted(self.b.dateien(zweite + 1)), "alte Generationen beim nächsten Mal gelöscht")

    def test_abgeschaltet(self):
        from dokumentensuche.aufbau import aktueller_stand
        k, d = hilfe.alles(self.o, "[bausteine]\nbedeutung = false\n")
        self.assertFalse((aktueller_stand(k.datenordner) / "bedeutung").exists())
        self.assertFalse(d.suchen("Isolierung")["treffer"])
        self.assertEqual(d.status()["bedeutung"], "abgeschaltet")

    def test_ablage_blockweise(self):
        import numpy as np
        from dokumentensuche import bedeutung
        ordner = self.o.wurzel / "stand" / bedeutung.ORDNER
        ordner.mkdir(parents=True)
        v = np.eye(8, dtype=np.float32)
        q, mass = bedeutung._quantisieren(np, v)
        q.tofile(ordner / bedeutung.VEKTOREN)
        mass.tofile(ordner / bedeutung.MASSE)
        np.array([(i // 2, i % 2) for i in range(8)], dtype=np.int32).tofile(ordner / bedeutung.SCHLUESSEL)
        (ordner / bedeutung.INFO).write_text(json.dumps({"anzahl": 8, "dim": 8}))
        alt, bedeutung.BLOCK = bedeutung.BLOCK, 3
        try:
            a = bedeutung.Ablage(ordner.parent)
            self.assertEqual(a.suchen(v[5], 2)[0][:2], (2, 1))
            self.assertAlmostEqual(a.suchen(v[5], 2)[0][2], 1.0, places=2)
            self.assertEqual([x[0] for x in a.suchen(v[5], 3, erlaubt={0, 1})], [0, 0, 1])
        finally:
            bedeutung.BLOCK = alt

    def test_kopfzeile(self):
        self.assertEqual(self.b.kopfzeile({"bezeichnung": "DIN 4108-2", "dokumentart": "Norm",
                                           "ausgabe": "2013-02"}, 3), "DIN 4108-2 › Norm › 2013-02 › Seite 3")


class _Endpunkt(BaseHTTPRequestHandler):
    anfragen = []

    def do_POST(self):  # noqa: N802 - Name aus http.server
        daten = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Endpunkt.anfragen.append((self.path, self.headers.get("Authorization"), daten))
        antwort = {"data": [{"index": i, "embedding": [1.0, float(len(t))]} for i, t in enumerate(daten["input"])]}
        roh = json.dumps(antwort).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def log_message(self, *_):
        pass


@unittest.skipUnless(NUMPY, "numpy fehlt (Extra semantik)")
class TestEndpunkt(unittest.TestCase):
    def test_openai_kompatibel(self):
        from dokumentensuche import bedeutung
        server = HTTPServer(("127.0.0.1", 0), _Endpunkt)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        umgebung = mock.patch.dict(os.environ, {"TEST_BEDEUTUNG_SCHLUESSEL": "geheim-test"})
        umgebung.start()
        self.addCleanup(umgebung.stop)
        e = bedeutung.Endpunkt(f"http://127.0.0.1:{server.server_port}/v1", "qwen3-embedding",
                               "TEST_BEDEUTUNG_SCHLUESSEL", frage_praefix="Query: ")
        v = e.einbetten(["a", "bbb"], frage=True)
        self.assertEqual(v.shape, (2, 2))
        self.assertAlmostEqual(float((v[0] ** 2).sum()), 1.0, places=5)
        pfad, kopf, daten = _Endpunkt.anfragen[-1]
        self.assertEqual(pfad, "/v1/embeddings")
        self.assertEqual(kopf, "Bearer geheim-test")
        self.assertEqual(daten, {"model": "qwen3-embedding", "input": ["Query: a", "Query: bbb"]})
        with self.assertRaises(bedeutung.BedeutungFehler):
            bedeutung.Endpunkt("ftp://x/v1", "m")

    def test_konfig_und_zusatz_ohne_modell(self):
        from dokumentensuche import zusatz
        o = hilfe.Ordner()
        self.addCleanup(o.aufraeumen)
        k = o.konfig('[allgemein]\nbedeutung_url = "http://127.0.0.1:11434/v1"\nbedeutung_modell = "m"\n'
                     '[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        self.assertEqual(k.bedeutung_url, "http://127.0.0.1:11434/v1")
        self.assertTrue(zusatz.zustand(k)["bedeutung"])
        meldungen = []
        self.assertEqual(zusatz.ausfuehren(k, "bedeutung", ja=False, melden=meldungen.append, interaktiv=False), 1)
        self.assertTrue(any("multilingual-e5-small" in m for m in meldungen))
        self.assertTrue(any("MIT" in m for m in meldungen))


if __name__ == "__main__":
    unittest.main()
