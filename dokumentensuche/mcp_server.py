# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""MCP-Server mit den Werkzeugen suchen, vervollstaendigen, lesen, verknuepfung und status, nur lesend.
Paket mcp 2.x (MCPServer). Über stdio (Vorgabe) oder streamable HTTP (`dokumentensuche mcp --http`) für Agenten
auf einem Server oder in einem Container: Adresse, erlaubte Hosts und Token wie bei der Weboberfläche (zugang.py).
Clients mit dem älteren Handshake (initialize) und mit Protokoll 2026-07-28 (server/discover) werden bedient."""
import contextlib
import json
import re
from pathlib import PurePath

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from . import __version__, bedeutung, zugang
from .suche import Dienst

ANWEISUNG = (
    "Lokale Suche über die eigenen Ablagen (Normen, Gesetze, Richtlinien, Merkblätter, Akten, Mails). "
    "Ablauf: 1. suchen mit der Frage im Wortlaut oder einer Nummer (BV-…, DIN …), 2. lesen mit quelle und seite "
    "der Fundstelle, 3. bei Normen verknuepfung für Ausgaben, Beiblätter und Verweise. Nummernteile mit "
    "vervollstaendigen ergänzen. Aussagen nur aus gelesenen Seiten belegen. Antworten sind knapp (eine Zeile je "
    "Treffer); ausfuehrlich=true liefert alle Felder.")
AUSZUG = 160
DATEIEN_ZEILE = 12
PFAD = "/mcp"
LESEND = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def sicherheit(konfig, port):
    """Host-Prüfung gegen DNS-Rebinding: fest bei localhost, sonst gegen [server] hosts (leer = jeder)."""
    erlaubt = zugang.erlaubte_hosts(konfig.adresse, port, konfig.hosts)
    if erlaubt is None:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    herkunft = sorted(f"{schema}://{h}" for h in erlaubt for schema in zugang.SCHEMATA)
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=sorted(erlaubt),
                                     allowed_origins=herkunft)


def bauen(konfig):
    """Server mit fünf lesenden Werkzeugen. mcp 2 führt synchrone Werkzeuge in einem Arbeitsfaden aus; der Dienst
    ist dafür ausgelegt (Sperre, SQLite ohne Fadenbindung, Meldungen je Faden) wie bei der Weboberfläche."""
    dienst = Dienst(konfig)
    app = MCPServer("Dokumentensuche", version=__version__, instructions=ANWEISUNG, log_level="WARNING")

    @app.tool(annotations=LESEND, structured_output=False)
    def suchen(frage: str, sammlung: str | None = None, dokumentart: str | None = None, anzahl: int = 5,
               klasse: str | None = None, ausfuehrlich: bool = False,
               umformulierungen: list[str] | None = None) -> str:
        """Suche mit der Frage im Wortlaut (Wort, Wortgruppe, Satz oder eingefügter Absatz). Je Treffer eine
        Zeile: quelle (D123), Bezeichnung, Ausgabe, Pfad, Seiten, Auszug. Bei einer Aktennummer (BV-…) zuerst die
        Akte mit Ordner und Dateien. dokumentart z. B. 'Norm', 'Akte', 'Förderrichtlinie'; klasse 'privat' oder
        'oeffentlich'. ausfuehrlich=true: alle Felder als JSON. umformulierungen: optional weitere Fassungen."""
        antwort = dienst.suchen(frage, sammlung, dokumentart, klasse, anzahl, umformulierungen=umformulierungen)
        return _json(antwort) if ausfuehrlich else knapp(antwort)

    @app.tool(annotations=LESEND, structured_output=False)
    def vervollstaendigen(eingabe: str, anzahl: int = 8) -> str:
        """Nummer oder Nummernteil ergänzen, tolerant geschrieben: 'bv25', 'BV 25 04', 'g10', '4108'.
        Je Zeile Nummer und Klartext (Objekt, Leistung, Kunde bzw. Norm und Ausgabe)."""
        vorschlaege = dienst.vervollstaendigen(eingabe, anzahl)["vorschlaege"]
        return "\n".join(f"{v['nummer']}: {v['klartext']}" for v in vorschlaege) or "Keine passende Nummer."

    @app.tool(annotations=LESEND, structured_output=False)
    def lesen(quelle: str, seite: int | None = None) -> str:
        """Text einer Seite (quelle D123 aus suchen, N123 oder Dateiname). Ohne seite: kurze Dokumente ganz,
        lange nur Anfang und Inhaltsübersicht mit Seitenzahlen."""
        return lesbar(dienst.lesen(quelle, seite))

    @app.tool(annotations=LESEND, structured_output=False)
    def verknuepfung(quelle: str, anzahl: int = 15) -> str:
        """Ausgabenkette, zugehörige Beiblätter/Berichtigungen, Verweise auf und von anderen Dokumenten."""
        return _json(dienst.verknuepfung(quelle, anzahl))

    @app.tool(annotations=LESEND, structured_output=False)
    def status() -> str:
        """Stand des Index (Dokumente, letzter Aufbau, ausstehende Dateien) und Leistungsmodus."""
        return _json(dienst.status(pruefen=False))

    return app


def _json(daten):
    """Kompaktes JSON als Text (nur ein Inhaltsblock, keine doppelte strukturierte Ausgabe)."""
    return json.dumps(daten, ensure_ascii=False, separators=(",", ":"))


def _kurz(text, laenge):
    text = re.sub(r"\s+", " ", (text or "").replace("<em>", "").replace("</em>", "")).strip()
    return text if len(text) <= laenge else text[:laenge - 1].rsplit(" ", 1)[0] + " …"


def _kurzpfad(pfad, teile=3):
    """Letzte Teile des Pfads mit /, ohne Wurzel ("/" oder "C:\\"): /dokumente/a.pdf -> dokumente/a.pdf."""
    p = PurePath(pfad)
    stuecke = p.parts[1:] if p.anchor else p.parts
    return ("…/" if len(stuecke) > teile else "") + "/".join(stuecke[-teile:])


def _treffer_zeilen(t):
    kopf = " · ".join(x for x in (t.get("bezeichnung") or t.get("titel"), t.get("dokumentart"), t.get("ausgabe"),
                                  "ersetzt" if t.get("stand") == "ersetzt" else "") if x)
    ort = [_kurzpfad(t["pfad"]) if t.get("pfad") else t.get("sammlung") or ""]
    if t.get("seiten"):
        ort.append("S. " + ", ".join(str(s) for s in t["seiten"]))
    if t.get("von"):
        ort.append(f"von {t['von']} {t.get('datum') or ''}".strip())
    zeilen = [f"{t.get('quelle')} {kopf} | " + " | ".join(o for o in ort if o)]
    if t.get("auszug"):
        zeilen.append(f"  „{_kurz(t['auszug'], AUSZUG)}“")
    extra = [u for u in t.get("gefunden_ueber") or [] if not u.endswith(": Wort")]
    extra += [_kurz(h, 90) for h in (t.get("hinweise") or [])[:2]]
    if extra:
        zeilen.append("  " + "; ".join(extra))
    return zeilen


def knapp(antwort):
    """Antwort für Agenten: je Treffer eine Kopfzeile, Auszug (~160 Zeichen) und nur Abweichendes."""
    zeilen = []
    stand = antwort.get("stand") or {}
    if stand.get("hinweis"):
        zeilen.append(stand["hinweis"])
    if a := antwort.get("akte"):
        zeilen += [f"Akte {a['nummer']}: {_kurz(a['klartext'], 200)}", f"Ordner: {a['ordner']}",
                   f"Dateien ({a['anzahl_dateien']}): " + "; ".join(a["dateien"][:DATEIEN_ZEILE])
                   + (" …" if a["anzahl_dateien"] > DATEIEN_ZEILE else "")]
    if antwort.get("filter_hinweis"):
        zeilen.append(antwort["filter_hinweis"])
    if antwort.get("schwach"):
        zeilen.append(antwort["schwach"])
    if not antwort.get("treffer"):
        zeilen.append("Keine passende Stelle gefunden.")
    for t in antwort.get("treffer") or []:
        zeilen += _treffer_zeilen(t)
    return "\n".join(zeilen)


def lesbar(antwort):
    """lesen als Text: Kopfzeile, Pfad, dann der Text der Seite(n)."""
    if "normen" in antwort:
        return _json(antwort["normen"])
    kopf = " · ".join(x for x in (antwort.get("bezeichnung") or antwort.get("titel"), antwort.get("dokumentart"),
                                  antwort.get("ausgabe")) if x)
    seite = f" | Seite {antwort['seite']} von {antwort.get('seiten') or '?'}" if antwort.get("seite") else ""
    aus = f"[{antwort['quelle']}] {kopf}{seite}\n{antwort.get('pfad') or ''}\n\n"
    if antwort.get("lesen_hinweis"):
        aus += antwort["lesen_hinweis"] + "\n"
        if antwort.get("inhalt"):
            aus += "Inhalt: " + "; ".join(f"{i['kapitel']} (S. {i['seite']})" for i in antwort["inhalt"]) + "\n"
        aus += "\n"
    return aus + (antwort.get("text") or "")


def http_app(app, konfig, port):
    """ASGI-Anwendung für streamable HTTP unter /mcp mit Host- und Origin-Prüfung (ohne Token, siehe mit_token)."""
    return app.streamable_http_app(streamable_http_path=PFAD, transport_security=sicherheit(konfig, port),
                                   host=konfig.adresse)


def mit_token(app, token):
    """ASGI-Hülle: jede HTTP-Anfrage braucht Authorization: Bearer <Token> (ohne Token unverändert)."""
    if not token:
        return app

    async def pruefen(scope, receive, send):
        if scope["type"] == "http":
            kopf = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
            if not zugang.token_ok(kopf, token):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"www-authenticate", b'Bearer realm="dokumentensuche"')]})
                await send({"type": "http.response.body", "body": b'{"fehler": "Zugriffstoken fehlt oder falsch"}'})
                return
        await app(scope, receive, send)
    return pruefen


def vorladen():
    """Erweiterungsmodule vor der stdio-Schleife laden. Unter Windows bleibt das Laden einer DLL (numpy,
    onnxruntime, pdfium) hängen, solange der Lesefaden von MCP synchron auf stdin wartet: die Laufzeit der DLL
    fragt beim Start die Standard-Handles ab und wartet auf das laufende ReadFile."""
    bedeutung.verfuegbar()
    with contextlib.suppress(ImportError):
        import pypdfium2  # noqa: F401


def starten(konfig, http=False, port=None):  # pragma: no cover - stdio im Test als Unterprozess, HTTP mit mit_token()
    app = bauen(konfig)
    if not http:
        vorladen()
        app.run("stdio")
        return
    import uvicorn
    port = konfig.mcp_port if port is None else port
    token = zugang.token()
    for zeile in zugang.hinweise(konfig.adresse, bool(token)):
        print(zeile, flush=True)
    print(f"MCP über HTTP: http://{konfig.adresse}:{port}{PFAD}", flush=True)
    uvicorn.run(mit_token(http_app(app, konfig, port), token), host=konfig.adresse, port=port, log_level="warning")
