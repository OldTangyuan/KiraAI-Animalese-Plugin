"""Animalese-style speech core.

This package is deliberately *not* a TTS adapter. It turns text into a score of
short syllable units, then renders that score into a WAV file. It is
host-independent: the KiraAI plugin adapter lives in the repository root
(``manifest.json`` / ``main.py``) and is the only place that touches host
contracts.
"""

from .bank import Bank, ProceduralBank, WavBank
from .english import EnglishAnalyzer
from .model import Unit
from .render import RenderResult, render_score
from .score import ScoreBuilder

__all__ = [
    "Bank",
    "EnglishAnalyzer",
    "ProceduralBank",
    "WavBank",
    "RenderResult",
    "ScoreBuilder",
    "Unit",
    "render_score",
]
