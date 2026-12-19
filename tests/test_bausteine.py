# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Baukasten: Schalter je Baustein, Zugang über das Netz (Adresse, Hosts, Token), MCP über HTTP, große PDF."""
import asyncio
import contextlib
import http.client
import importlib.util
import io
import json
import threading
import types
import unittest
from unittest import mock

import hilfe
from dokumentensuche import konfig as konfig_modul
from dokumentensuche import cli, leistung, text, web, zugang


class TestSchalter(unittest.TestCase):
    def setUp(self):
        self.o = hilfe.Ordner()

    def tearDown(self):
        self.o.aufraeumen()
        leistung.festlegen("")

    def test_vorgaben_und_fehler(self):
        k = konfig_modul.aus_text('[[sammlung]]\nname = "a"\npfade = ["x"]', self.o.wurzel)
        self.assertTrue(all(k.an(b) for b in ("normen", "verknuepfungen", "vervollstaendigung", "synonyme",
                                                "reranker", "leistungsmodus")))
        self.assertFalse(k.an("ocr"))
        self.assertFalse(k.an("ki"), "ohne ki_url aus")
        self.assertEqual((k.adresse, k.hosts, k.web_port, k.mcp_port), ("127.0.0.1", (), 8765, 8766))
        with self.assertRaises(konfig_modul.KonfigFehler):
            konfig_modul.aus_text('[bausteine]\nnormen = "ja"\n[[sammlung]]\nname = "a"\npfade = ["x"]', self.o.wurzel)
        k = konfig_modul.aus_text('[bausteine]\nfliegen = true\n[[sammlung]]\nname = "a"\npfade = ["x"]', self.o.wurzel)
        self.assertEqual(len(k.hinweise), 1, "unbekannter Baustein: Hinweis statt Fehler")
        k = konfig_modul.aus_text('[allgemein]\nocr = true\nki_url = "http://127.0.0.1:1/v1"\n[bausteine]\nki = false\n'
                                  '[server]\nadresse = "0.0.0.0"\nhosts = ["suche.lan"]\nweb_port = 9000\n'
                                  '[[sammlung]]\nname = "a"\npfade = ["x"]', self.o.wurzel)
        self.assertTrue(k.an("ocr"))
        self.assertEqual((k.ki_url, k.an("ki")), ("", False), "ki = false leert ki_url")
        self.assertEqual((k.adresse, k.hosts, k.web_port), ("0.0.0.0", ("suche.lan",), 9000))  # nosec B104

    def test_abgeschaltete_bausteine(self):
        k, _ = hilfe.alles(self.o, "[bausteine]\nnormen = false\nverknuepfungen = false\nvervollstaendigung = false\n"
                                   "synonyme = false\nreranker = false\nleistungsmodus = false\n")
        from dokumentensuche.suche import Dienst
        d = Dienst(k)
        treffer = d.suchen("Mindestwärmeschutz", genau=True)
        self.assertTrue(treffer["treffer"])
        self.assertFalse(any(t["dokumentart"] == "Norm" for t in treffer["treffer"]), "keine Normerkennung")
        self.assertFalse(any("vorausschau" in t for t in treffer["treffer"]))
        self.assertEqual(d.vervollstaendigen("BV-26")["vorschlaege"], [])
        self.assertEqual(d.synonyme, {})
        with self.assertRaisesRegex(ValueError, "verknuepfungen"):
            d.verknuepfung(treffer["treffer"][0]["quelle"])
        with mock.patch.object(leistung, "werte_lesen", side_effect=AssertionError("keine Systemabfrage")), \
                mock.patch.dict("os.environ", {"DOKUMENTENSUCHE_MODUS": ""}):
            fest = leistung.modus(neu=True)
            self.assertEqual(fest["modus"], leistung.SPARSAM)
            self.assertIn("leistungsmodus aus", fest["hinweis"])


class TestZugang(unittest.TestCase):
    def test_hosts_und_herkunft(self):
        lokal = zugang.erlaubte_hosts("127.0.0.1", 80, ["egal"])
        self.assertEqual(lokal, {"127.0.0.1:80", "localhost:80", "[::1]:80"})
        self.assertIsNone(zugang.erlaubte_hosts("0.0.0.0", 80))  # nosec B104
        liste = zugang.erlaubte_hosts("192.0.2.5", 80, ["suche.lan"])
        self.assertTrue(zugang.host_ok("suche.lan:80", liste))
        self.assertFalse(zugang.host_ok("boese.example:80", liste))
        self.assertTrue(zugang.host_ok("irgendwas", None))
        self.assertTrue(zugang.herkunft_ok("https://suche.lan:80", "suche.lan:80", liste))
        self.assertFalse(zugang.herkunft_ok("http://boese.example", "suche.lan:80", liste))
        self.assertTrue(zugang.herkunft_ok("http://h:1", "h:1", None))
        self.assertFalse(zugang.herkunft_ok("http://x:1", "h:1", None))
        self.assertFalse(zugang.herkunft_ok("", "h:1", None))

    def test_token_und_hinweise(self):
        self.assertTrue(zugang.token_ok("", ""))
        self.assertTrue(zugang.token_ok("Bearer abc", "abc"))
        self.assertFalse(zugang.token_ok("Bearer abd", "abc"))
        self.assertEqual(zugang.token({zugang.TOKEN_VARIABLE: " t "}), "t")
        self.assertEqual(zugang.hinweise("127.0.0.1", False), [])
        self.assertEqual(len(zugang.hinweise("0.0.0.0", False)), 2)  # nosec B104
        self.assertEqual(len(zugang.hinweise("0.0.0.0", True)), 1)  # nosec B104


