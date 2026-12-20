# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Synthetische Testdaten: kleine PDF, DOCX, XLSX, PPTX, EML ohne fremde Bibliotheken. Keine echten Inhalte."""
import io
import os
import shutil
import sys
import tempfile
import zipfile
from email.message import EmailMessage
from pathlib import Path

PAKET = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PAKET))
os.environ.setdefault("DOKUMENTENSUCHE_MODUS", "sparsam")


_ALT = []


def alte_vorgaben_an():
    """Vorgaben bis 0.2.10: Bedeutungssuche und Fragenbrücke an, Nachsortierung „allein“."""
    from unittest import mock
    from dokumentensuche import konfig
    _ALT.extend([mock.patch.dict(konfig.BAUSTEINE, {"bedeutung": True, "fragenbruecke": True}),
                 mock.patch.object(konfig, "NACHSORTIERUNG_VORGABE", "allein")])
    for p in _ALT:
        p.start()


def alte_vorgaben_aus():
    while _ALT:
        _ALT.pop().stop()


def _pdf_text(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf(seiten, titel=None):
    """Minimale PDF mit einer Textzeile je Zeile und Seite (Helvetica, WinAnsi)."""
    objekte = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kinder = []
    for text in seiten:
        zeilen = text.split("\n") if text else []
        strom = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({_pdf_text(z)}) '" for z in zeilen) + " ET"
        daten = strom.encode("cp1252")
        objekte.append(f"<< /Length {len(daten)} >>\nstream\n".encode("cp1252") + daten + b"\nendstream")
        inhalt = len(objekte)
        objekte.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
                       f"/Contents {inhalt} 0 R >>")
        kinder.append(f"{len(objekte)} 0 R")
    objekte[1] = f"<< /Type /Pages /Kids [{' '.join(kinder)}] /Count {len(kinder)} >>"
    info = None
    if titel:
        objekte.append(f"<< /Title ({_pdf_text(titel)}) >>")
        info = len(objekte)
    aus, lagen = bytearray(b"%PDF-1.4\n"), []
    for nr, obj in enumerate(objekte, 1):
        lagen.append(len(aus))
        roh = obj if isinstance(obj, bytes) else obj.encode("cp1252")
        aus += f"{nr} 0 obj\n".encode() + roh + b"\nendobj\n"
    xref = len(aus)
    aus += f"xref\n0 {len(objekte) + 1}\n0000000000 65535 f \n".encode()
    aus += b"".join(f"{lage:010d} 00000 n \n".encode() for lage in lagen)
    anhang = f" /Info {info} 0 R" if info else ""
    aus += f"trailer\n<< /Size {len(objekte) + 1} /Root 1 0 R{anhang} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(aus)


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
KERN = ('<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
        'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{}</dc:title>'
        '</cp:coreProperties>')


def docx(absaetze, titel=""):
    """absaetze: [(stil oder None, text)]"""
    koerper = "".join(
        f'<w:p>{f"<w:pPr><w:pStyle w:val={chr(34)}{stil}{chr(34)}/></w:pPr>" if stil else ""}'
        f'<w:r><w:t>{text}</w:t></w:r></w:p>' for stil, text in absaetze)
    return _zip({"word/document.xml": f'<?xml version="1.0"?><w:document {W}><w:body>{koerper}</w:body></w:document>',
                 "docProps/core.xml": KERN.format(titel)})


def xlsx(blaetter):
    """blaetter: {name: [[zelle, …], …]}; Texte als sharedStrings, Zahlen direkt."""
    geteilt, dateien, rels, liste = [], {}, [], []
    for nr, (name, zeilen) in enumerate(blaetter.items(), 1):
        z_xml = ""
        for r, zeile in enumerate(zeilen, 1):
            zellen = ""
            for wert in zeile:
                if isinstance(wert, str):
                    geteilt.append(wert)
                    zellen += f'<c t="s"><v>{len(geteilt) - 1}</v></c>'
                else:
                    zellen += f"<c><v>{wert}</v></c>"
            z_xml += f'<row r="{r}">{zellen}</row>'
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        dateien[f"xl/worksheets/sheet{nr}.xml"] = f"<worksheet {ns}><sheetData>{z_xml}</sheetData></worksheet>"
        rels.append(f'<Relationship Id="rId{nr}" Target="worksheets/sheet{nr}.xml"/>')
        liste.append(f'<sheet name="{name}" sheetId="{nr}" r:id="rId{nr}"/>')
    ns = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    dateien["xl/workbook.xml"] = f"<workbook {ns}><sheets>{''.join(liste)}</sheets></workbook>"
    dateien["xl/_rels/workbook.xml.rels"] = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(rels) + "</Relationships>")
    si = "".join(f"<si><t>{t}</t></si>" for t in geteilt)
    dateien["xl/sharedStrings.xml"] = (
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{si}</sst>')
    return _zip(dateien)


def pptx(folien):
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    dateien = {}
    for nr, absaetze in enumerate(folien, 1):
        ps = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in absaetze)
        dateien[f"ppt/slides/slide{nr}.xml"] = f"<p:sld {a} xmlns:p=\"p\"><a:txBody>{ps}</a:txBody></p:sld>"
    return _zip(dateien)


