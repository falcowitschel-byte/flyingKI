# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Optionale Nachsortierung mit einem Cross-Encoder (ONNX, ohne torch), nur im starken Modus.

Nur Wortsuche: wie P/normen/flex.py (_umordnen) bewertet er die besten 2 Abschnitte der 10 besten Dokumente und
mischt per Rangfusion (RRF, k=10) mit der Stichwortsuche. Mit Bedeutungssuche ordnet er die 20 besten Abschnitte
der gemischten Kandidaten allein (am Prüfsatz besser). Ohne Modell oder ohne onnxruntime bleibt die Reihenfolge.
Modellordner: model.onnx und tokenizer.json (siehe README, Abschnitt Optionale Bausteine). Liegt daneben
model_genau.onnx (gekürzt, ohne int8, von `zusatz reranker`), nutzen die Stufen pc und max dieses (genau=True):
gleiche Rangfolge im Mittel, aber ohne das Rauschen der int8-Umrechnung.
"""
import os
from pathlib import Path

from . import leistung

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # keine Telemetrie von onnxruntime

PAKET, DOKUMENTE, JE_DOKUMENT, LAENGE, RRF_K = 8, 10, 2, 256, 10
MODELL, TOKENIZER, MODELL_GENAU = "model.onnx", "tokenizer.json", "model_genau.onnx"
_geladen = {}


def laden(ordner, faeden=4, genau=False):
    """(sitzung, tokenizer) oder (None, None), zwischengespeichert je Ordner und Modelldatei. genau: ungerundetes
    Modell (model_genau.onnx), falls vorhanden, sonst model.onnx."""
    if not ordner:
        return None, None
    datei = MODELL_GENAU if genau and (Path(ordner) / MODELL_GENAU).exists() else MODELL
    schluessel = ordner if datei == MODELL else (ordner, datei)
    if schluessel not in _geladen:
        _geladen[schluessel] = _oeffnen(ordner, datei, faeden)
    return _geladen[schluessel]


def _oeffnen(ordner, datei, faeden):
    modell, tok_datei = Path(ordner) / datei, Path(ordner) / TOKENIZER
    leistung.bibliotheken_vorbereiten()
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        return None, None
    if not modell.exists() or not tok_datei.exists():
        return None, None
    ort.disable_telemetry_events()
    opt = ort.SessionOptions()
    opt.intra_op_num_threads, opt.inter_op_num_threads = faeden, 1
    sitzung = ort.InferenceSession(str(modell), opt, providers=["CPUExecutionProvider"])
    tok = Tokenizer.from_file(str(tok_datei))
    tok.enable_truncation(max_length=LAENGE, strategy="only_second")
    tok.enable_padding()
    return sitzung, tok


def auswahl(treffer):
    """Indizes der besten JE_DOKUMENT Abschnitte der DOKUMENTE besten Dokumente."""
    zahl, wahl = {}, []
    for i, t in enumerate(treffer):
        d = t["dok"]
        if d not in zahl and len(zahl) >= DOKUMENTE:
            continue
        zahl[d] = zahl.get(d, 0) + 1
        if zahl[d] <= JE_DOKUMENT:
            wahl.append(i)
    return wahl


def eingabe(t):
    """Text eines Abschnitts für den Reranker (Kapitelüberschrift davor war an den Entwicklungsfragen schlechter)."""
    return f"{t['titel']}: {t['text']}"


def bewerten(sitzung, tok, frage, texte):
    """Werte je Text. Sortiert nach Länge in Pakete (weniger Polster, rund halbe Rechenzeit). Hinweis: int8 mit
    dynamischer Quantisierung rechnet je Paket, die Werte hängen daher leicht (bis etwa ±0,9) von den Nachbarn im
    Paket ab."""
    if len(texte) > PAKET:
        reihe = sorted(range(len(texte)), key=lambda i: (len(texte[i]), i))
        werte = _bewerten(sitzung, tok, frage, [texte[i] for i in reihe])
        aus = [0.0] * len(texte)
        for i, w in zip(reihe, werte):
            aus[i] = w
        return aus
    return _bewerten(sitzung, tok, frage, texte)


def _bewerten(sitzung, tok, frage, texte):
    leistung.bibliotheken_vorbereiten()
    import numpy as np
    kod = tok.encode_batch([(frage, t) for t in texte])
    feed = {"input_ids": np.array([k.ids for k in kod], dtype=np.int64),
            "attention_mask": np.array([k.attention_mask for k in kod], dtype=np.int64)}
    if "token_type_ids" in {e.name for e in sitzung.get_inputs()}:
        feed["token_type_ids"] = np.array([k.type_ids for k in kod], dtype=np.int64)
    roh = np.concatenate([sitzung.run(None, {n: v[i:i + PAKET] for n, v in feed.items()})[0][:, 0]
                          for i in range(0, len(texte), PAKET)])
    return [round(float(w), 4) for w in roh]


def umordnen(frage, treffer, ordner, faeden=4, laden_=laden, rein=False, genau=False):
    """treffer: [{dok, text, titel, …}] nach Rang. Rückgabe (treffer, nachsortiert).

    rein=True (Kandidaten aus Wort- und Bedeutungssuche): alle übergebenen Abschnitte bewerten und allein nach dem
    Reranker ordnen. Sonst Rangfusion mit der bisherigen Reihenfolge. Der Wert steht jeweils in treffer['rerank'].
    """
    sitzung, tok = laden_(ordner, faeden, genau) if genau else laden_(ordner, faeden)
    if rein:
        if sitzung is None or len(treffer) < 2:
            return treffer, False
        werte = bewerten(sitzung, tok, frage, [eingabe(t) for t in treffer])
        neu = [t | {"rerank": w} for t, w in zip(treffer, werte)]
        return sorted(neu, key=lambda t: -t["rerank"]), True
    wahl = auswahl(treffer)
    if sitzung is None or len(wahl) < 2:
        return treffer, False
    werte = bewerten(sitzung, tok, frage, [eingabe(treffer[i]) for i in wahl])
    rang = {i: p for p, i in enumerate(sorted(wahl, key=lambda i: (-werte[wahl.index(i)], i)), 1)}
    wert = {i: 1 / (RRF_K + i + 1) + (1 / (RRF_K + rang[i]) if i in rang else 0) for i in range(len(treffer))}
    bewertet = {i: treffer[i] | {"rerank": w} for i, w in zip(wahl, werte)}
    return [bewertet.get(i, treffer[i]) for i in sorted(range(len(treffer)), key=lambda i: (-wert[i], i))], True
