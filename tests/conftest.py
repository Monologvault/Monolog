"""Shared test setup: run against src/ and keep every test away from real user data."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))


@pytest.fixture(autouse=True)
def _no_real_settings(tmp_path, monkeypatch):
    """App settings (zoom) never read or write the real %LOCALAPPDATA%\\MonoLog\\settings.json."""
    monkeypatch.setenv("MONOLOG_SETTINGS_DIR", str(tmp_path / "settings"))


@pytest.fixture
def ledger_dir(tmp_path, monkeypatch):
    """Sync ledgers go to a temporary folder instead of %LOCALAPPDATA%\\MonoLog\\Ledgers."""
    path = tmp_path / "Ledgers"
    monkeypatch.setenv("MONOLOG_LEDGER_DIR", str(path))
    return path
