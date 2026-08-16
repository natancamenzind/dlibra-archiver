import pytest

from dlibra_archiver.db import get_connection


@pytest.fixture
def tmp_config(tmp_path):
    def _write(content: str):
        path = tmp_path / "config.yaml"
        path.write_text(content, encoding="utf-8")
        return str(path)

    return _write


@pytest.fixture
def db_conn(tmp_path):
    conn = get_connection(str(tmp_path / "archiver.db"))
    yield conn
    conn.close()
