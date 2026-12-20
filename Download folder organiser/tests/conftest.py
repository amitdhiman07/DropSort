"""Keep UI tests from writing the real DropSort settings file."""

from __future__ import annotations

import pytest

from dropsort.config import DropSortConfig


@pytest.fixture(autouse=True)
def _isolate_dropsort_config(tmp_path, monkeypatch):
    cfg_path = tmp_path / "dropsort-config.json"
    monkeypatch.setattr(DropSortConfig, "config_path", classmethod(lambda cls: cfg_path))
    # Live mouse and keyboard must not stop a screen action while tests run.
    monkeypatch.setattr("dropsort.agent.screen_guard.taken_over", lambda: False)
    yield cfg_path
