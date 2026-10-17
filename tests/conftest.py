import pytest

from chatty.config import Settings


@pytest.fixture
def settings(tmp_path):
    # Embeddings off by default: tests that need them use the deterministic "hash" one.
    return Settings(provider="fake", data_dir=tmp_path, embeddings="off", _env_file=None)
