# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Leistungsstufe je nach Rechner (Netz/Akku, Energiesparen, Speicher, Kerne): akku, laptop, pc oder max.

Nur Standardbibliothek, damit auch die Normensuche dieses Modul über seinen Pfad laden kann.
Übersteuern mit DOKUMENTENSUCHE_MODUS=auto|akku|laptop|pc|max (oder [allgemein] stufe); die alten Namen gelten
weiter: sparsam = akku, stark = pc.

- akku: Akku, Energiesparen, unter 1,5 GB frei oder unter 4 Kerne. Ohne Reranker, 2 Fäden.
- laptop: Netzbetrieb, Rechner mit weniger als rund 12 GB Arbeitsspeicher. Reranker (int8), 4 Fäden.
- pc: Netzbetrieb ab rund 12 GB Arbeitsspeicher (oder Größe unbekannt). Reranker ungerundet, falls vorhanden
  (model_genau.onnx), sonst int8; bis 8 Fäden.
- max: nur ausdrücklich (Server, Gutachten). Wie pc, dazu mehr Abschnitte für den Reranker, ein zweiter Durchgang
  mit den besten reinen Wort- und Bedeutungstreffern und mindestens 10 Treffer; Zeit zweitrangig.

Ab 0.2.11 begrenzt die Stufe auch die Fäden der Rechenbibliotheken (numpy/OpenBLAS, OpenMP, MKL, tokenizers/Rayon):
ohne Grenze rechnet OpenBLAS mit allen Kernen des Rechners und wird unter einer Kernquote gedrosselt. Gesetzt wird beim
Ermitteln der Stufe, also bevor numpy, onnxruntime oder tokenizers geladen sind; Umgebungsvariablen des Nutzers
(OPENBLAS_NUM_THREADS usw.) haben Vorrang. Wechselt die Stufe, nachdem numpy geladen ist, bleibt dessen Grenze bis
zum Neustart; ONNX Runtime folgt der Stufe je Sitzung.
Das Feld „modus“ bleibt für ältere Aufrufer: sparsam bei akku, sonst stark.
"""
import ctypes
import os
import platform
import re
import subprocess  # nosec B404 # nur feste Systembefehle ohne Shell (powerprofilesctl, pmset, vm_stat)
import sys
import time
from pathlib import Path

FREI_MB_MIN = 1536
KERNE_MIN = 4
PC_AB_MB = 12000  # ab so viel Arbeitsspeicher (gesamt bzw. Grenze der cgroup) Stufe pc, darunter laptop
STARK = "stark"
SPARSAM = "sparsam"
AKKU, LAPTOP, PC, MAX = "akku", "laptop", "pc", "max"
ALT = {SPARSAM: AKKU, STARK: PC}  # frühere Modusnamen
# Je Stufe: Fäden der Suche (höchstens, begrenzt durch die Kerne), Kandidaten, Reranker erlaubt / ungerundet,
# Abschnitte für den Reranker, zweiter Durchgang (je so viele reine Wort- und Bedeutungstreffer zusätzlich),
# Mindestzahl der Treffer, Aufbau. Budgets (Vorschlag): akku ≤ 1 GB, laptop ≤ 2 GB, pc ≤ 4 GB, max ohne Grenze.
# "bibliothek": Fäden der Rechenbibliotheken (gemessen 20.12.2026, Prüfbank 626 Normen mit Bedeutungssuche).
# "faeden" bei pc seit 0.2.11 4 statt 8: gleiche Treffer, p50 86 statt 160 ms (gleiche Messung).
STUFEN = {
    AKKU: {"faeden": 2, "kandidaten": 25, "reranker_erlaubt": False, "reranker_genau": False, "nachsortieren": 20,
           "bibliothek": 1, "zweiter_durchgang": 0, "anzahl_min": 0,
           "aufbau": {"faeden": 1, "heap_mb": 40, "pause_ms": 5}},
    LAPTOP: {"faeden": 4, "kandidaten": 60, "reranker_erlaubt": True, "reranker_genau": False, "nachsortieren": 20,
             "bibliothek": 2, "zweiter_durchgang": 0, "anzahl_min": 0,
             "aufbau": {"faeden": 2, "heap_mb": 64, "pause_ms": 0}},
    PC: {"faeden": 4, "kandidaten": 60, "reranker_erlaubt": True, "reranker_genau": True, "nachsortieren": 20,
         "bibliothek": 2, "zweiter_durchgang": 0, "anzahl_min": 0,
         "aufbau": {"faeden": 4, "heap_mb": 128, "pause_ms": 0}},
    MAX: {"faeden": 16, "kandidaten": 100, "reranker_erlaubt": True, "reranker_genau": True, "nachsortieren": 20,
          "bibliothek": 4, "zweiter_durchgang": 5, "anzahl_min": 10,
          "aufbau": {"faeden": 8, "heap_mb": 256, "pause_ms": 0}},
}
ZWISCHENSPEICHER_S = 30
_letzter = {}
# Fäden der Rechenbibliotheken: numpy (OpenBLAS), OpenMP, MKL und tokenizers (Rayon)
BIBLIOTHEKEN = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "RAYON_NUM_THREADS")
GELADEN = ("numpy", "onnxruntime", "tokenizers")
VOM_NUTZER = frozenset(name for name in BIBLIOTHEKEN if os.environ.get(name, "").strip())


def _lesen(pfad):
    try:
        return Path(pfad).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _befehl(argumente):
    """Festen Systembefehl ohne Shell ausführen; fehlt er, None."""
    try:
        # nosec B603: nur die festen Befehle dieses Moduls, Argumente als Liste, keine Shell
        aus = subprocess.run(argumente, capture_output=True, text=True, timeout=3, check=False)  # nosec B603
    except (OSError, subprocess.SubprocessError):
        return None
    return aus.stdout if aus.returncode == 0 else None


# ---------------------------------------------------------------- Linux

def _cgroup(wurzel):
    """Grenzen der eigenen cgroup v2 (systemd-run, Container): (frei_mb, kerne, grenze_mb), unbekannt je None."""
    zeile = _lesen(wurzel / "proc/self/cgroup") or ""
    treffer = re.search(r"^0::(/.*)$", zeile, re.M)
    if not treffer:
        return None, None, None
    ordner = wurzel / "sys/fs/cgroup" / treffer.group(1).lstrip("/")
    frei = kerne = grenze_mb = None
    grenze, belegt = _lesen(ordner / "memory.max"), _lesen(ordner / "memory.current")
    if grenze and grenze.isdigit():
        grenze_mb = int(grenze) // 2**20
    if grenze and grenze.isdigit() and belegt and belegt.isdigit():
        frei = max(0, int(grenze) - int(belegt)) // 2**20
    cpu = (_lesen(ordner / "cpu.max") or "").split()
    if len(cpu) == 2 and cpu[0].isdigit() and cpu[1].isdigit() and int(cpu[1]):
        kerne = max(1, int(cpu[0]) // int(cpu[1]))
    return frei, kerne, grenze_mb


def _akku_stand(geraet):
    stand = _lesen(geraet / "capacity")
    return int(stand) if stand and stand.isdigit() else None


def _linux_strom(wurzel):
    netz, akku, akku_vorhanden = None, None, False
    basis = wurzel / "sys/class/power_supply"
    for geraet in sorted(basis.iterdir()) if basis.is_dir() else []:
        art = _lesen(geraet / "type")
        if art == "Mains" and _lesen(geraet / "online") == "1":
            netz = True
        elif art == "Battery":
            akku_vorhanden = True
            stand = _akku_stand(geraet)
            akku = stand if stand is not None else akku
            if _lesen(geraet / "status") == "Discharging" and netz is None:
                netz = False
    if akku_vorhanden and netz is None:
        netz = True  # lädt oder voll: Netzteil steckt
    return netz, akku


def _linux_sparmodus(wurzel, befehl):
    profil = _lesen(wurzel / "sys/firmware/acpi/platform_profile")
    if profil:
        return profil in ("low-power", "quiet", "cool")
    aus = befehl(["powerprofilesctl", "get"])
    return None if aus is None else aus.strip() == "power-saver"


def werte_linux(wurzel="/", befehl=_befehl):
    wurzel = Path(wurzel)
    frei = gesamt = None
    meminfo = _lesen(wurzel / "proc/meminfo") or ""
    treffer = re.search(r"^MemAvailable:\s+(\d+)\s*kB", meminfo, re.M)
    if treffer:
        frei = int(treffer.group(1)) // 1024
    treffer = re.search(r"^MemTotal:\s+(\d+)\s*kB", meminfo, re.M)
    if treffer:
        gesamt = int(treffer.group(1)) // 1024
    try:
        kerne = len(os.sched_getaffinity(0)) if str(wurzel) == "/" else os.cpu_count()
    except AttributeError:  # pragma: no cover - nur ohne sched_getaffinity
        kerne = os.cpu_count()
    cg_frei, cg_kerne, cg_grenze = _cgroup(wurzel)
    if cg_frei is not None:
        frei = cg_frei if frei is None else min(frei, cg_frei)
    if cg_grenze is not None:
        gesamt = cg_grenze if gesamt is None else min(gesamt, cg_grenze)
    if cg_kerne is not None:
        kerne = min(kerne or cg_kerne, cg_kerne)
    netz, akku = _linux_strom(wurzel)
    return {"frei_mb": frei, "netz": netz, "akku_prozent": akku,
            "sparmodus": _linux_sparmodus(wurzel, befehl), "kerne": kerne, "gesamt_mb": gesamt}


# ---------------------------------------------------------------- Windows

class _Strom(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


class _Speicher(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def werte_windows(kernel32=None):
    """GetSystemPowerStatus (ACLineStatus, SystemStatusFlag = Energiesparen) und GlobalMemoryStatusEx."""
    if kernel32 is None:  # pragma: no cover - nur unter Windows
        kernel32 = ctypes.windll.kernel32
    strom = _Strom()
    netz = akku = sparen = None
    if kernel32.GetSystemPowerStatus(ctypes.byref(strom)):
        netz = {0: False, 1: True}.get(strom.ACLineStatus)
        akku = None if strom.BatteryLifePercent == 255 or strom.BatteryFlag & 128 else strom.BatteryLifePercent
        sparen = bool(strom.SystemStatusFlag & 1)
    speicher = _Speicher()
    speicher.dwLength = ctypes.sizeof(_Speicher)
    ok = kernel32.GlobalMemoryStatusEx(ctypes.byref(speicher))
    frei = speicher.ullAvailPhys // 2**20 if ok else None
    gesamt = speicher.ullTotalPhys // 2**20 if ok and speicher.ullTotalPhys else None
    return {"frei_mb": frei, "netz": netz, "akku_prozent": akku, "sparmodus": sparen, "kerne": os.cpu_count(),
            "gesamt_mb": gesamt}


# ---------------------------------------------------------------- macOS

def werte_macos(befehl=_befehl):
    batt = befehl(["pmset", "-g", "batt"]) or ""
    netz = None
    if "AC Power" in batt:
        netz = True
    elif "Battery Power" in batt:
        netz = False
    stand = re.search(r"(\d{1,3})%", batt)
    einstellungen = befehl(["pmset", "-g"]) or ""
    spar = re.search(r"^\s*lowpowermode\s+(\d)", einstellungen, re.M)
    vm = befehl(["vm_stat"]) or ""
    seite = re.search(r"page size of (\d+) bytes", vm)
    frei = None
    if seite:
        seiten = sum(int(m.group(2)) for m in re.finditer(r"Pages (free|inactive|speculative):\s+(\d+)", vm))
        frei = seiten * int(seite.group(1)) // 2**20
    kerne = befehl(["sysctl", "-n", "hw.ncpu"])
    gesamt = befehl(["sysctl", "-n", "hw.memsize"])
    aus = {"frei_mb": frei, "netz": netz, "akku_prozent": int(stand.group(1)) if stand else None,
           "sparmodus": spar.group(1) == "1" if spar else None,
           "kerne": int(kerne) if kerne and kerne.strip().isdigit() else os.cpu_count()}
    if gesamt and gesamt.strip().isdigit():
        aus["gesamt_mb"] = int(gesamt) // 2**20
    return aus


def werte_lesen(system=None):
    system = system or platform.system()
    if system == "Windows":  # pragma: no cover - nur unter Windows
        return werte_windows()
    if system == "Darwin":  # pragma: no cover - nur unter macOS
        return werte_macos()
    return werte_linux()


# ---------------------------------------------------------------- Entscheidung

def _gb(mb):
    return f"{mb / 1024:.1f}".replace(".", ",") + " GB"


def _gruende(werte):
    gruende = []
    if werte.get("netz") is False:
        stand = werte.get("akku_prozent")
        gruende.append("Akkubetrieb" + (f" ({stand} %)" if stand is not None else ""))
    if werte.get("sparmodus"):
        gruende.append("Energiesparen")
    frei = werte.get("frei_mb")
    if frei is None:
        gruende.append("freier Speicher unbekannt")
    elif frei < FREI_MB_MIN:
        gruende.append(f"nur {_gb(frei)} frei")
    if (werte.get("kerne") or 1) < KERNE_MIN:
        gruende.append(f"nur {werte.get('kerne') or 1} Kern(e)")
    return gruende


def _verbinden(teile):
    return teile[0] if len(teile) == 1 else ", ".join(teile[:-1]) + " und " + teile[-1]


def stufe_von(name):
    """Stufe zu einem Namen (auch sparsam/stark), sonst None (= automatisch)."""
    name = (name or "").strip().lower()
    name = ALT.get(name, name)
    return name if name in STUFEN else None


def _stufe_hinweis(vorgabe, gruende, werte):
    fest = stufe_von(vorgabe)
    if fest:
        return fest, f"Stufe {fest} per DOKUMENTENSUCHE_MODUS festgelegt" + (
            f" ({vorgabe})" if vorgabe != fest else "")
    if gruende:
        return AKKU, _verbinden(gruende) + ": Stufe akku (sparsamer Modus), Ergebnis ohne Nachsortierung"
    gesamt = werte.get("gesamt_mb")
    stufe = LAPTOP if gesamt is not None and gesamt < PC_AB_MB else PC
    speicher = f", {_gb(gesamt)} gesamt" if gesamt else ""
    return stufe, (f"Netzbetrieb, {_gb(werte.get('frei_mb'))} frei{speicher}, {werte.get('kerne')} Kerne: "
                   f"Stufe {stufe} (starker Modus), Nachsortierung erlaubt")


def ermitteln(werte=None, umgebung=None, fest=""):
    """Stufe aus Systemwerten. werte und umgebung lassen sich für Tests vorgeben; fest = Stufe ohne Systemabfrage
    (Baustein leistungsmodus aus oder [allgemein] stufe)."""
    umgebung = os.environ if umgebung is None else umgebung
    vorgabe = (umgebung.get("DOKUMENTENSUCHE_MODUS") or fest or "auto").strip().lower()
    if werte is None:
        werte = {"kerne": os.cpu_count()} if stufe_von(vorgabe) else werte_lesen()
    gruende = _gruende(werte)
    stufe, hinweis = _stufe_hinweis(vorgabe, gruende, werte)
    if fest and not umgebung.get("DOKUMENTENSUCHE_MODUS"):
        hinweis = f"Stufe {stufe} fest eingestellt" + (
            " (Baustein leistungsmodus aus)" if fest == SPARSAM else " ([allgemein] stufe)")
    kerne = werte.get("kerne") or 1
    s = STUFEN[stufe]
    aufbau = dict(s["aufbau"], faeden=min(s["aufbau"]["faeden"], kerne))
    return {"modus": SPARSAM if stufe == AKKU else STARK, "stufe": stufe, "hinweis": hinweis, "gruende": gruende,
            "werte": werte, "faeden": min(s["faeden"], kerne), "bibliothek": min(s["bibliothek"], kerne),
            "kandidaten": s["kandidaten"],
            "reranker_erlaubt": s["reranker_erlaubt"], "reranker_genau": s["reranker_genau"],
            "nachsortieren": s["nachsortieren"], "zweiter_durchgang": s["zweiter_durchgang"],
            "anzahl_min": s["anzahl_min"], "aufbau": aufbau}


_fest = {}


def festlegen(name):
    """Feste Stufe ohne Abfrage des Systems (Baustein leistungsmodus aus oder [allgemein] stufe);
    DOKUMENTENSUCHE_MODUS hat Vorrang. Leer = automatisch."""
    if _fest.get("modus", "") != name:
        _fest["modus"] = name
        _letzter.clear()


def einstellen(konfig):
    """[allgemein] stufe und Baustein leistungsmodus aus der Konfiguration übernehmen."""
    stufe = stufe_von(getattr(konfig, "stufe", ""))
    festlegen(stufe or ("" if konfig.an("leistungsmodus") else SPARSAM))


def bibliotheken_begrenzen(wert, umgebung=None, vom_nutzer=None):
    """Fäden von numpy/OpenBLAS, OpenMP, MKL und tokenizers auf die Stufe setzen (wert aus ermitteln). Wirkt nur,
    solange die Bibliotheken noch nicht geladen sind; Variablen, die der Nutzer selbst gesetzt hat, bleiben.
    -> {Variable: Wert} der gesetzten Variablen."""
    umgebung = os.environ if umgebung is None else umgebung
    vom_nutzer = VOM_NUTZER if vom_nutzer is None else vom_nutzer
    gesetzt = {name: str(max(1, wert["bibliothek"])) for name in BIBLIOTHEKEN if name not in vom_nutzer}
    umgebung.update(gesetzt)
    return gesetzt


def bibliotheken_geladen():
    """Sind numpy, onnxruntime oder tokenizers schon geladen (dann wirkt eine neue Grenze erst nach Neustart)?"""
    return any(name in sys.modules for name in GELADEN)


def bibliotheken_vorbereiten():
    """Vor dem ersten Laden von numpy, onnxruntime oder tokenizers aufrufen: ermittelt die Stufe (falls noch nicht
    geschehen) und setzt damit die Fäden der Bibliotheken."""
    if not bibliotheken_geladen():
        modus()


def modus(neu=False):
    """Zwischengespeicherter Modus (30 s), damit nicht jede Anfrage das System befragt. Setzt beim Ermitteln die
    Fäden der Rechenbibliotheken (bibliotheken_begrenzen), bevor numpy oder onnxruntime geladen werden."""
    jetzt = time.monotonic()
    vorgabe = os.environ.get("DOKUMENTENSUCHE_MODUS", "") or _fest.get("modus", "")
    if neu or not _letzter or jetzt - _letzter["zeit"] > ZWISCHENSPEICHER_S or _letzter["vorgabe"] != vorgabe:
        _letzter.update(zeit=jetzt, vorgabe=vorgabe, wert=ermitteln(fest=_fest.get("modus", "")))
        if not bibliotheken_geladen():
            bibliotheken_begrenzen(_letzter["wert"])
    return _letzter["wert"]