class TestWebMitToken(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = hilfe.Ordner()
        cls.k, _ = hilfe.alles(cls.o, '[server]\nhosts = ["suche.lan"]\n')
        cls.httpd = web.server(cls.k, 0, {zugang.TOKEN_VARIABLE: "geheim"})
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.o.aufraeumen()

    def abfrage(self, pfad, token=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        kopf = {"Host": host or f"127.0.0.1:{self.port}"}
        if token:
            kopf["Authorization"] = f"Bearer {token}"
        c.request("GET", pfad, headers=kopf)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_token_fuer_abfragen(self):
        self.assertEqual(self.abfrage("/"), 200, "Oberfläche selbst ohne Token")
        self.assertEqual(self.abfrage("/api/status"), 401)
        self.assertEqual(self.abfrage("/api/status", "falsch"), 401)
        self.assertEqual(self.abfrage("/api/status", "geheim"), 200)

    def test_localhost_bleibt_streng(self):
        self.assertEqual(self.abfrage("/", host=f"suche.lan:{self.port}"), 403, "Liste gilt nur bei anderer Adresse")


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Baustein MCP nicht installiert")
class TestMcpHttp(unittest.TestCase):
    def test_sicherheit_und_token(self):
        from dokumentensuche import mcp_server
        o = hilfe.Ordner()
        try:
            k = o.konfig('[server]\nadresse = "192.0.2.5"\nhosts = ["suche.lan"]\n[[sammlung]]\nname = "a"\n'
                         'pfade = ["@/a"]')
            s = mcp_server.sicherheit(k, 8766)
            self.assertTrue(s.enable_dns_rebinding_protection)
            self.assertIn("suche.lan:8766", s.allowed_hosts)
            k.hosts = ()
            self.assertFalse(mcp_server.sicherheit(k, 8766).enable_dns_rebinding_protection)
            k.adresse = "127.0.0.1"
            self.assertIn("localhost:9999", mcp_server.sicherheit(k, 9999).allowed_hosts)
            asgi = mcp_server.http_app(mcp_server.bauen(k), k, 9999)
            self.assertEqual([r.path for r in asgi.routes], [mcp_server.PFAD])
        finally:
            o.aufraeumen()

        gerufen = []

        async def innen(scope, receive, send):
            gerufen.append(scope["type"])

        async def lauf(app, kopf):
            gesendet = []

            async def senden(nachricht):
                gesendet.append(nachricht)
            await app({"type": "http", "headers": kopf}, None, senden)
            return gesendet
        self.assertIs(mcp_server.mit_token(innen, ""), innen)
        huelle = mcp_server.mit_token(innen, "geheim")
        abgelehnt = asyncio.run(lauf(huelle, []))
        self.assertEqual(abgelehnt[0]["status"], 401)
        self.assertIn((b"www-authenticate", b'Bearer realm="dokumentensuche"'), abgelehnt[0]["headers"])
        asyncio.run(lauf(huelle, [(b"authorization", b"Bearer geheim")]))
        asyncio.run(huelle({"type": "lifespan"}, None, None))
        self.assertEqual(gerufen, ["http", "lifespan"])

    def test_http_lauf(self):
        """Echter Server (uvicorn) auf 127.0.0.1: ohne Token 401, fremder Host 421, Client mit Token ok."""
        import socket
        import time

        import httpx2
        import uvicorn
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        from dokumentensuche import mcp_server
        o = hilfe.Ordner()
        with socket.socket() as frei:
            frei.bind(("127.0.0.1", 0))
            port = frei.getsockname()[1]
        try:
            k, _ = hilfe.alles(o)
            asgi = mcp_server.mit_token(mcp_server.http_app(mcp_server.bauen(k), k, port), "geheim")
            server = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=port, log_level="warning"))
            faden = threading.Thread(target=server.run, daemon=True)
            faden.start()
            frist = time.monotonic() + 30
            while not server.started and time.monotonic() < frist:
                time.sleep(0.05)
            self.assertTrue(server.started)

            def roh(kopf):
                verbindung = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                verbindung.request("POST", mcp_server.PFAD, body=b"{}", headers=kopf)
                return verbindung.getresponse().status
            self.assertEqual(roh({"Content-Type": "application/json"}), 401)
            self.assertEqual(roh({"Authorization": "Bearer geheim", "Host": "evil.example",
                                  "Content-Type": "application/json"}), 421)

            async def ablauf():
                async with httpx2.AsyncClient(headers={"Authorization": "Bearer geheim"}) as netz, \
                        streamable_http_client(f"http://localhost:{port}{mcp_server.PFAD}", http_client=netz) as (
                            lesen, schreiben), ClientSession(lesen, schreiben) as sitzung:
                    await sitzung.initialize()
                    namen = {w.name for w in (await sitzung.list_tools()).tools}
                    antwort = await sitzung.call_tool("suchen", {"frage": "Glaser"})
                    return namen, antwort
            namen, antwort = asyncio.run(asyncio.wait_for(ablauf(), 60))
            self.assertIn("suchen", namen)
            self.assertIn("DIN 4108-3", antwort.content[0].text)
        finally:
            with contextlib.suppress(NameError):
                server.should_exit = True
                faden.join(10)
            o.aufraeumen()


