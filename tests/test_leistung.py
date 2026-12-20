# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Leistungsmodus mit vorgetäuschten Systemwerten für Linux, Windows und macOS."""
import ctypes
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hilfe import PAKET  # noqa: F401
from dokumentensuche import leistung


def _schreiben(wurzel, rel, text):
    pfad = Path(wurzel) / rel
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.write_text(text, encoding="utf-8")


class TestLinux(unittest.TestCase):
    def setUp(self):
        self.wurzel = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.wurzel)

    def test_cgroup_grenzen_und_akku(self):
        _schreiben(self.wurzel, "proc/meminfo", "MemTotal: 16000000 kB\nMemAvailable:    8388608 kB\n")
        _schreiben(self.wurzel, "proc/self/cgroup", "0::/system.slice/lauf.service\n")
        _schreiben(self.wurzel, "sys/fs/cgroup/system.slice/lauf.service/memory.max", str(300 * 2**20))
        _schreiben(self.wurzel, "sys/fs/cgroup/system.slice/lauf.service/memory.current", str(20 * 2**20))
        _schreiben(self.wurzel, "sys/fs/cgroup/system.slice/lauf.service/cpu.max", "100000 100000")
        _schreiben(self.wurzel, "sys/class/power_supply/BAT0/type", "Battery")
        _schreiben(self.wurzel, "sys/class/power_supply/BAT0/capacity", "42")
        _schreiben(self.wurzel, "sys/class/power_supply/BAT0/status", "Discharging")
        _schreiben(self.wurzel, "sys/firmware/acpi/platform_profile", "low-power")
        werte = leistung.werte_linux(self.wurzel, befehl=lambda a: None)
        self.assertEqual((werte["frei_mb"], werte["kerne"], werte["netz"], werte["akku_prozent"]),
                         (280, 1, False, 42))
        self.assertTrue(werte["sparmodus"])
        m = leistung.ermitteln(werte, {})
        self.assertEqual(m["modus"], "sparsam")
        self.assertIn("Akkubetrieb (42 %)", m["hinweis"])
        self.assertIn("Energiesparen", m["hinweis"])
        self.assertIn("nur 0,3 GB frei", m["hinweis"])
        self.assertFalse(m["reranker_erlaubt"])
        self.assertEqual(m["aufbau"], {"faeden": 1, "heap_mb": 40, "pause_ms": 5})

    def test_netzteil_und_powerprofile(self):
        _schreiben(self.wurzel, "proc/meminfo", "MemAvailable:    8388608 kB\n")
        _schreiben(self.wurzel, "sys/class/power_supply/AC/type", "Mains")
        _schreiben(self.wurzel, "sys/class/power_supply/AC/online", "1")
        _schreiben(self.wurzel, "sys/class/power_supply/BAT0/type", "Battery")
        _schreiben(self.wurzel, "sys/class/power_supply/BAT0/status", "Charging")
        werte = leistung.werte_linux(self.wurzel, befehl=lambda a: "balanced\n")
        self.assertTrue(werte["netz"])
        self.assertFalse(werte["sparmodus"])
        werte["kerne"] = 8
        m = leistung.ermitteln(werte, {})
        self.assertEqual(m["modus"], "stark")
        self.assertTrue(m["reranker_erlaubt"])
        self.assertIn("8,0 GB frei", m["hinweis"])
        self.assertEqual(m["faeden"], 4)  # Suche (Reranker, Bedeutung), seit 0.2.11 gemessen 4; Aufbau 4
        self.assertEqual(m["aufbau"]["faeden"], 4)

    def test_nur_akku_ohne_status_gilt_als_netz(self):
        _schreiben(self.wurzel, "sys/class/power_supply/BAT0/type", "Battery")
        self.assertTrue(leistung.werte_linux(self.wurzel, befehl=lambda a: None)["netz"])

    def test_echtes_system_liefert_werte(self):
        werte = leistung.werte_lesen("Linux")
        self.assertIn("frei_mb", werte)