def _zip(dateien):
    """ZIP im Speicher (eine Temp-Datei bliebe unter Windows offen und ließe sich nicht löschen)."""
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        for name, inhalt in dateien.items():
            z.writestr(name, inhalt)
    return puffer.getvalue()


def eml(betreff, text, html=False, anhang=None, datum="Mon, 07 Dec 2026 10:00:00 +0100"):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"], m["Date"] = betreff, "absender@example.org", "empfang@example.org", datum
    if html:
        m.set_content(text, subtype="html")
    else:
        m.set_content(text)
    if anhang:
        m.add_attachment(b"x", maintype="application", subtype="octet-stream", filename=anhang)
    return m.as_bytes()


def toml(pfad):
    """Pfad für einen TOML-String in "…": \\ verdoppeln (Windows-Pfade wie C:\\Users wären sonst ein Escape)."""
    return str(pfad).replace("\\", "\\\\")


class Ordner:
    """Temporärer Arbeitsordner mit Datenordner und Sammlungen; räumt sich selbst auf."""

    def __init__(self):
        self.wurzel = Path(tempfile.mkdtemp(prefix="dokumentensuche-test-"))
        self.daten = self.wurzel / "daten"

    def datei(self, rel, inhalt):
        pfad = self.wurzel / rel
        pfad.parent.mkdir(parents=True, exist_ok=True)
        pfad.write_bytes(inhalt if isinstance(inhalt, bytes) else inhalt.encode("utf-8"))
        return pfad

    @property
    def toml(self):
        """Wurzel für TOML-Text in "…" (siehe toml())."""
        return toml(self.wurzel)

    def konfig(self, text, name="dokumentensuche.toml"):
        from dokumentensuche import konfig
        pfad = self.datei(name, text.replace("@", self.toml))
        return konfig.laden(pfad, {"DOKUMENTENSUCHE_HOME": str(self.daten)})

    def aufraeumen(self):
        shutil.rmtree(self.wurzel, ignore_errors=True)


def normsammlung(o):
    """Kleine Normen-Sammlung mit Ausgabenkette, Beiblatt, Verweisen, Gesetz und Förderrichtlinie."""
    o.datei("normen/DIN 4108/DIN 4108-2_2013-02.pdf", pdf([
        "DIN 4108-2\nFebruar 2013\nWärmeschutz und Energie-Einsparung in Gebäuden\n"
        "Teil 2: Mindestanforderungen an den Wärmeschutz\nErsatz für DIN 4108-2:2003-07",
        "DIN 4108-2:2013-02\nInhalt\n1 Anwendungsbereich .......... 3\n2 Normative Verweisungen .......... 4\n"
        "3 Begriffe .......... 5",
        "DIN 4108-2:2013-02\n1 Anwendungsbereich\nDiese Norm legt Mindestanforderungen an die Wärmedämmung "
        "von Bauteilen fest.\nTabelle 3 — Mindestwerte für Wärmedurchlasswiderstände\n"
        "Verweis auf DIN EN ISO 6946 und DIN 4108-3.",
        "DIN 4108-2:2013-02\n4 Sommerlicher Wärmeschutz\nDer Sonneneintragskennwert ist nach Tabelle 3 und "
        "Tabelle 9 zu begrenzen.",
    ]))
    o.datei("normen/DIN 4108/DIN 4108-2_2003-07.pdf", pdf([
        "DIN 4108-2\nJuli 2003\nWärmeschutz und Energie-Einsparung in Gebäuden\nMindestanforderungen",
        "DIN 4108-2:2003-07\nMindestwärmeschutz alte Ausgabe Wärmebrücken",
    ]))
    o.datei("normen/DIN 4108/DIN 4108 Beiblatt 2_2019-06.pdf", pdf([
        "DIN 4108 Beiblatt 2\nJuni 2019\nWärmebrücken Planungs- und Ausführungsbeispiele",
    ]))
    o.datei("normen/DIN 4108/DIN 4108-3_2018-10.pdf", pdf([
        "DIN 4108-3\nOktober 2018\nKlimabedingter Feuchteschutz\nTauwasser Glaser-Verfahren",
    ]))
    o.datei("normen/DIN EN ISO 6946/DIN EN ISO 6946_2018-03.pdf", pdf([
        "DIN EN ISO 6946\nMärz 2018\nBauteile Wärmedurchlasswiderstand und Wärmedurchgangskoeffizient\n"
        "Berechnungsverfahren U-Wert",
    ]))
    o.datei("normen/Entwürfe/E DIN 4108-3_2024-05.pdf", pdf([
        "E DIN 4108-3\nEntwurf\nEinsprüche bis 2024-07-01\nKlimabedingter Feuchteschutz Entwurf",
    ]))
    gesetz = "Gebäudeenergiegesetz (GEG)\n" + "\n".join(f"§ {n} Regel {n} nach DIN 4108-2" for n in range(1, 8))
    o.datei("recht/Gesetze/GEG_2024.pdf", pdf([gesetz]))
    o.datei("recht/Förderung/Richtlinie BEG EM 2024.pdf", pdf([
        "Richtlinie für die Bundesförderung für effiziente Gebäude – Einzelmaßnahmen (BEG EM)\n"
        "Förderrichtlinie\nDie Anforderungen des GEG gelten. Mindestwärmeschutz nach DIN 4108-2.",
    ]))
    o.datei("recht/Merkblatt Luftdichtheit.pdf", pdf(["Merkblatt\nLuftdichtheit Blower-Door Prüfung"]))


