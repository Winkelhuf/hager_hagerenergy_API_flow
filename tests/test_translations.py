"""Übersetzungen: alle Sprachen haben dieselben Schlüssel und Platzhalter wie Englisch."""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

COMPONENT = Path(__file__).parents[1] / "custom_components" / "hager_energy_api"
EN = json.loads((COMPONENT / "translations" / "en.json").read_text(encoding="utf-8"))
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def _flat(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        out.update(_flat(value, path) if isinstance(value, dict) else {path: value})
    return out


def test_strings_json_is_english_source() -> None:
    assert json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8")) == EN


@pytest.mark.parametrize("lang", ["de", "fr", "nl"])
def test_language_matches_english(lang: str) -> None:
    other = _flat(json.loads((COMPONENT / "translations" / f"{lang}.json").read_text(encoding="utf-8")))
    english = _flat(EN)
    assert set(other) == set(english)
    for key, text in other.items():
        assert text.strip(), key
        assert sorted(PLACEHOLDER.findall(text)) == sorted(PLACEHOLDER.findall(english[key])), key


def test_every_sensor_key_is_translated() -> None:
    from custom_components.hager_energy_api.sensor import ENUM_OPTIONS, SENSOR_TRANSLATION_KEYS

    sensors = EN["entity"]["sensor"]
    assert set(SENSOR_TRANSLATION_KEYS) == set(sensors)
    for key, options in ENUM_OPTIONS.items():
        assert set(sensors[key]["state"]) == set(options), key
