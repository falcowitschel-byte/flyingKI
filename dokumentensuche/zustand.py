# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""SQLite-Zustand neben dem Index: Dateien (Größe, Änderungszeit, Prüfsumme), Metadaten je Dokument, Nummern,
Verweise und das Nummernregister für die Vervollständigung. Ab 0.2.11 auch die Indexfelder je Dokument (Tabelle
felder, gepackt), damit der Index nach vielen Ersetzungen ohne erneutes Lesen der Dateien neu geschrieben werden kann.
"""
import json
import sqlite3
import time
import zlib

DATEINAME = "zustand.sqlite"
TABELLEN = """
CREATE TABLE IF NOT EXISTS meta (schluessel TEXT PRIMARY KEY, wert TEXT);
CREATE TABLE IF NOT EXISTS dokumente (
  nr INTEGER PRIMARY KEY AUTOINCREMENT, schluessel TEXT UNIQUE NOT NULL, sammlung TEXT NOT NULL, pfad TEXT,
  rel TEXT, groesse INTEGER, mtime REAL, pruefsumme TEXT, endung TEXT, klasse TEXT, titel TEXT,
  dokumentart TEXT, bezeichnung TEXT, nummer TEXT, kern TEXT, teil TEXT, zusatz TEXT, ausgabe TEXT,
  ausgabe_quelle TEXT, kurzname TEXT, stand TEXT, datum INTEGER, seiten INTEGER, abschnitte INTEGER,
  akte TEXT, fehler TEXT, gelesen REAL, gekuerzt TEXT, absender TEXT);
CREATE INDEX IF NOT EXISTS dok_sammlung ON dokumente(sammlung);
CREATE TABLE IF NOT EXISTS nummern (nr INTEGER, nummer TEXT, art TEXT);
CREATE INDEX IF NOT EXISTS nummern_nr ON nummern(nr);
CREATE TABLE IF NOT EXISTS verweise_roh (nr INTEGER, art TEXT, ziel TEXT, anzahl INTEGER);
CREATE INDEX IF NOT EXISTS verweise_roh_nr ON verweise_roh(nr);
CREATE TABLE IF NOT EXISTS verweise (von INTEGER, nach INTEGER, art TEXT, anzahl INTEGER);
CREATE INDEX IF NOT EXISTS verweise_von ON verweise(von);
CREATE INDEX IF NOT EXISTS verweise_nach ON verweise(nach);
CREATE TABLE IF NOT EXISTS register (nummer TEXT, art TEXT, klartext TEXT, pfad TEXT, anzahl INTEGER,
  sammlung TEXT);
