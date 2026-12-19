# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Energiefabrik Dresden GmbH
"""Dokumentensuche: lokale Volltextsuche über Ablagen, ohne Internet und ohne große KI."""
import os

# onnxruntime (optionaler Reranker) sendet sonst Telemetrie; Laufzeit bleibt ohne Netzaufrufe.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

__version__ = "0.2.10"
