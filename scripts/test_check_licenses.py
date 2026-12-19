import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "check_licenses", Path(__file__).parent / "check-licenses.py"
)
assert _spec and _spec.loader
check_licenses = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_licenses)


@pytest.mark.parametrize(
    ("expr", "ok"),
    [
        ("MIT", True),
        ("LGPL-3.0-only", True),
        ("MPL-2.0", True),
        ("BlueOak-1.0.0", True),
        ("GPL-3.0-only", False),
        ("AGPL-3.0", False),
        ("MIT OR GPL-3.0", True),
        ("MIT AND GPL-3.0", False),
        ("(MIT OR GPL-3.0) AND BSD-3-Clause", True),
        ("UNKNOWN", False),
        ("", False),
        ("GNU Lesser General Public License v3 (LGPLv3)", True),
        ("GNU General Public License v3 (GPLv3)", False),
        ("BSD License", True),
        ("MIT and GPL-3.0", False),
        ("MIT License AND GPL", False),
        ("MIT WITH", False),
    ],
)
def test_allowed(expr: str, ok: bool) -> None:
    assert check_licenses.allowed(expr) is ok


def test_main_blocks_and_reports(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pip = tmp_path / "pip.json"
    pnpm = tmp_path / "pnpm.json"
    pip.write_text(json.dumps([{"Name": "good", "License": "MIT"}, {"Name": "bad", "License": "GPL-3.0"}]))
    pnpm.write_text(json.dumps({"MIT": [{"name": "fine"}], "AGPL-3.0": [{"name": "worse"}]}))
    assert check_licenses.main([str(pip), str(pnpm)]) == 1
    out = capsys.readouterr().out
    assert "bad" in out and "worse" in out and "good" not in out and "fine" not in out


def test_main_passes(tmp_path: Path) -> None:
    pip = tmp_path / "pip.json"
    pnpm = tmp_path / "pnpm.json"
    pip.write_text(json.dumps([{"Name": "good", "License": "MIT"}]))
    pnpm.write_text(json.dumps({"ISC": [{"name": "fine"}]}))
    assert check_licenses.main([str(pip), str(pnpm)]) == 0