class _Kernel32:
    def __init__(self, netz=1, prozent=80, flag=0, spar=0, frei_mb=4096, ok=True):
        self.netz, self.prozent, self.flag, self.spar, self.frei, self.ok = netz, prozent, flag, spar, frei_mb, ok

    def GetSystemPowerStatus(self, ref):  # noqa: N802 - Name der Windows-API
        s = ctypes.cast(ref, ctypes.POINTER(leistung._Strom)).contents
        s.ACLineStatus, s.BatteryLifePercent, s.BatteryFlag, s.SystemStatusFlag = \
            self.netz, self.prozent, self.flag, self.spar
        return self.ok

    def GlobalMemoryStatusEx(self, ref):  # noqa: N802
        s = ctypes.cast(ref, ctypes.POINTER(leistung._Speicher)).contents
        s.ullAvailPhys = self.frei * 2**20
        return self.ok


class TestWindows(unittest.TestCase):
    def test_netz_und_speicher(self):
        werte = leistung.werte_windows(_Kernel32())
        self.assertEqual((werte["netz"], werte["akku_prozent"], werte["sparmodus"], werte["frei_mb"]),
                         (True, 80, False, 4096))

    def test_akku_energiesparen(self):
        werte = leistung.werte_windows(_Kernel32(netz=0, prozent=30, spar=1))
        werte["kerne"] = 8
        m = leistung.ermitteln(werte, {})
        self.assertEqual(m["modus"], "sparsam")
        self.assertIn("Akkubetrieb (30 %)", m["hinweis"])
        self.assertIn("Energiesparen", m["hinweis"])

    def test_ohne_akku_und_api_fehler(self):
        werte = leistung.werte_windows(_Kernel32(prozent=255, flag=128))
        self.assertIsNone(werte["akku_prozent"])
        werte = leistung.werte_windows(_Kernel32(ok=False))
        self.assertIsNone(werte["frei_mb"])
        self.assertIn("freier Speicher unbekannt", leistung.ermitteln(werte, {})["hinweis"])


class TestMacos(unittest.TestCase):
    AUSGABEN = {
        "pmset -g batt": "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t55%; discharging;",
        "pmset -g": "System-wide power settings:\n lowpowermode         1\n",
        "vm_stat": "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:  100000.\n"
                   "Pages inactive:  50000.\nPages speculative:  10000.\n",
        "sysctl -n hw.ncpu": "10\n",
    }

    def test_akku_sparmodus_speicher(self):
        werte = leistung.werte_macos(lambda a: self.AUSGABEN.get(" ".join(a)))
        self.assertEqual(werte, {"frei_mb": 2500, "netz": False, "akku_prozent": 55, "sparmodus": True,
                                 "kerne": 10})
        self.assertEqual(leistung.ermitteln(werte, {})["modus"], "sparsam")

    def test_netz(self):
        werte = leistung.werte_macos(lambda a: "Now drawing from 'AC Power'" if a[-1] == "batt" else None)
        self.assertTrue(werte["netz"])
        self.assertIsNone(werte["frei_mb"])


class TestVorgabe(unittest.TestCase):
    def test_umgebung_und_zwischenspeicher(self):
        with mock.patch.dict(os.environ, {"DOKUMENTENSUCHE_MODUS": "stark"}):
            self.assertEqual(leistung.modus()["modus"], "stark")
            self.assertIn("festgelegt", leistung.modus()["hinweis"])
        with mock.patch.dict(os.environ, {"DOKUMENTENSUCHE_MODUS": "sparsam"}):
            self.assertEqual(leistung.modus()["modus"], "sparsam")
            erster = leistung.modus()
            self.assertIs(leistung.modus(), erster, "zwischengespeichert")
            self.assertEqual(leistung.modus(neu=True)["modus"], "sparsam")

    def test_befehl(self):
        self.assertIsNone(leistung._befehl(["/nicht/vorhanden/xyz"]))
        self.assertEqual(leistung._befehl(["echo", "a"]).strip(), "a")
        self.assertIsNone(leistung._befehl(["false"]))


if __name__ == "__main__":
    unittest.main()
