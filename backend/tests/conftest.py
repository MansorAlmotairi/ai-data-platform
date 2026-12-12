import pytest

from app.engine.storage import Project


@pytest.fixture
def project(tmp_path):
    (tmp_path / "source").mkdir()
    return Project("test", tmp_path)
