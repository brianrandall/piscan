from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_machine_config(tmp_path, monkeypatch):
    """Keep a real machine-local pi/config.toml (e.g. source = live) out of unit tests."""

    config = tmp_path / "test-config.toml"
    config.write_text('[recording]\nsource = "synthetic"\n', encoding="utf-8")
    monkeypatch.setenv("PISCAN_CONFIG", str(config))
