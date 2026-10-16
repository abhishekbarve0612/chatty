import pytest

from chatty.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(provider="fake", data_dir=tmp_path, _env_file=None)
