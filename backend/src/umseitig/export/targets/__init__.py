from collections.abc import Callable

from umseitig.config import Settings
from umseitig.export.targets.base import TargetClient, TargetUnreachable
from umseitig.export.targets.folder import FolderTarget
from umseitig.export.targets.immich import ImmichTarget
from umseitig.models import ExportTarget

Factory = Callable[[Settings, ExportTarget], TargetClient]

# one entry per target type
REGISTRY: dict[str, Factory] = {"folder": FolderTarget, "immich": ImmichTarget}


def open_target(settings: Settings, target: ExportTarget) -> TargetClient:
    factory = REGISTRY.get(target.type)
    if factory is None:
        raise TargetUnreachable("target_type_unavailable", target.type)
    return factory(settings, target)