def projekte(o):
    """Erfundene Akten mit Aktenverzeichnis (gleiche Spalten wie ein Projektindex)."""
    o.datei("projekte/BV-26-001_Musterstraße_1/Heizlast.docx", docx([
        ("Heading1", "Heizlastberechnung"), (None, "Raumweise Heizlast für das Wohnhaus, Gebäude G-0042")]))
    o.datei("projekte/BV-26-001_Musterstraße_1/Mail.eml", eml("Termin Vor-Ort", "Vor-Ort-Termin zur Thermografie"))
    o.datei("projekte/BV-25-117_Beispielweg_7/Angebot 2025-11-004.pdf",
            pdf(["Angebot 2025-11-004\nEnergieausweis Beispielweg 7"]))
    o.datei("projekte/BV-25-117_Beispielweg_7/foto.jpg", b"\xff\xd8\xff")
    o.datei("projekte/BV-25-117_Beispielweg_7/skript.py", "print(1)")
    o.datei("projekte/BV-25-117_Beispielweg_7/.versteckt.txt", "geheim")
    o.datei("index.csv", "BV-Nr;Firma;Status;Leistung;Kunde;Kunden-Nr;Gebäude-Nr;Objekt;Ordnerpfad\n"
            "BV-26-001;EFD;offen;Heizlast;Muster GmbH;P-0007;G-0042;Musterstraße 1, 01099 Dresden;"
            "01_Projekte\\projekte\\BV-26-001_Musterstraße_1\n"
            "BV-25-117;EFD;fertig;Energieausweis;Beispiel KG;P-0008;G-0043;Beispielweg 7;"
            "01_Projekte\\projekte\\BV-25-117_Beispielweg_7\n"
            "BV-24-001;EFD;fertig;Altfall;Niemand;;;;\n")


KONFIG = '''
[[sammlung]]
name = "normen"
pfade = ["@/normen"]

[[sammlung]]
name = "recht"
pfade = ["@/recht"]
klasse = "oeffentlich"
klassen = { "Gesetze" = "oeffentlich", "Förderung" = "privat" }

[[sammlung]]
name = "akten"
pfade = ["@/projekte"]
[sammlung.aktenverzeichnis]
datei = "@/index.csv"
nummer_spalte = "BV-Nr"
felder = ["BV-Nr", "Leistung", "Kunde", "Gebäude-Nr", "Objekt"]
'''


def alles(o, zusatz=""):
    """Alle Testsammlungen anlegen, aufbauen und (konfig, dienst) zurückgeben."""
    from dokumentensuche.aufbau import Aufbau
    from dokumentensuche.suche import Dienst
    normsammlung(o)
    projekte(o)
    k = o.konfig(zusatz + KONFIG)
    Aufbau(k, melden=lambda t: None).ausfuehren(neu=True)
    return k, Dienst(k)