CREATE TABLE IF NOT EXISTS register_extra (sammlung TEXT, nummer TEXT, art TEXT, klartext TEXT, pfad TEXT);
CREATE TABLE IF NOT EXISTS felder (nr INTEGER PRIMARY KEY, wert BLOB);
"""
META_FELDER = ("sammlung", "pfad", "rel", "groesse", "mtime", "pruefsumme", "endung", "klasse", "titel",
               "dokumentart", "bezeichnung", "nummer", "kern", "teil", "zusatz", "ausgabe", "ausgabe_quelle",
               "kurzname", "stand", "datum", "seiten", "abschnitte", "akte", "fehler", "gelesen", "gekuerzt",
               "absender")
# seit 0.1.1; ältere Zustände werden ergänzt (feste Anweisungen, keine zusammengesetzten SQL-Texte)
NEUE_SPALTEN = {"gekuerzt": "ALTER TABLE dokumente ADD COLUMN gekuerzt TEXT",
                "absender": "ALTER TABLE dokumente ADD COLUMN absender TEXT"}

# feste Anweisung (gleiche Reihenfolge wie META_FELDER), keine zusammengesetzten SQL-Texte
UPDATE_DOKUMENT = ("UPDATE dokumente SET "
                   "sammlung=?, pfad=?, rel=?, groesse=?, mtime=?, pruefsumme=?, endung=?, "
                   "klasse=?, titel=?, dokumentart=?, bezeichnung=?, nummer=?, kern=?, teil=?, "
                   "zusatz=?, ausgabe=?, ausgabe_quelle=?, kurzname=?, stand=?, datum=?, seiten=?, "
                   "abschnitte=?, akte=?, fehler=?, gelesen=?, gekuerzt=?, absender=?"
                   " WHERE nr=?")


class Zustand:
    def __init__(self, pfad):
        self.pfad = str(pfad)
        self.db = sqlite3.connect(self.pfad, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(TABELLEN)
        vorhanden = {z[1] for z in self.db.execute("PRAGMA table_info(dokumente)")}
        for spalte, anweisung in NEUE_SPALTEN.items():
            if spalte not in vorhanden:
                self.db.execute(anweisung)
        self.db.commit()

    def schliessen(self):
        self.db.close()

    def festschreiben(self):
        self.db.commit()

    # -- Meta
    def meta(self, schluessel, vorgabe=None):
        zeile = self.db.execute("SELECT wert FROM meta WHERE schluessel=?", (schluessel,)).fetchone()
        return json.loads(zeile[0]) if zeile else vorgabe

    def meta_setzen(self, schluessel, wert):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (schluessel, json.dumps(wert, ensure_ascii=False)))

    # -- Dokumente
    def bekannt(self, sammlung):
        """{schluessel: (nr, groesse, mtime, pruefsumme)} einer Sammlung."""
        zeilen = self.db.execute("SELECT schluessel, nr, groesse, mtime, pruefsumme FROM dokumente WHERE sammlung=?",
                                 (sammlung,))
        return {z[0]: (z[1], z[2], z[3], z[4]) for z in zeilen}

    def nummer_fuer(self, schluessel, sammlung):
        zeile = self.db.execute("SELECT nr FROM dokumente WHERE schluessel=?", (schluessel,)).fetchone()
        if zeile:
            return zeile[0]
        return self.db.execute("INSERT INTO dokumente (schluessel, sammlung) VALUES (?, ?)",
                               (schluessel, sammlung)).lastrowid

    def speichern(self, nr, meta, nummern=(), verweise=(), felder=None):
        werte = {k: meta.get(k) for k in META_FELDER}
        werte["akte"] = json.dumps(werte["akte"], ensure_ascii=False) if werte["akte"] else None
        werte["gelesen"] = time.time()
        self.db.execute(UPDATE_DOKUMENT, (*(werte[k] for k in META_FELDER), nr))
        self.db.execute("DELETE FROM nummern WHERE nr=?", (nr,))
        self.db.executemany("INSERT INTO nummern VALUES (?, ?, ?)", [(nr, n, a) for n, a in nummern])
        self.db.execute("DELETE FROM verweise_roh WHERE nr=?", (nr,))
        self.db.executemany("INSERT INTO verweise_roh VALUES (?, ?, ?, ?)", [(nr, a, z, c) for a, z, c in verweise])
        if felder is None:
            self.db.execute("DELETE FROM felder WHERE nr=?", (nr,))
        else:
            gepackt = zlib.compress(json.dumps(felder, ensure_ascii=False).encode(), 6)
            self.db.execute("INSERT OR REPLACE INTO felder VALUES (?, ?)", (nr, gepackt))

    def felder(self, nr):
        """Indexfelder eines Dokuments (index.felder) oder None (gelesen vor 0.2.11)."""
        zeile = self.db.execute("SELECT wert FROM felder WHERE nr=?", (int(nr),)).fetchone()
        return json.loads(zlib.decompress(zeile[0])) if zeile else None

    def ohne_felder(self):
        """Zahl der gelesenen Dokumente ohne gespeicherte Indexfelder."""
        return self.db.execute("SELECT count(*) FROM dokumente WHERE gelesen IS NOT NULL AND nr NOT IN "
                               "(SELECT nr FROM felder)").fetchone()[0]

    def gekuerzte(self, sammlung, alte_grenze):
        """Nummern der Dokumente, die bei kleinerer Grenze abgeschnitten wurden oder abgeschnitten sein könnten:
        mit Kennzeichnung (seit 0.1.1) oder „Text gekürzt“ (0.1.0) oder Textdateien über der alten Grenze."""
        zeilen = self.db.execute(
            "SELECT nr FROM dokumente WHERE sammlung=? AND (coalesce(gekuerzt, '') != '' OR fehler LIKE 'Text gekürzt%'"
            " OR (endung IN ('txt', 'md', 'csv', 'tsv', 'eml', 'html', 'htm', 'vtt', 'srt', 'xlsx', 'xlsm', 'docx',"
            " 'docm', 'pptx') AND groesse > ?))", (sammlung, alte_grenze))
        return {z[0] for z in zeilen}

    def zeit_setzen(self, nr, groesse, mtime):
        self.db.execute("UPDATE dokumente SET groesse=?, mtime=? WHERE nr=?", (groesse, mtime, nr))

    def entfernen(self, nr):
        for sql in ("DELETE FROM dokumente WHERE nr=?", "DELETE FROM nummern WHERE nr=?",
                    "DELETE FROM verweise_roh WHERE nr=?", "DELETE FROM felder WHERE nr=?"):
            self.db.execute(sql, (nr,))

    def dokumente(self, sammlung=None):
        if sammlung:
            zeilen = self.db.execute("SELECT * FROM dokumente WHERE gelesen IS NOT NULL AND sammlung=?", (sammlung,))
        else:
            zeilen = self.db.execute("SELECT * FROM dokumente WHERE gelesen IS NOT NULL")
        return [self._dict(z) for z in zeilen]

    def dokument(self, nr):
        zeile = self.db.execute("SELECT * FROM dokumente WHERE nr=?", (nr,)).fetchone()
        return self._dict(zeile) if zeile else None

    @staticmethod
    def _dict(zeile):
        d = dict(zeile)
        d["akte"] = json.loads(d["akte"]) if d.get("akte") else None
        return d

    def staende_setzen(self, staende):
        self.db.execute("UPDATE dokumente SET stand=NULL")
        self.db.executemany("UPDATE dokumente SET stand=? WHERE nr=?", [(s, nr) for nr, s in staende.items()])

    # -- Register
    def register_extra_setzen(self, sammlung, eintraege):
        self.db.execute("DELETE FROM register_extra WHERE sammlung=?", (sammlung,))
        self.db.executemany("INSERT INTO register_extra VALUES (?, ?, ?, ?, ?)",
                            [(sammlung, e["nummer"], e["art"], e["klartext"], e.get("pfad", "")) for e in eintraege])

    def zahlen(self):
        z = self.db.execute("SELECT count(*), coalesce(sum(abschnitte), 0) FROM dokumente WHERE gelesen IS NOT NULL")
        dokumente, abschnitte = z.fetchone()
        gekuerzt = self.db.execute("SELECT count(*) FROM dokumente WHERE gelesen IS NOT NULL AND "
                                   "coalesce(gekuerzt, '') != ''").fetchone()[0]
        return {"dokumente": dokumente, "abschnitte": abschnitte, "gekuerzt": gekuerzt,
                "je_sammlung": dict(self.db.execute(
                    "SELECT sammlung, count(*) FROM dokumente WHERE gelesen IS NOT NULL GROUP BY sammlung"))}
