import json
from pathlib import Path

import pytest

from tests.exporthelpers import make_image
from umseitig.export import metadata
from umseitig.export.errors import ExportError
from umseitig.export.metadata import ExifTool


def test_one_process_serves_many_commands(tmp_path: Path) -> None:
    a, b = make_image(tmp_path / "a.jpg"), make_image(tmp_path / "b.jpg")
    with ExifTool("exiftool") as tool:
        first = json.loads(tool.execute(["-j", str(a)]))[0]
        assert tool.process
        pid = tool.process.pid
        second = json.loads(tool.execute(["-j", str(b)]))[0]
        assert tool.process.pid == pid
    assert (first["FileName"], second["FileName"]) == ("a.jpg", "b.jpg")


def test_a_path_with_umlauts_is_read(tmp_path: Path) -> None:
    folder = tmp_path / "Fotos für Öl"
    folder.mkdir()
    image = make_image(folder / "bärchen.jpg")
    with ExifTool("exiftool") as tool:
        assert json.loads(tool.execute(["-j", str(image)]))[0]["FileName"] == "bärchen.jpg"


def test_close_ends_the_process() -> None:
    tool = ExifTool("exiftool")
    tool.execute(["-ver"])
    process = tool.process
    assert process
    tool.close()
    tool.close()
    assert process.poll() is not None
    assert tool.process is None


def test_a_failed_command_raises_and_the_next_one_works(tmp_path: Path) -> None:
    with ExifTool("exiftool") as tool:
        with pytest.raises(ExportError) as error:
            tool.execute(["-j", str(tmp_path / "missing.jpg")])
        assert error.value.code == "exiftool_failed"
        assert "File not found" in str(error.value)
        assert tool.execute(["-ver"]).strip()


def test_a_missing_program_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ExportError) as error:
        ExifTool(str(tmp_path / "no-exiftool")).execute(["-ver"])
    assert error.value.code == "exiftool_missing"


def test_a_dead_process_is_started_again() -> None:
    with ExifTool("exiftool") as tool:
        tool.execute(["-ver"])
        old = tool.process
        assert old
        old.kill()
        old.wait(10)
        assert tool.execute(["-ver"]).strip()
        assert tool.process
        assert tool.process.pid != old.pid


def test_a_hanging_program_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "slow"
    script.write_text("#!/bin/sh\nexec sleep 30\n")
    script.chmod(0o755)
    monkeypatch.setattr(metadata, "TIMEOUT", 1)
    tool = ExifTool(str(script))
    with pytest.raises(ExportError, match="timeout"):
        tool.execute(["-ver"])
    assert tool.process is None
