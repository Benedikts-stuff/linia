import jedi
import pytest

@pytest.fixture(scope="session")
def jedi_cache_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("jedi")

@pytest.fixture(autouse=True)
def jedi_cache_in_tmp(monkeypatch, jedi_cache_dir):
    """Jedi's parso pickles go to a temporary folder, never to the user's cache (Ruling 35)."""
    monkeypatch.setattr(jedi.settings, "cache_directory", str(jedi_cache_dir))
