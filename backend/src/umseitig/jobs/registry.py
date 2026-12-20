from collections.abc import Callable
from typing import Any

Handler = Callable[[dict[str, Any]], None]

_handlers: dict[str, Handler] = {}


def register(type: str) -> Callable[[Handler], Handler]:
    def decorator(handler: Handler) -> Handler:
        _handlers[type] = handler
        return handler

    return decorator


def get(type: str) -> Handler:
    return _handlers[type]


def types() -> frozenset[str]:
    return frozenset(_handlers)
