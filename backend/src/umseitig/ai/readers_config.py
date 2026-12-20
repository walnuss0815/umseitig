import ipaddress
from collections.abc import Iterable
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
)
PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "169.254.0.0/16")
)


def is_external(address: str) -> bool:
    """Whether the address leaves the local network: not loopback, private, `.local` or a bare
    host name such as a Compose service. A name is not resolved."""
    host = (urlsplit(address).hostname or "").lower().rstrip(".")
    if not host:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return not (host.endswith((".local", ".localhost")) or "." not in host)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (ip.is_loopback or any(ip in net for net in PRIVATE_NETWORKS))


def cloud_models(entries: Iterable[dict[str, Any]]) -> list[str]:
    """The ids of the offered models that look like they are forwarded to a cloud provider."""
    return [
        entry["id"]
        for entry in entries
        if any(word in f"{entry['id']} {entry.get('owned_by')}".lower() for word in CLOUD_WORDS)
    ]


def api_key(settings: Settings, reader: AiReader) -> str | None:
    """The reader's key, or None if it has none or cannot be decrypted."""
    if reader.secret is None:
        return None
    try:
        return secrets.decrypt(settings, reader.secret)
    except secrets.SecretUnreadable:
        return None


def config_reader(settings: Settings) -> AiReader | None:
    """The reader the configuration asks for, not stored."""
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
    read_again = False
    if stored is None:
        if wanted is not None:
            db.add(wanted)
            read_again = True
    elif stored.from_config:
        if wanted is None:
            db.delete(stored)
        else:
            read_again = stored.model != wanted.model
            stored.url, stored.model = wanted.url, wanted.model
    if read_again:
        db.flush()
        schedule.enqueue_all(db)
