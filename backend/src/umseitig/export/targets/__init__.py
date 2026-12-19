from collections.abc import Callable

from umseitig.config import Settings
from umseitig.export.targets.base import TargetClient, TargetUnreachable
from umseitig.export.targets.folder import FolderTarget
from umseitig.models import ExportTarget

Factory = Callable[[Settings, ExportTarget], TargetClient]

# one entry per target type; the Immich client registers here
REGISTRY: dict[str, Factory] = {"folder": FolderTarget}


def open_target(settings: Settings, target: ExportTarget) -> TargetClient:
    factory = REGISTRY.get(target.type)
    if factory is None:
        raise TargetUnreachable("target_type_unavailable", target.type)
    return factory(settings, target)
