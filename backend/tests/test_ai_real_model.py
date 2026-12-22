"""Reads your own back scans with a real model server. Local only, never in CI.

    UMSEITIG_TEST_MODEL_URL=http://127.0.0.1:8080/v1 pytest tests/test_ai_real_model.py -s

The backs are private: the test prints measurements and nothing from the photos or the answers,
and its assertion messages hold numbers only. `UMSEITIG_TEST_BACKS_DIR` names the folder with the
JPEGs and `back_text.md` (`## <file name>` and the typed text below it); `UMSEITIG_TEST_MODEL_NAME`
the model (else the first one the server offers).
"""

import os
import re
import statistics
import time
from pathlib import Path

import pytest

from umseitig.ai import client, prompts, read

URL = os.environ.get("UMSEITIG_TEST_MODEL_URL")
BACKS = Path(os.environ.get("UMSEITIG_TEST_BACKS_DIR", ""))
EDGES = (1600, 2048)

pytestmark = [
    pytest.mark.skipif(not URL, reason="UMSEITIG_TEST_MODEL_URL is not set"),
    pytest.mark.skipif(
        not os.environ.get("UMSEITIG_TEST_BACKS_DIR"), reason="UMSEITIG_TEST_BACKS_DIR is not set"
    ),
]


def truth() -> dict[str, str]:
    text = (BACKS / "back_text.md").read_text()
    return {
        name: " ".join(body.split())
        for name, body in re.findall(r"^## (\S+)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    }


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


@pytest.mark.parametrize("edge", EDGES)
def test_owner_backs(edge: int) -> None:
    assert URL is not None
    wanted = truth()
    name = os.environ.get("UMSEITIG_TEST_MODEL_NAME") or client.models(URL, None)[0]["id"]
    errors: list[float] = []
    dates = valid = 0
    seconds: list[float] = []
    for file, expected in wanted.items():
        image = read.render_input(BACKS / file, "image/jpeg", 0, 10**9, 0, None, edge)
        started = time.monotonic()
        answer = client.ask(URL, None, name, prompts.BACK, prompts.BACK.prompt("German"), image)
        seconds.append(time.monotonic() - started)
        if answer.result is None:
            continue
        valid += 1
        dates += answer.result["date"] is not None
        got = " ".join(answer.result["text"].split())
        errors.append(distance(got, expected) / max(len(expected), 1))
    median = statistics.median(errors) if errors else 1.0
    print(  # noqa: T201
        f"\nlong edge {edge}: valid {valid}/{len(wanted)}, with a date {dates}, "
        f"median wrong characters {median:.1%}, {statistics.mean(seconds):.0f} s per back"
    )
    assert valid == len(wanted)
    assert median < 0.15
