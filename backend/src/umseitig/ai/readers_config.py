import ipaddress
import socket
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai import schedule
from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.models import AiReader

CONFIG_SLOT = "reader_1"
# an id or owner containing one of these is a cloud model: photos would leave the network
CLOUD_WORDS = (
    "groq",
    "openai",
    "anthropic",
    "deepseek",
    "openrouter",
    "mistral",
    "gemini",
    "kimi",
    "together",
    "fireworks",
    "cohere",
    "perplexity",
    "xai",
    "gpt-",
    "claude",
    "grok",
    "azure",
    "bedrock",
    "vertex",
    "cerebras",
    "sambanova",
    "deepinfra",
    "nvidia",
)


def getaddrinfo_host(host: str, timeout: float = 2.0) -> list[str] | None:
    """The addresses a name resolves to, or None if it does not in time."""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        infos = pool.submit(socket.getaddrinfo, host, None).result(timeout)
    except OSError:  # no such name, or too slow (TimeoutError)
        return None
    finally:
        pool.shutdown(wait=False)
    return [str(info[4][0]) for info in infos]


# a name for the tests to replace
resolve_host: Callable[[str], list[str] | None] = getaddrinfo_host


def _is_global(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global


def is_external(address: str) -> bool:
    """Whether photos sent to the address leave the local network: it is, or a name resolves to,
    a global address. A name that does not resolve is judged by how it looks: `.local` and bare
    host names such as a Compose service are local."""
    host = (urlsplit(address).hostname or "").lower().rstrip(".")
    if not host:
        return True
    try:
        return _is_global(host)
    except ValueError:
        pass
    if resolved := resolve_host(host):
        return any(_is_global(a) for a in resolved)
    return not (host.endswith((".local", ".localhost")) or "." not in host)


def cloud_models(entries: Iterable[dict[str, Any]]) -> list[str]:
    """The ids of the offered models that look like they are forwarded to a cloud provider."""
    return [
        entry["id"]
        for entry in entries
        if any(word in f"{entry['id']} {entry.get('owned_by')}".lower() for word in CLOUD_WORDS)
    ]


def api_key(settings: Settings, reader: AiReader) -> str | None:
    """The reader's key, or None if it has none or cannot be decrypted. The reader from the
    configuration has the configured key, never a stored one."""
    if reader.from_config:
        configured = settings.model_api_key
        return (configured.get_secret_value() or None) if configured else None
    if reader.secret is None:
        return None
    try:
        return secrets.decrypt(settings, reader.secret)
    except secrets.SecretUnreadable:
        return None


def config_reader(settings: Settings) -> AiReader | None:
    """The reader the configuration asks for, not stored.

    It is enabled without a vision check: the bundled model is known to read images. Saving it in
    the app clears `from_config` and from then on it needs a check like any other reader.
    """
    if not (settings.model_url and settings.model_name):
        return None
    return AiReader(
        slot=CONFIG_SLOT,
        url=settings.model_url,
        model=settings.model_name,
        enabled=True,
        external_confirmed=True,
        from_config=True,
        failures=0,
    )


def load(db: Session, settings: Settings, slot: str) -> AiReader | None:
    """The stored reader, else for `reader_1` the one from the configuration."""
    stored = db.scalar(select(AiReader).where(AiReader.slot == slot))
    if stored is None and slot == CONFIG_SLOT:
        return config_reader(settings)
    return stored


def sync_config_reader(db: Session, settings: Settings) -> None:
    """Keeps a stored `reader_1` that came from the configuration in step with it, so that its
    backoff has a row. A reader saved in the app is left alone."""
    stored = db.scalar(select(AiReader).where(AiReader.slot == CONFIG_SLOT))
    wanted = config_reader(settings)
    read_again = None  # the model to read with, when the library is to be read again
    if stored is None:
        if wanted is not None:
            db.add(wanted)
            read_again = wanted.model
    elif stored.from_config:
        if wanted is None:
            db.delete(stored)
        else:
            read_again = wanted.model if stored.model != wanted.model else None
            stored.url, stored.model = wanted.url, wanted.model
    if read_again:
        db.flush()
        schedule.schedule_all(db, CONFIG_SLOT, read_again)
