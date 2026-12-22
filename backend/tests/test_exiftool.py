import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from tests.exporthelpers import make_image, read_tags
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


DESCRIPTION = "Zeile 1\nZeile 2\r\nC:\\pfad\\ 😀 -execute -stay_open {ready1} =0=post1 ä"
CITY = "Köln\n-execute"
NAMES = ["Ä-tag", "-stay_open", "-execute", "{ready2}", "😀 \\ back", "-@"]


def written(path: Path, exiftool: str | ExifTool) -> dict[str, Any]:
    metadata.write_metadata(
        exiftool,
        path,
        keep_orientation=False,
        date=dt.datetime(1974, 6, 14, 19),
        description=DESCRIPTION,
        names=NAMES,
        place=(-33.5, -70.25),
        city=CITY,
    )
    # the file system's own tags (name, dates, permissions) differ between two files
    return {
        k: v
        for k, v in read_tags(path).items()
        if k != "SourceFile" and not k.startswith("System:")
    }


def test_the_long_running_tool_writes_what_the_one_shot_writes(tmp_path: Path) -> None:
    one, other = make_image(tmp_path / "one.jpg"), tmp_path / "other.jpg"
    other.write_bytes(one.read_bytes())
    expected = written(one, "exiftool")
    with ExifTool("exiftool") as tool:
        assert written(other, tool) == expected
        assert tool.execute(["-ver"]).strip()  # and the session still answers
    assert hashlib.sha256(one.read_bytes()).digest() == hashlib.sha256(other.read_bytes()).digest()
    assert expected["IFD0:ImageDescription"] == DESCRIPTION
    assert sorted(map(str, expected["XMP-dc:Subject"])) == sorted(NAMES)
