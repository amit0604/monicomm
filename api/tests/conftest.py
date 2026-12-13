"""Every test gets its own config dir, so nothing writes to /data/config (the Mapper's link memory
writes there on each topology request). A test that sets MONICOMM_CONFIG_DIR itself still wins."""

import pytest

from app.core.config import get_settings


@pytest.fixture(autouse=True)
def _own_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("MONICOMM_CONFIG_DIR", str(tmp_path / "config"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
