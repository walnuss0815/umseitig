import pytest

from umseitig.cli import main


@pytest.mark.parametrize(
    "argv", [["serve"], ["serve", "--no-worker", "--port", "9000"], ["worker"]]
)
def test_unimplemented_commands(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 2
    assert "not implemented" in capsys.readouterr().out
