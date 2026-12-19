# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Kommandozeile, Prüffragen und MCP-Server über stdio."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import sys
import unittest
from unittest import mock

import hilfe
from dokumentensuche import cli


def lauf(*argumente):
    aus, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(aus), contextlib.redirect_stderr(err):
        code = cli.main(list(argumente))
    return code, aus.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = hilfe.Ordner()
        hilfe.normsammlung(cls.o)
        hilfe.projekte(cls.o)
        cls.pfad = cls.o.datei("k.toml", hilfe.KONFIG.replace("@", cls.o.toml))
        cls.umgebung = mock.patch.dict(os.environ, {"DOKUMENTENSUCHE_HOME": str(cls.o.daten)})
        cls.umgebung.start()

    @classmethod
    def tearDownClass(cls):
        cls.umgebung.stop()
        cls.o.aufraeumen()

    def k(self, *argumente):
        return lauf("--konfig", str(self.pfad), *argumente)

    def test_ablauf(self):
        code, aus, _ = self.k("status", "--ohne-pruefung")
        self.assertEqual(code, 0)
        self.assertIn("Datenbank vorbereiten: noch kein Index", aus)
        code, aus, _ = self.k("aufbauen", "--neu")
        self.assertEqual(json.loads(aus[aus.index("{"):])["neu"], 15)
        code, aus, _ = self.k("suchen", "Sonneneintragskennwert", "-n", "3")
        self.assertIn("DIN 4108-2 · Norm · 2013-02 · neueste", aus)
        self.assertIn("»Sonneneintragskennwert«", aus)
        self.assertIn("→ Tabelle 3", aus)
        code, aus, _ = self.k("suchen", "Sonneneintragskennwert", "--json")
        quelle = json.loads(aus)["treffer"][0]["quelle"]
        self.assertIn("BV-26-001", self.k("vervollstaendigen", "bv26")[1])
        self.assertIn("Tabelle 3", self.k("lesen", quelle, "--seite", "3")[1])
        self.assertIn("verweist_auf", self.k("verknuepfung", quelle)[1])
        self.assertIn("dokumente", self.k("status")[1])
        self.assertEqual(json.loads(lauf("modus")[1])["modus"], "sparsam")
        fragen = self.o.datei("fragen.toml", '[[frage]]\ntext = "Sonneneintragskennwert"\nerwartet = ["4108"]\n'
                                             '[[frage]]\ntext = "Glaser"\nerwartet = ["DIN 4108-3"]\n'
                                             '[[frage]]\ntext = "nichts passt"\nerwartet = ["DIN 9999"]\n')
        code, aus, _ = self.k("pruefen", str(fragen), "--json")
        erg = json.loads(aus)
        self.assertEqual((erg["top1"], erg["top5"], erg["fragen"]), (2, 2, 3))
        code, aus, _ = self.k("pruefen", str(fragen), "--json")
        self.assertEqual(json.loads(aus)["vorher"]["top1"], 2)
        self.assertEqual(self.k("zusatz", "liste")[0], 0)
        self.assertEqual(self.k("ki", "status")[0], 0)

    def test_fehler(self):
        code, _, err = self.k("suchen", "x", "-n", "99")
        self.assertEqual(code, 2)
        self.assertIn("Fehler", err)
        code, _, err = lauf("--konfig", str(self.o.wurzel / "fehlt.toml"), "status")
        self.assertEqual(code, 2)
        leer = self.o.datei("leer.toml", "")
        with self.assertRaises(ValueError):
            from dokumentensuche import pruefung
            pruefung.fragen_laden(leer)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Baustein MCP nicht installiert")
