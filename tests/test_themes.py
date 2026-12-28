"""Tests for the persistent shared interface theme."""

import json
from pathlib import Path

import pytest

from crycut.editor import settings


def test_theme_persists_and_preserves_existing_settings(tmp_path: Path) -> None:
    """Add a default theme to older settings and save each available theme."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"schemaVersion": 1, "keepDraftsOnQuit": True}))
    assert settings.load(tmp_path)["theme"] == "default"
    for theme in ("dark", "blue", "purple", "rose", "warm", "midnight", "default"):
        settings.update(tmp_path, {"action": "set", "settings": {"theme": theme}})
        saved = settings.load(tmp_path)
        assert saved["theme"] == theme
        assert saved["keepDraftsOnQuit"] is True
    for invalid in ("unknown", "", None, [], True):
        with pytest.raises(ValueError):
            settings.update(tmp_path, {"action": "set", "settings": {"theme": invalid}})
    assert settings.load(tmp_path)["theme"] == "default"
