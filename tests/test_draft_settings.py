"""Tests for the persistent automatic draft preference."""

import json
from pathlib import Path

import pytest

from crycut.editor import settings


def test_keep_drafts_setting_preserves_existing_settings(tmp_path: Path) -> None:
    """Migrate existing settings and persist changes to the draft preference."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"schemaVersion": 1, "snapToGrid": True}))
    initial = settings.load(tmp_path)
    assert initial["keepDraftsOnQuit"] is False
    assert initial["snapToGrid"] is True

    settings.update(
        tmp_path, {"action": "set", "settings": {"keepDraftsOnQuit": True}}
    )
    persisted = settings.load(tmp_path)
    assert persisted["keepDraftsOnQuit"] is True
    assert persisted["snapToGrid"] is True

    with pytest.raises(ValueError):
        settings.update(
            tmp_path, {"action": "set", "settings": {"keepDraftsOnQuit": "yes"}}
        )
    assert settings.load(tmp_path)["keepDraftsOnQuit"] is True