class TestMcp(unittest.TestCase):
    def test_im_prozess(self):
        from mcp import Client
        from dokumentensuche import mcp_server
        o = hilfe.Ordner()
        try:
            k, _ = hilfe.alles(o)
            app = mcp_server.bauen(k)

            async def ablauf():
                async with Client(app, raise_exceptions=True) as client:
                    async def text(name, argumente):
                        erg = await client.call_tool(name, argumente)
                        self.assertFalse(erg.is_error, erg.content)
                        self.assertIsNone(erg.structured_content, "nur ein Inhaltsblock, keine Doppelung")
                        return erg.content[0].text
                    knapp = await text("suchen", {"frage": "Glaser"})
                    quelle = knapp.split()[0]
                    weitere = [await text("vervollstaendigen", {"eingabe": "4108"}), await text("status", {}),
                               await text("lesen", {"quelle": quelle}), await text("verknuepfung", {"quelle": quelle})]
                    return knapp, quelle, weitere, await text("suchen", {"frage": "Glaser", "ausfuehrlich": True})
            knapp, quelle, weitere, ausfuehrlich = asyncio.run(ablauf())
            self.assertIn("DIN 4108-3", knapp)
            self.assertTrue(quelle.startswith("D"))
            self.assertEqual(json.loads(ausfuehrlich)["treffer"][0]["quelle"], quelle)
            self.assertLess(len(knapp) * 2, len(ausfuehrlich), "knappe Antwort höchstens halb so lang")
            self.assertIn("4108", weitere[0])
            self.assertTrue(json.loads(weitere[1])["dokumente"])
            self.assertTrue(weitere[2].startswith(f"[{quelle}]"))
        finally:
            o.aufraeumen()

    def test_kurzpfad(self):
        from dokumentensuche import mcp_server
        self.assertEqual(mcp_server._kurzpfad("/dokumente/a.pdf"), "dokumente/a.pdf")
        self.assertEqual(mcp_server._kurzpfad("/x/y/z/w/a.pdf"), "…/z/w/a.pdf")
        self.assertEqual(mcp_server._kurzpfad("akte/a.pdf"), "akte/a.pdf")

    def test_vorladen(self):
        from dokumentensuche import mcp_server
        mcp_server.vorladen()
        self.assertIn("pypdfium2", sys.modules)

    def test_stdio(self):
        """Server als Unterprozess über stdio: älterer Handshake (initialize, z. B. Claude Code, Codex) und
        Protokoll 2026-07-28 (server/discover)."""
        from mcp import Client, StdioServerParameters
        o = hilfe.Ordner()
        try:
            k, _ = hilfe.alles(o)
            umgebung = {"DOKUMENTENSUCHE_HOME": str(o.daten), "DOKUMENTENSUCHE_MODUS": "sparsam",
                        "PYTHONPATH": str(hilfe.PAKET), "PATH": os.environ.get("PATH", "")}
            server = StdioServerParameters(command=sys.executable, args=["-m", "dokumentensuche", "--konfig",
                                                                         k.quelle, "mcp"], env=umgebung)
            for modus in ("legacy", "auto"):
                with self.subTest(modus=modus):
                    asyncio.run(asyncio.wait_for(self._stdio_ablauf(Client(server, mode=modus)), 180))
        finally:
            o.aufraeumen()

    async def _stdio_ablauf(self, client):  # hängt der Server, schlägt der Test nach 180 s fehl statt zu warten
        async with client:
            werkzeuge = {w.name: w for w in (await client.list_tools()).tools}
            self.assertEqual(set(werkzeuge), {"suchen", "vervollstaendigen", "lesen", "verknuepfung", "status"})
            self.assertTrue(all(w.annotations.read_only_hint for w in werkzeuge.values()))

            async def text(name, argumente):
                erg = await client.call_tool(name, argumente)
                self.assertFalse(erg.is_error, erg.content)
                self.assertIsNone(erg.structured_content, "nur ein Inhaltsblock, keine Doppelung")
                return erg.content[0].text
            r = await text("suchen", {"frage": "Sonneneintragskennwert"})
            self.assertIn("DIN 4108-2", r.splitlines()[0])
            voll = json.loads(await text("suchen", {"frage": "Sonneneintragskennwert", "ausfuehrlich": True}))
            self.assertEqual(voll["modus"], "sparsam")
            v = await text("vervollstaendigen", {"eingabe": "bv25"})
            self.assertTrue(v.startswith("BV-25-117"))
            q = r.split()[0]
            self.assertIn("Tabelle 3", await text("lesen", {"quelle": q, "seite": 3}))
            self.assertTrue(json.loads(await text("verknuepfung", {"quelle": q})))
            self.assertTrue(json.loads(await text("status", {}))["dokumente"])


if __name__ == "__main__":
    unittest.main()
