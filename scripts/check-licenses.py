"""Fail if a dependency license is outside the allowlist.

Usage: check-licenses.py PIP_JSON PNPM_JSON
  PIP_JSON   output of `pip-licenses --format=json`
  PNPM_JSON  output of `pnpm licenses list --json` (all packages: the SPA bundles devDependencies)
"""

import json
import re
import sys

# Reviewed exceptions: package name -> why its license is acceptable.
ALLOW_PACKAGES: dict[str, str] = {
    "numpy": "bundles BSD-3-Clause, 0BSD, MIT, CC0-1.0 and Zlib code; Zlib is permissive",
}

# Lowercase prefixes of SPDX ids and trove classifier names. GPL and AGPL are deliberately absent;
# "gnu lesser" / "gnu library" are the LGPL classifiers.
ALLOWED_PREFIXES = (
    "mit", "bsd", "apache", "isc", "0bsd", "unlicense", "the unlicense", "cc0", "hpnd",
    "historical permission", "python-2.0", "psf", "python software foundation",
    "lgpl", "gnu lesser", "gnu library", "mpl", "mozilla public", "blueoak",
)  # fmt: skip


def _parse(tokens: list[str]) -> bool:
    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def take() -> str:
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def atom() -> bool:
        if peek() is None or peek() in (")", "AND", "OR", "WITH"):
            raise ValueError("expected license id")
        if peek() == "(":
            take()
            value = either()
            if peek() != ")":
                raise ValueError("expected )")
            take()
            return value
        ok = take().lower().startswith(ALLOWED_PREFIXES)
        if peek() == "WITH":  # license exception: the base license decides
            take()
            take()
        return ok

    def both() -> bool:
        value = atom()
        while peek() == "AND":
            take()
            value = atom() and value
        return value

    def either() -> bool:
        value = both()
        while peek() == "OR":
            take()
            value = both() or value
        return value

    result = either()
    if pos != len(tokens):
        raise ValueError("trailing tokens")
    return result


def allowed(expr: str) -> bool:
    """True if every ';'-separated part of `expr` is an allowed license expression."""
    expr = expr.strip()
    if not expr:
        return False
    for part in expr.split(";"):
        part = part.strip()
        try:
            ok = _parse(re.findall(r"[()]|[^\s()]+", part))
        except IndexError:  # "MIT WITH" without an exception id
            ok = False
        except ValueError:  # free text such as a trove classifier
            low = part.lower()
            ok = low.startswith(ALLOWED_PREFIXES) and not re.search(r"\b(a?gpl|gnu general|affero)", low)
        if not ok:
            return False
    return True


def blocked_packages(pip_json: str, pnpm_json: str) -> list[tuple[str, str]]:
    with open(pip_json) as f:
        pip = [(p["Name"], p["License"]) for p in json.load(f)]
    with open(pnpm_json) as f:
        pnpm = [(p["name"], lic) for lic, pkgs in json.load(f).items() for p in pkgs]
    return sorted(
        (name, lic)
        for name, lic in pip + pnpm
        if name not in ALLOW_PACKAGES and not allowed(lic)
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    blocked = blocked_packages(*argv)
    for name, lic in blocked:
        print(f"blocked: {name}: {lic}")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
