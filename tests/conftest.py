import jedi
import pytest

from tests.helpers import Server

@pytest.fixture(scope="session")
def jedi_cache_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("jedi")

@pytest.fixture(autouse=True)
def jedi_cache_in_tmp(monkeypatch, jedi_cache_dir):
    """Jedi's parso pickles go to a temporary folder, never to the user's cache (Ruling 35)."""
    monkeypatch.setattr(jedi.settings, "cache_directory", str(jedi_cache_dir))

@pytest.fixture
def server():
    """Starts stand-ins for llama-server (helpers.Server) with the given options; all stop after the test."""
    servers = []
    def start(**kwargs):
        servers.append(Server(**kwargs))
        return servers[-1]
    yield start
    for stub in servers:
        stub.close()
