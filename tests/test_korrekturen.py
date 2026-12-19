# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Korrekturen 0.1.1: Zeichengrenze mit Hinweis, Konfigurationshinweise, Stand bei Verwaltungsvorschriften,
Erklärung der Treffer, Teilwörter in der Frage, Mails, Akten zuerst, knappe MCP-Antworten."""
import contextlib
import importlib.util
import io
import json
import unittest
from unittest import mock

import hilfe
from dokumentensuche import cli, index as idx, metadaten, text, zerlegung
from dokumentensuche.aufbau import Aufbau
from dokumentensuche.suche import Dienst


class TestZeichengrenze(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()
        self.addCleanup(self.o.aufraeumen)

    def test_vorgabe_hoch_und_tabellengrenze(self):
        k = self.o.konfig('[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        self.assertEqual(k.max_zeichen, 10_000_000)
        self.assertEqual(k.max_zeichen_tabelle, 1_000_000)
        self.assertEqual(text.grenze_fuer("xlsx", 0, 500), 500)
        self.assertEqual(text.grenze_fuer("txt", 0, 500), text.UNBEGRENZT)

    def test_text_gekuerzt_mit_warnung_status_und_hinweis(self):
        self.o.datei("a/lang.txt", "Anfang " + "Wort " * 400 + "Schlusswort")
        k = self.o.konfig('[allgemein]\nmax_zeichen = 300\n[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        meldungen = []
        Aufbau(k, melden=meldungen.append).ausfuehren(neu=True)
        self.assertTrue(any("Text gekürzt" in m and "lang.txt" in m for m in meldungen), meldungen)
        d = Dienst(k)
        self.assertEqual(d.status()["gekuerzt"], 1)
        treffer = d.suchen("Anfang")["treffer"]
        self.assertTrue(any("Text gekürzt" in h for h in treffer[0]["hinweise"]))
        self.assertFalse(d.suchen("Schlusswort")["treffer"])
        # Grenze erhöht: der nächste Aufbau liest die gekürzte Datei neu
        k2 = self.o.konfig('[allgemein]\nmax_zeichen = 0\n[[sammlung]]\nname = "a"\npfade = ["@/a"]\n', "neu.toml")
        meldungen.clear()
        Aufbau(k2, melden=meldungen.append).ausfuehren()
        self.assertTrue(any("Zeichengrenze erhöht" in m for m in meldungen), meldungen)
        self.assertTrue(Dienst(k2).suchen("Schlusswort")["treffer"])

    def test_grosses_tabellenblatt_wird_gestreamt(self):
        pfad = self.o.datei("a/gross.xlsx", hilfe.xlsx({"Daten": [[i, i * 2] for i in range(200)]}))
        with mock.patch.object(text, "ZIP_GLIED_MAX", 1000):  # Blatt größer als die Grenze für ganze Teile
            inhalt = text.xlsx(pfad, 500)
        self.assertFalse(inhalt.fehler)
        self.assertIn("Blatt Daten", inhalt.gekuerzt)

    def test_ausschluss_muster(self):
        self.o.datei("a/messdaten_01.csv", "Messwert;1\n")
        self.o.datei("a/notiz.txt", "Messwert Notiz")
        k = self.o.konfig('[allgemein]\nausschluss_muster = ["messdaten_*"]\n'
                          '[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        Aufbau(k, melden=lambda _t: None).ausfuehren(neu=True)
        pfade = [t["pfad"] for t in Dienst(k).suchen("Messwert")["treffer"]]
        self.assertTrue(pfade and all("messdaten" not in p for p in pfade), pfade)


class TestKonfigHinweise(unittest.TestCase):
    def test_falsch_platziert_und_tippfehler(self):
        o = hilfe.Ordner()
        self.addCleanup(o.aufraeumen)
        k = o.konfig('max_zeichen = 5\n[allgemein]\nmax_zeichn = 7\n[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        self.assertEqual(k.max_zeichen, 10_000_000, "falsch platziert: nicht verwendet")
        alles = " ".join(k.hinweise)
        self.assertIn("falschen Stelle", alles)
        self.assertIn("Meinten Sie [allgemein] max_zeichen?", alles)
        self.assertIn("max_zeichn", alles)
        fehler = io.StringIO()
        with contextlib.redirect_stderr(fehler), contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--konfig", k.quelle, "status", "--json"])
        self.assertIn("Hinweis zur Konfiguration", fehler.getvalue())


class TestStand(unittest.TestCase):
    def test_stand_vor_erstfassung(self):
        kopf = ("Umsatzsteuer-Anwendungserlass\nvom 1. Oktober 2010 (BStBl I S. 846)\n"
                "Stand: 13. November 2026\nBundesministerium der Finanzen GZ III C 2")
        self.assertEqual(metadaten.stand_aus_text(kopf), "2026-11")
        m = metadaten.erkennen("UStAE.pdf", kopf, kopf)
        self.assertEqual((m["dokumentart"], m["ausgabe"], m["ausgabe_quelle"]),
                         ("Verwaltungsvorschrift", "2026-11", "Stand"))
        geg = "Gebäudeenergiegesetz\nzuletzt durch Artikel 1 des Gesetzes vom 16. Oktober 2023 geändert"
        self.assertEqual(metadaten.stand_aus_text(geg), "2023-10")
        self.assertEqual(metadaten.stand_aus_text("Stand: 01/2024"), "2024-01")

    def test_norm_bleibt_beim_deckblatt(self):
        m = metadaten.erkennen("DIN 4108-2_2013-02.pdf", "DIN 4108-2\nFebruar 2013\nStand: Januar 2020")
        self.assertEqual(m["ausgabe"], "2013-02")

    def test_foerderrichtlinie_kurz_und_aus_text(self):
        m = metadaten.erkennen("Foerderung/2312_rili_Einzelmaßnahmen_BEG EM.pdf", "Richtlinie")
        self.assertEqual((m["dokumentart"], m["kurzname"]), ("Förderrichtlinie", "BEG EM"))
        m = metadaten.erkennen("x/261111_BEG_EM_BAnz_AT_27.08.2026_B1.pdf", "Förderrichtlinie für die Bundes"
                               "förderung für effiziente Gebäude – Einzelmaßnahmen (BEG EM)\nVom 17. August 2026",
                               "Förderrichtlinie")
        self.assertEqual((m["dokumentart"], m["kurzname"]), ("Förderrichtlinie", "BEG EM"))

    def test_neuere_ausgabe_vor_ersetzter(self):
        o = hilfe.Ordner()
        self.addCleanup(o.aufraeumen)
        kopf = "Richtlinie für die Bundesförderung für effiziente Gebäude – Einzelmaßnahmen (BEG EM) Vom "
        o.datei("a/2312_rili_BEG EM.txt", kopf + "21. Dezember 2023. " + "Einzelmaßnahmen Fenster. " * 6)
        o.datei("a/2608_rili_BEG EM.txt", kopf + "17. August 2026. Gebäudehülle, auch Fenster.")
        k = o.konfig('[[sammlung]]\nname = "a"\npfade = ["@/a"]\n')
        Aufbau(k, melden=lambda _t: None).ausfuehren(neu=True)
        treffer = Dienst(k).suchen("Fenster Einzelmaßnahmen")["treffer"]
        self.assertEqual([(t["ausgabe"], t["stand"]) for t in treffer], [("2026-08", "neueste"), ("2023-12", "ersetzt")])
        self.assertLess(treffer[0]["bewertung"], treffer[1]["bewertung"])


class TestTeilwoerterUndErklaerung(unittest.TestCase):
    def test_kein_wortinneres_in_der_frage(self):
        self.assertIn("rück", zerlegung.teile("wärmebrücke"))
        self.assertNotIn("rück", zerlegung.teile_frage("wärmebrücke"))
        self.assertIn("wärme", zerlegung.teile_frage("wärmebrücke"))
        self.assertIn("steuerung", zerlegung.teile_frage("differenzbesteuerung"))

    def test_erklaerung_je_begriff(self):
        zeilen, markiert = idx.erklaeren("Wärmedämmung Bauteile Fenster",
                                         "Mindestwerte für die Wärmedämmung von Bauteilen.", [("Titel", "Fenster")])
        self.assertEqual(zeilen[0], "wärmedämmung: Wort")
        self.assertTrue(zeilen[1].startswith("bauteile: Stammform"), zeilen)
        self.assertEqual(zeilen[2], "fenster: nur im Titel")
        self.assertIn(zerlegung.stamm("wärmedämmung"), markiert)


class TestSucheAlles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = hilfe.Ordner()
        cls.k, cls.d = hilfe.alles(cls.o)

    @classmethod
    def tearDownClass(cls):
        cls.o.aufraeumen()

    def test_gefunden_ueber_und_keine_stelle(self):
        t = self.d.suchen("Sonneneintragskennwert")["treffer"][0]
        self.assertIn("sonneneintragskennwert: Wort", t["gefunden_ueber"])
        self.assertIn("<em>", t["auszug"])
        aus = io.StringIO()
        with contextlib.redirect_stdout(aus), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["--konfig", self.k.quelle, "suchen", "Quantenchromodynamik"])
        self.assertIn("Keine passende Stelle gefunden.", aus.getvalue())

    def test_mail_titel_absender_datum(self):
        t = self.d.suchen("Thermografie")["treffer"][0]
        self.assertEqual(t["titel"], "Termin Vor-Ort")
        self.assertEqual(t["bezeichnung"], "Termin Vor-Ort")
        self.assertEqual(t["von"], "absender@example.org")
        self.assertEqual(t["datum"], "07.12.2026")

    def test_akte_zuerst_mit_dateien(self):
        r = self.d.suchen("Angebot BV-25-117")
        self.assertEqual(r["akte"]["nummer"], "BV-25-117")
        self.assertTrue(r["akte"]["dateien"][0].startswith("Angebot"), r["akte"])

    def test_umformulierungen_optional(self):
        ohne = self.d.suchen("Sonneneintragskennwert")["treffer"]
        mit = self.d.suchen("Sonneneintragskennwert", umformulierungen=["sommerlicher Wärmeschutz"])["treffer"]
        self.assertEqual(ohne[0]["quelle"], mit[0]["quelle"])

    def test_langer_text_wird_gekuerzt(self):
        absatz = ("Der Sonneneintragskennwert ist nach Tabelle 3 und Tabelle 9 zu begrenzen, das gilt für alle "
                  "Räume mit großen Fensterflächen in Wohngebäuden und Nichtwohngebäuden gleichermaßen hier")
        self.assertLessEqual(len(idx.begriffe(self.d.index.kuerzen(absatz))), idx.LANG_BEGRIFFE)
        self.assertEqual(self.d.suchen(absatz)["treffer"][0]["bezeichnung"], "DIN 4108-2")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Baustein MCP nicht installiert")
    def test_mcp_knapp(self):
        from dokumentensuche import mcp_server
        antwort = self.d.suchen("Angebot BV-25-117", anzahl=5)
        knapp = mcp_server.knapp(antwort)
        self.assertTrue(knapp.startswith("Akte BV-25-117"))
        self.assertLess(len(knapp) * 2, len(json.dumps(antwort, ensure_ascii=False)))


class TestAlterZustand(unittest.TestCase):
    def test_spalten_werden_ergaenzt(self):
        """Ein Zustand aus 0.1.0 (ohne gekuerzt und absender) wird beim Öffnen ergänzt, die Daten bleiben."""
        import sqlite3

        from dokumentensuche import zustand
        o = hilfe.Ordner()
        self.addCleanup(o.aufraeumen)
        pfad = o.wurzel / zustand.DATEINAME
        alt = zustand.TABELLEN.replace(", gekuerzt TEXT, absender TEXT);", ");")
        with contextlib.closing(sqlite3.connect(pfad)) as db:
            db.executescript(alt)
            db.execute("INSERT INTO dokumente (schluessel, sammlung, titel) VALUES ('a/x.pdf', 'a', 'Alt')")
            db.commit()
        z = zustand.Zustand(pfad)
        try:
            spalten = {zeile[1] for zeile in z.db.execute("PRAGMA table_info(dokumente)")}
            self.assertLessEqual(set(zustand.NEUE_SPALTEN), spalten)
            self.assertEqual(z.db.execute("SELECT titel FROM dokumente").fetchone()[0], "Alt")
        finally:
            z.schliessen()
        zustand.Zustand(pfad).schliessen()  # zweites Öffnen ändert nichts mehr


if __name__ == "__main__":
    unittest.main()
