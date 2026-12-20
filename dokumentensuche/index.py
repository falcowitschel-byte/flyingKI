# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Tantivy-Index: ein Eintrag je Abschnitt (etwa 1 500 Zeichen, bei PDF mit Seite), vorzerlegt mit der deutschen
Zerlegung. Abfragen wie die Normensuche (P/normen/flex.py): je Suchbegriff ein Platz mit Synonymen über alle Felder,
60-%-Regel, Phrasen- und Titelbonus, danach Gewichte für Stand, Dokumentart und Inhaltsverzeichnis.

Ab 0.2.7 legt ein neuer Index zusätzlich das Feld fragenbruecke an (fragenbruecke.py). Ältere Indizes ohne dieses Feld
bleiben lesbar und werden weiter nachgeführt; erst eine Fragenbrücke verlangt dort einen Neubau.

Ab 0.2.11 wird der Index nach vielen Ersetzungen zusammengelegt (Schreiber.neu_schreiben): tantivy zählt ersetzte
Einträge bis zum Zusammenlegen ihrer Segmente in der Wortstatistik mit (Dokumentfrequenz, Feldlängen), dadurch wandert
die Reihenfolge nach dem Neulesen einer Sammlung. tantivy-py bietet kein Zusammenlegen; neu geschrieben wird darum aus
den gespeicherten Abschnitten (daten) und den Feldern je Dokument im Zustand (zustand.felder).
"""
import json
import math
import re
from pathlib import Path

import tantivy

from . import zerlegung
from .fragenbruecke import FELD as BRUECKE
from .zerlegung import stamm, woerter, woerter_mit_lage, zerlegen

SCHEMA_VERSION = "3"
# Feld -> (Zerlegungsart, Gewicht in der Suche); Gewichte wie FELDGEWICHTE in P/normen/flex.py, dazu pfad
TEXTFELDER = {"text": ("stamm", 3.0), "exakt": ("exakt", 2.0), "zerlegt": ("zerlegt", 0.8),
              "bezeichnung": ("stamm", 1.5), "titel": ("stamm", 2.0), "titel_zerlegt": ("zerlegt", 0.6),
              "pfad": ("zerlegt", 1.0), "profil": ("stamm", 2.0)}  # Gewichte am Normen-Prüfsatz abgestimmt
STICHWORT = ("dok", "sammlung", "dokumentart", "klasse", "endung", "nummern", "kern", "teil")
ZAHLEN = ("datum", "seite", "abschnitt")
STOPP = frozenset("""der die das den dem des ein eine einer eines einem einen und oder zu zum zur im in am an auf aus
bei mit nach von vom für über unter um wie was wer wo wann welche welcher welches welchen wird werden wurde ist sind
sein hat haben habe muss müssen kann können soll sollen darf man ich wir es sich ob nicht auch als bzw sowie""".split())
# Fragewörter und Du-Form stehen in Fragen, aber kaum in Fachtexten; als Suchbegriff machten sie die 60-%-Regel für
# ausformulierte Fragen in Alltagssprache fast unerfüllbar (gemessen 19.12.2026)
FRAGEWOERTER = frozenset("""du dir dich dein deine deinen deinem deiner deines bevor dass damit wenn dann warum woran
worauf wodurch womit wofür woraus inwieweit inwiefern dabei dazu dafür diese dieser dieses diesen diesem""".split())
GRUNDWOERTER = STOPP
STOPP = GRUNDWOERTER | FRAGEWOERTER


def fragewoerter_weglassen(an=True):
    """Baustein fragewoerter: an = Fragewörter und Du-Form zählen nicht als Suchbegriff. Wirkt nur auf die Abfrage,
    der Index bleibt gleich."""
    global STOPP
    STOPP = GRUNDWOERTER | FRAGEWOERTER if an else GRUNDWOERTER
BRUECKE_ART = "stamm"
VERWEIS = re.compile(r"Tabelle\s+[A-Z]?\.?\d{1,4}|Gleichung\s+\(?\d{1,4}\)?|Bild\s+\d{1,4}"
                     r"|\b\d{1,4}(?:\.\d{1,4}){1,6}\b", re.I)
TITEL_BOOST = 1.0
NUMMER_BOOST = 8.0
STAND_GEWICHT = {"ersetzt": 0.8}
ART_GEWICHT = {"Beiblatt": 0.85, "Fachbeitrag": 0.85}
VERZEICHNIS_GEWICHT = 0.2
LANG_BEGRIFFE = 12  # längere Eingaben (eingefügte Absätze) auf die seltensten Begriffe kürzen
# Felder, die je Abschnitt verschieden sind; alle übrigen gelten für das ganze Dokument (felder)
ABSCHNITT_FELDER = frozenset(("text", "seite", "abschnitt", "daten", BRUECKE))
QUELLE = {"text": "text", "exakt": "text", "zerlegt": "text", "bezeichnung": "bezeichnung", "titel": "titel",
          "titel_zerlegt": "titel", "pfad": "pfad", "profil": "profil"}
# Zusammenlegen, sobald so viele ersetzte (gelöschte) Einträge im Index stehen und mindestens dieser Anteil
ZUSAMMENLEGEN_AB = 5000
ZUSAMMENLEGEN_ANTEIL = 0.02


def synonyme_laden(*dateien, gruppen=()):
    """{wort: [gleichbedeutende]} aus Synonymdateien (eine Gruppe je Zeile, mit ; getrennt) und Gruppenlisten."""
    alle = [list(g) for g in gruppen]
    for datei in dateien:
        if not datei or not Path(datei).exists():
            continue
        for zeile in Path(datei).read_text(encoding="utf-8").splitlines():
            if not zeile.strip().startswith("#") and ";" in zeile:
                alle.append(zeile.split(";"))
    aus = {}
    for gruppe in alle:
        gruppe = [w.strip().lower() for w in gruppe if w.strip()]
        for wort in gruppe:
            liste = aus.setdefault(wort, [])
            liste.extend(x for x in gruppe if x != wort and x not in liste)
    return aus


VORGABE_SYNONYME = Path(zerlegung.__file__).resolve().parent / "daten" / "synonyme.txt"


def schema(fragenbruecke=True):
    """Schema eines neuen Index; fragenbruecke=False entspricht dem Format bis 0.1.1."""
    b = tantivy.SchemaBuilder()
    for f in TEXTFELDER:
        b.add_text_field(f, tokenizer_name="raw", index_option="position")
    if fragenbruecke:
        b.add_text_field(BRUECKE, tokenizer_name="raw", index_option="position")
    for f in STICHWORT:
        b.add_text_field(f, tokenizer_name="raw", index_option="basic")
    for f in ZAHLEN:
        b.add_integer_field(f, indexed=True, fast=True)
    b.add_bytes_field("daten", stored=True)
    return b.build()


def hat_feld(schema_, feld):
    """Kennt das Schema dieses Feld? (Indizes bis 0.1.1 haben kein Feld fragenbruecke.)"""
    try:
        tantivy.Query.term_query(schema_, feld, "x")
    except ValueError:
        return False
    return True


def oeffnen(ordner, neu_mit_bruecke=True):
    """Vorhandenen Index mit seinem eigenen Schema öffnen, sonst neu anlegen."""
    if (Path(ordner) / "meta.json").exists():
        return tantivy.Index.open(str(ordner))
    return tantivy.Index(schema(neu_mit_bruecke), path=str(ordner), reuse=True)


def _vortokenisiert(text, art):
    tokens = [tantivy.Token(t, pos, 0, 0) for t, pos in zerlegen(text or "", art)]
    return tantivy.PreTokenizedString("", tokens)


def _zerlegt(werte, feld, art, vorrat):
    """Textfeld zerlegen; dokumentweite Felder nur einmal je Dokument (im vorrat)."""
    if vorrat is None or QUELLE[feld] == "text":
        return _vortokenisiert(werte.get(QUELLE[feld]), art)
    if feld not in vorrat:
        vorrat[feld] = _vortokenisiert(werte.get(QUELLE[feld]), art)
    return vorrat[feld]


def _stichworte(inhalt):
    liste = inhalt if isinstance(inhalt, (list, tuple, set)) else [inhalt]
    return [str(w).lower() for w in liste if w not in (None, "")]


def dokument(werte, bruecke=False, vorrat=None):
    """werte: text, bezeichnung, titel, pfad, profil, Stichwortfelder, Zahlen und daten (gespeichert).
    bruecke: Index hat das Feld fragenbruecke (Inhalt aus werte["fragenbruecke"], sonst leer).
    vorrat: dict für bereits zerlegte Felder des Dokuments (gleich für alle seine Abschnitte), wird ergänzt."""
    d = tantivy.Document()
    for feld, (art, _) in TEXTFELDER.items():
        d.add_pre_tokenized_text(feld, _zerlegt(werte, feld, art, vorrat))
    if bruecke:
        d.add_pre_tokenized_text(BRUECKE, _vortokenisiert(werte.get(BRUECKE), BRUECKE_ART))
    for feld in STICHWORT:
        for w in _stichworte(werte.get(feld)):
            d.add_text(feld, w)
    for feld in ZAHLEN:
        d.add_integer(feld, int(werte.get(feld) or 0))
    d.add_bytes("daten", json.dumps(werte["daten"], ensure_ascii=False).encode())
    return d


def felder(werte):
    """Felder eines Abschnitts, die für das ganze Dokument gelten (für den Zustand, zum Neuschreiben)."""
    return {k: v for k, v in werte.items() if k not in ABSCHNITT_FELDER}


def abschnitt_werte(felder_, daten):
    """Werte eines Abschnitts aus den Feldern des Dokuments und den gespeicherten Daten (Umkehr von felder)."""
    return felder_ | {"text": daten.get("text", ""), "seite": daten.get("seite", 0),
                      "abschnitt": daten.get("abschnitt", 0), BRUECKE: daten.get(BRUECKE, ""), "daten": daten}


def eintraege(ordner):
    """(Einträge, davon gelöscht) laut meta.json eines Index; gelöschte zählen bis zum Zusammenlegen mit."""
    try:
        meta = json.loads((Path(ordner) / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, 0
    segmente = meta.get("segments") or []
    gesamt = sum(int(s.get("max_doc") or 0) for s in segmente)
    geloescht = sum(int((s.get("deletes") or {}).get("num_deleted_docs") or 0) for s in segmente)
    return gesamt, geloescht


def zusammenlegen_noetig(gesamt, geloescht):
    return geloescht >= ZUSAMMENLEGEN_AB and geloescht >= ZUSAMMENLEGEN_ANTEIL * gesamt


# ---------------------------------------------------------------- Abfragen

def mindestens(angabe, anzahl):
    """ES minimum_should_match ('60%', '-34%') -> Anzahl."""
    prozent = int(angabe.strip("%"))
    if prozent < 0:
        return anzahl - math.floor(anzahl * -prozent / 100)
    return max(1, math.floor(anzahl * prozent / 100))


def begriffe(text):
    """Suchbegriffe ohne Füll- und Fragewörter (zählen sonst bei der 60-%-Regel mit)."""
    roh = [w.strip(".,;:!?()\"'„“") for w in text.split()]
    inhalt = [w for w in roh if w and w.lower() not in STOPP]
    return inhalt or [w for w in roh if w]


class Abfrage:
    """Baut Tantivy-Abfragen für ein Schema."""

    def __init__(self, index, synonyme=None, gewichte=None, bruecke=None, profil=None):
        self.schema = index.schema
        self.synonyme = synonyme or {}
        self.gewichte = {f: g for f, (_, g) in TEXTFELDER.items()} | (gewichte or {})
        # Fragenbrücke: {Sammlung: Gewicht}, nur wenn der Index das Feld hat
        self.bruecke = {n: g for n, g in (bruecke or {}).items() if g > 0} if hat_feld(self.schema, BRUECKE) else {}
        self.profil = self._profil_gewichte(profil)

    def _profil_gewichte(self, profil):
        """Feld profil je Sammlung ({Sammlung: Gewicht}, 0 = nicht abfragen). Haben alle Sammlungen dasselbe Gewicht,
        wird das Feld wie bis 0.2.9 ohne Filter abgefragt (gleiche Werte); sonst je Gewicht nur für die Sammlungen
        mit diesem Gewicht. -> {Gewicht: [Sammlungen]} oder {} für die Abfrage ohne Filter."""
        if not profil:
            return {}
        gewichte = set(profil.values())
        if len(gewichte) == 1:
            self.gewichte["profil"] = gewichte.pop()
            return {}
        gruppen = {}
        for name, gewicht in sorted(profil.items()):
            if gewicht > 0:
                gruppen.setdefault(gewicht, []).append(name)
        return gruppen

    def term(self, feld, wert):
        return tantivy.Query.term_query(self.schema, feld, wert)

    def soll(self, qs, mindest=None):
        return tantivy.Query.boolean_query([(tantivy.Occur.Should, q) for q in qs], mindest)

    def feld(self, feld, text, msm=None):
        art = BRUECKE_ART if feld == BRUECKE else TEXTFELDER[feld][0]
        terme = list(dict.fromkeys(t for t, _ in zerlegen(text, art, frage=True)))
        if not terme:
            return None
        if len(terme) == 1:
            q = self.term(feld, terme[0])
        else:
            mindest = mindestens(msm, len(terme)) if msm else None
            q = self.soll([self.term(feld, t) for t in terme], mindest)
        # Stücke tief im Wort (z. B. „rück“ in „Wärmebrücke“) zählen nur für die Bewertung, nicht als Treffer
        innen = [t for t in dict.fromkeys(t for t, _ in zerlegen(text, art)) if t not in terme]
        if not innen:
            return q
        return tantivy.Query.boolean_query([(tantivy.Occur.Must, q),
                                            (tantivy.Occur.Should, self.soll([self.term(feld, t) for t in innen]))])

    def phrase(self, feld, text, slop=0, boost=1.0):
        terme = [t for t, _ in zerlegen(text, TEXTFELDER[feld][0], frage=True)]
        if not terme:
            return None
        q = self.term(feld, terme[0]) if len(terme) == 1 else \
            tantivy.Query.phrase_query(self.schema, feld, terme, slop)
        return q if math.isclose(boost, 1.0) else tantivy.Query.boost_query(q, boost)

    def _alle_felder(self, text):
        teile = []
        for f, gewicht in self.gewichte.items():
            if f == "profil" and self.profil:
                teile += self._je_sammlung("profil", text, self.profil)
                continue
            if gewicht <= 0:
                continue
            q = self.feld(f, text, "-34%")
            if q is not None:
                teile.append(tantivy.Query.boost_query(q, gewicht))
        teile += self._bruecke(text)
        return self.soll(teile) if teile else None

    def _je_sammlung(self, feld, text, gruppen):
        """Teilabfragen eines Feldes je Gewicht, jeweils nur für die Sammlungen mit diesem Gewicht."""
        q = self.feld(feld, text, "-34%")
        if q is None:
            return []
        return [tantivy.Query.boost_query(tantivy.Query.boolean_query(
            [(tantivy.Occur.Must, q)] + self.filter({"sammlung": namen})), gewicht)
            for gewicht, namen in sorted(gruppen.items())]

    def _bruecke(self, text):
        """Teilabfragen im Feld fragenbruecke, je Gewicht nur für die Sammlungen mit diesem Gewicht."""
        if not self.bruecke:
            return []
        gruppen = {}
        for name, gewicht in self.bruecke.items():
            gruppen.setdefault(gewicht, []).append(name)
        if len(gruppen) != 1:
            return self._je_sammlung(BRUECKE, text, gruppen)
        q = self.feld(BRUECKE, text, "-34%")  # Sammlungen ohne Brücke haben ein leeres Feld: kein Filter nötig
        return [] if q is None else [tantivy.Query.boost_query(q, next(iter(gruppen)))]

    def _platz(self, wort):
        alternativen = [wort] + self.synonyme.get(wort.lower(), [])
        qs = [q for q in (self._alle_felder(a) for a in alternativen) if q is not None]
        if not qs:
            return None
        return qs[0] if len(qs) == 1 else tantivy.Query.disjunction_max_query(qs)

    def filter(self, filter_):
        """{feld: wert oder [werte]} -> Must-Teile ohne Punkte."""
        teile = []
        for feld, wert in (filter_ or {}).items():
            werte = wert if isinstance(wert, (list, tuple, set)) else [wert]
            werte = [str(w).lower() for w in werte if w not in (None, "")]
            if werte:
                q = self.soll([self.term(feld, w) for w in werte], 1)
                teile.append((tantivy.Occur.Must, tantivy.Query.const_score_query(q, 0.0)))
        return teile

    def plaetze(self, text):
        """Anzahl der Suchbegriffe, die eine Abfrage ergeben."""
        return sum(1 for w in begriffe(text) if self._platz(w) is not None)

    def suche(self, text, filter_=None, nummern=(), streng=True):
        """60-%-Regel über die Suchbegriffe; streng=False: ein Begriff genügt (gelockerte Abfrage)."""
        worte = begriffe(text)
        plaetze = [q for q in (self._platz(w) for w in worte) if q is not None]
        teile = self.filter(filter_)
        if plaetze:
            mindest = mindestens("60%", len(plaetze)) if streng else 1
            teile.append((tantivy.Occur.Must, self.soll(plaetze, mindest)))
            kern = " ".join(worte)
            extra = [self.phrase("text", ref, 0, 6.0) for ref in VERWEIS.findall(text)]
            extra.append(self.phrase("text", kern, 3, 3.0))
            titel = self.feld("titel", kern, "60%")
            if titel is not None:
                extra.append(tantivy.Query.boost_query(titel, TITEL_BOOST))
            extra += [tantivy.Query.boost_query(self.term("nummern", n.lower()), NUMMER_BOOST) for n in nummern]
            teile += [(tantivy.Occur.Should, q) for q in extra if q is not None]
        elif nummern:
            teile.append((tantivy.Occur.Must, self.soll([self.term("nummern", n.lower()) for n in nummern], 1)))
        if not teile:
            return tantivy.Query.all_query()
        return tantivy.Query.boolean_query(teile)


def faktor(meta, daten):
    """Gewichte nach Stand/Art (wie function_score mit score_mode first) und Inhaltsverzeichnis (boosting)."""
    wert = 1.0
    if meta.get("stand") in STAND_GEWICHT:
        wert = STAND_GEWICHT[meta["stand"]]
    elif meta.get("dokumentart") in ART_GEWICHT:
        wert = ART_GEWICHT[meta["dokumentart"]]
    if daten.get("verzeichnis"):
        wert *= VERZEICHNIS_GEWICHT
    return wert


def markieren(text, terme, laenge=220):
    """Ausschnitt mit den meisten Suchbegriffen, Treffer in <em>."""
    fund = [a for w, a, _ in woerter_mit_lage(text) if stamm(w.lower()) in terme]
    if not fund:
        return text[:laenge]
    start = max(fund, key=lambda a: sum(1 for x in fund if a <= x < a + laenge))
    start = max(0, text.rfind(" ", 0, max(0, start - 20)) + 1)
    stueck, aus, bis = text[start:start + laenge], [], 0
    for w, a, e in woerter_mit_lage(stueck):
        if stamm(w.lower()) in terme:
            aus += [stueck[bis:a], f"<em>{w}</em>"]
            bis = e
    return "".join(aus) + stueck[bis:]


def _textwoerter(text):
    """Wörter eines Abschnitts: exakt, nach Stammform und nach Teilwort (Index-Seite: alle Stücke)."""
    exakt, staemme, teile = {}, {}, {}
    for w, _, _ in woerter_mit_lage(text or ""):
        klein = w.lower()
        exakt.setdefault(klein, w)
        staemme.setdefault(stamm(klein), w)
        for t in zerlegung.teile(klein):
            teile.setdefault(stamm(t), w)
    return exakt, staemme, teile


def _passung(wort, woerter_):
    """(Art, Wort im Text) für ein Suchwort oder None."""
    exakt, staemme, teile = woerter_
    if wort in exakt:
        return "Wort", exakt[wort]
    if stamm(wort) in staemme:
        return "Stammform", staemme[stamm(wort)]
    for t in [stamm(wort)] + [stamm(t) for t in zerlegung.teile_frage(wort)]:
        if t in staemme and t != stamm(wort):
            return f"Teilwort {t} in", staemme[t]
        if t in teile:
            return f"Teilwort {t} in", teile[t]
    return None


def _im_text(begriff, imtext, synonyme):
    """Art der Übereinstimmung eines Suchbegriffs (oder eines seiner Synonyme) im Abschnitt -> (Text, Stämme)."""
    for alt in [begriff] + list((synonyme or {}).get(begriff, [])):
        teile_ = [_passung(w, imtext) for w in woerter(alt)]
        if all(teile_):
            art = ", ".join(dict.fromkeys(a for a, _ in teile_))
            wort = " ".join(w for _, w in teile_)
            fund = (f"Synonym „{alt}“, " if alt != begriff else "") + art + ("" if art == "Wort" else f" „{wort}“")
            return fund, {stamm(w.lower()) for _, w in teile_}
    return None, set()


def erklaeren(frage, text, felder=(), synonyme=None):
    """Wie ein Abschnitt zur Frage passt: je Suchbegriff Art der Übereinstimmung, dazu Stämme für den Auszug.

    felder: [(Name, Inhalt)] für Titel oder Dateiname/Ordner, falls der Begriff nicht im Abschnitt steht.
    „nicht im Abschnitt“: der Begriff fehlt (60-%-Regel) oder steht nur in Schlagwörtern des Dokuments.
    """
    imtext = _textwoerter(text)
    andere = [(name, _textwoerter(inhalt)) for name, inhalt in felder if inhalt]
    zeilen, markiert = [], set()
    for begriff in dict.fromkeys(b.lower() for b in begriffe(frage)):
        if not woerter(begriff):
            continue
        fund, staemme = _im_text(begriff, imtext, synonyme)
        markiert |= staemme
        if fund is None:
            fund = next((f"nur im {name}" for name, w in andere
                         if all(_passung(x, w) for x in woerter(begriff))), "nicht im Abschnitt")
        zeilen.append(f"{begriff}: {fund}")
    return zeilen, markiert


def suchterme(text):
    """Stämme der Suchwörter ohne Füllwörter (für die Markierung im Auszug)."""
    roh = " ".join(w for w in woerter(text) if w.lower() not in STOPP)
    return {t for t, _ in zerlegen(roh, "stamm")}


class Index:
    """Lesender Zugriff auf einen Index-Ordner."""

    def __init__(self, ordner, synonyme=None, gewichte=None, bruecke=None, profil=None):
        self.ordner = Path(ordner)
        self.tantivy = oeffnen(self.ordner)
        self.abfrage = Abfrage(self.tantivy, synonyme, gewichte, bruecke, profil)

    def mit_bruecke(self):
        return hat_feld(self.tantivy.schema, BRUECKE)

    def neu_laden(self):
        self.tantivy.reload()

    def anzahl(self):
        return self.tantivy.searcher().num_docs

    def roh(self, query, grenze):
        s = self.tantivy.searcher()
        ergebnis = s.search(query, limit=grenze, count=True)
        return [(wert, json.loads(s.doc(adr)["daten"][0])) for wert, adr in ergebnis.hits], ergebnis.count

    def suchen(self, text, filter_=None, nummern=(), grenze=200, locker_unter=0):
        stufen, gesamt = self.suchen_stufen(text, filter_, nummern, grenze, locker_unter)
        return [t for stufe in stufen for t in stufe], gesamt

    def suchen_stufen(self, text, filter_=None, nummern=(), grenze=200, locker_unter=0):
        """-> ([strenge Treffer, gelockerte Treffer], gesamt). Findet die strenge Abfrage (60-%-Regel) weniger als
        locker_unter Abschnitte, ergänzt eine gelockerte Abfrage (ein Begriff genügt) ihre übrigen Treffer dahinter."""
        kurz = self.kuerzen(text)
        streng, gesamt = self.roh(self.abfrage.suche(kurz, filter_, nummern), grenze)
        if not locker_unter or gesamt >= locker_unter or self.abfrage.plaetze(kurz) < 2:
            return [streng, []], gesamt
        locker, gesamt = self.roh(self.abfrage.suche(kurz, filter_, nummern, streng=False), grenze)
        gesehen = {(d["dok"], d["abschnitt"]) for _, d in streng}
        return [streng, [(w, d) for w, d in locker if (d["dok"], d["abschnitt"]) not in gesehen]], gesamt

    def kuerzen(self, text, hoechstens=LANG_BEGRIFFE):
        """Eingefügter Absatz: für die Wortsuche nur die seltensten Begriffe (in Textreihenfolge)."""
        worte = begriffe(text)
        if len(worte) <= hoechstens:
            return text
        s = self.tantivy.searcher()
        haeufig = {}
        for w in worte:
            stamm_ = zerlegen(w, "stamm")
            haeufig[w] = min((s.doc_freq("text", t) for t, _ in stamm_), default=0) if stamm_ else 0
        selten = set(sorted(dict.fromkeys(w for w in worte if haeufig[w] > 0), key=lambda w: haeufig[w])[:hoechstens])
        return " ".join(w for w in dict.fromkeys(worte) if w in selten) or text

    def abschnitte_von(self, paare):
        """{(dok, abschnitt): daten} für eine Liste von Abschnitten (eine Abfrage)."""
        if not paare:
            return {}
        teile = []
        for dok, abschnitt in paare:
            bereich = tantivy.Query.range_query(self.schema(), "abschnitt", tantivy.FieldType.Integer,
                                                int(abschnitt), int(abschnitt))
            teile.append((tantivy.Occur.Should, tantivy.Query.boolean_query(
                [(tantivy.Occur.Must, self.abfrage.term("dok", str(dok))), (tantivy.Occur.Must, bereich)])))
        treffer, _ = self.roh(tantivy.Query.boolean_query(teile), len(paare) + 10)
        return {(d["dok"], d["abschnitt"]): d for _, d in treffer}

    def abschnitte(self, dok, seite=None):
        """Alle Abschnitte eines Dokuments (optional nur einer Seite) in Textreihenfolge."""
        teile = [(tantivy.Occur.Must, self.abfrage.term("dok", dok.lower()))]
        if seite is not None:
            teile.append((tantivy.Occur.Must, tantivy.Query.range_query(
                self.schema(), "seite", tantivy.FieldType.Integer, int(seite), int(seite))))
        treffer, _ = self.roh(tantivy.Query.boolean_query(teile), 5000)
        return sorted((d for _, d in treffer), key=lambda d: d["abschnitt"])

    def schema(self):
        return self.tantivy.schema

    def phrase_in(self, dok, text, grenze=40):
        q = self.abfrage.phrase("text", text)
        if q is None:
            return []
        teile = [(tantivy.Occur.Must, self.abfrage.term("dok", dok.lower())), (tantivy.Occur.Must, q)]
        treffer, _ = self.roh(tantivy.Query.boolean_query(teile), grenze)
        return sorted((d for _, d in treffer), key=lambda d: (d["seite"], d["abschnitt"]))


class Schreiber:
    """Schreibzugriff; löscht und ergänzt je Dokument (Feld dok)."""

    def __init__(self, ordner, faeden=1, heap_mb=40):
        Path(ordner).mkdir(parents=True, exist_ok=True)
        self.ordner = Path(ordner)
        self.index = oeffnen(ordner)
        self.bruecke = hat_feld(self.index.schema, BRUECKE)
        faeden = max(1, faeden)
        heap = max(heap_mb * 2**20, faeden * 16 * 2**20)
        self.writer = self.index.writer(heap_size=heap, num_threads=faeden)

    def loeschen(self, dok):
        self.writer.delete_documents_by_term("dok", dok.lower())

    def hinzufuegen(self, werte):
        self.writer.add_document(dokument(werte, self.bruecke))

    def festschreiben(self):
        self.writer.commit()

    def eintraege(self):
        """(Einträge, davon gelöscht) nach dem letzten Festschreiben."""
        return eintraege(self.ordner)

    def neu_schreiben(self, felder_von):
        """Alle Abschnitte aus den gespeicherten Daten neu schreiben, in einem Commit: danach ohne gelöschte Einträge,
        gleiche Dokumentnummern (Vektoren der Bedeutungssuche bleiben gültig). felder_von(dok) -> dict oder None.
        Fehlen die Felder eines Dokuments (Index aus einer Version vor 0.2.11), bleibt der Index unverändert: None.
        Sonst die Zahl der geschriebenen Abschnitte."""
        self.writer.commit()
        self.index.reload()
        leser = self.index.searcher()
        anzahl = leser.num_docs
        if not anzahl:
            return 0
        self.writer.delete_all_documents()
        dok, werte_dok, vorrat = None, None, {}
        for _, adresse in leser.search(tantivy.Query.all_query(), limit=anzahl).hits:
            daten = json.loads(leser.doc(adresse)["daten"][0])
            if daten.get("dok") != dok:
                dok, werte_dok, vorrat = daten.get("dok"), felder_von(daten.get("dok")), {}
                if werte_dok is None:
                    self.writer.rollback()
                    return None
            self.writer.add_document(dokument(abschnitt_werte(werte_dok, daten), self.bruecke, vorrat))
        self.writer.commit()
        return anzahl

    def schliessen(self):
        self.writer.commit()
        self.writer.wait_merging_threads()
