"""The Lab and Models sentences stay inside the forecast wording rules."""

import re
from pathlib import Path

from quantora_engine.models.contract import forbidden_forecast_words

_COPY = Path(__file__).resolve().parents[3] / "app/src/screens/forecastCopy.ts"
_STRING = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)"')


def test_forecast_screen_copy_has_no_forbidden_words() -> None:
    text = _COPY.read_text(encoding="utf-8")
    for sentence in _STRING.findall(text):
        assert forbidden_forecast_words(sentence) == [], sentence
