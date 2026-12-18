import argparse

from umseitig.config import get_settings
from umseitig.db import migrate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="umseitig")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--no-worker", action="store_true")
    serve.add_argument("--host", default="0.0.0.0")  # noqa: S104
    serve.add_argument("--port", type=int, default=8000)
    for name in ("worker", "migrate", "create-admin"):
        sub.add_parser(name)
    args = parser.parse_args(argv)
    if args.command == "migrate":
        migrate(get_settings().database_url)
        return 0
    print(f"{args.command}: not implemented")
    return 2