class TestGrossePdf(unittest.TestCase):
    def test_seiten_in_stapeln(self):
        o = hilfe.Ordner()
        try:
            p = o.datei("gross.pdf", hilfe.pdf([f"Seite {i} Wärmeschutz" for i in range(1, 8)], titel="Gross"))
            with mock.patch.object(text, "SEITEN_JE_OEFFNUNG", 3), \
                    mock.patch.object(text, "speicher_freigeben", wraps=text.speicher_freigeben) as frei:
                inhalt = text.pdf(p, 10_000)
            self.assertEqual([s for s, _ in inhalt.seiten], list(range(1, 8)))
            self.assertEqual(inhalt.titel, "Gross")
            self.assertEqual(frei.call_count, 3, "nach jedem Stapel freigeben")
            with mock.patch.object(text, "SEITEN_JE_OEFFNUNG", 2):
                gekuerzt = text.pdf(p, 30)
            self.assertEqual(gekuerzt.gekuerzt, "nach Seite 2 von 7")
        finally:
            o.aufraeumen()

    def test_ohne_malloc_trim(self):
        with mock.patch.object(text.sys, "platform", "win32"):
            self.assertIsNone(text._malloc_trim())
        with mock.patch.object(text, "_TRIM", None):
            text.speicher_freigeben()


if __name__ == "__main__":
    unittest.main()


class TestSynchronOrdner(unittest.TestCase):
    """Synchronisierte Ordner: Vorgabe keine; sonst Hinweis und einmalige Bestätigung beim Aufbau, keine Sperre."""

    def setUp(self):
        self.o = hilfe.Ordner()
        self.addCleanup(self.o.aufraeumen)
        self.sync = self.o.wurzel / "sync"
        self.daten = self.sync / "daten"
        self.daten.mkdir(parents=True)

    def konfig(self, allgemein="", umgebung=None):
        text = allgemein + f'\n[[sammlung]]\nname = "a"\npfade = ["{hilfe.toml(self.o.wurzel)}"]\n'
        return konfig_modul.aus_text(text, self.daten, umgebung={} if umgebung is None else umgebung)

    def test_vorgabe_ohne_sperre(self):
        k = self.konfig()
        self.assertEqual(k.synchronisiert, ())
        self.assertEqual(k.synchron_hinweise(), [])

    def test_hinweis_aus_umgebung_und_konfig(self):
        k = self.konfig(umgebung={konfig_modul.SYNCHRON_VARIABLE: str(self.sync)})
        self.assertEqual(len(k.synchron_hinweise()), 1)
        k = self.konfig(f'[allgemein]\nsynchronisierte_ordner = ["{hilfe.toml(self.sync)}"]\n'
                        f'ki_schluessel_datei = "{hilfe.toml(self.sync / "k.txt")}"')
        self.assertEqual(len(k.synchron_hinweise()), 2)
        self.assertFalse(k.synchron_ok())
        k = self.konfig(f'[allgemein]\nsynchronisierte_ordner = ["{hilfe.toml(self.sync)}"]\nsynchron_bestaetigt = true')
        self.assertTrue(k.synchron_ok())

    def test_bestaetigung_beim_aufbau(self):
        k = self.konfig(f'[allgemein]\nsynchronisierte_ordner = ["{hilfe.toml(self.sync)}"]')
        aufbau = types.SimpleNamespace(befehl="aufbauen", ja=False)
        fehler = io.StringIO()
        with contextlib.redirect_stderr(fehler):
            self.assertFalse(cli._synchron(k, aufbau, eingabe=lambda t: "nein", interaktiv=True))
            self.assertTrue(cli._synchron(k, types.SimpleNamespace(befehl="suchen", ja=False)), "nur Hinweis")
            self.assertTrue(cli._synchron(k, aufbau, interaktiv=False), "ohne Konsole keine Sperre")
            self.assertFalse(k.synchron_ok(), "ohne Konsole nichts gemerkt")
            self.assertTrue(cli._synchron(k, aufbau, eingabe=lambda t: "ja", interaktiv=True))
        self.assertIn("synchronisierten Ordner", fehler.getvalue())
        self.assertTrue(k.synchron_ok())
        self.assertTrue(cli._synchron(k, aufbau, eingabe=lambda t: self.fail("fragt nicht erneut")))
