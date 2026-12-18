import os
from pathlib import Path

import pytest

from umseitig.config import Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [n for n in os.environ if n.startswith("UMSEITIG_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    dirs = {name: tmp_path / name for name in ("data", "import", "export")}
    for d in dirs.values():
        d.mkdir()
    return Settings(
        secret_key="t" * 32,
        data_dir=dirs["data"],
        import_dir=dirs["import"],
        export_dir=dirs["export"],
    )
