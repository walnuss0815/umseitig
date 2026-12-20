from sqlalchemy.orm import Session

from umseitig.models import AppSetting

AUTO_SAVE_DATES_KEY = "ai.auto_save_dates"
IMAGE_LONG_EDGE_KEY = "ai.image_long_edge"
DEFAULT_LONG_EDGE = 2048
LONG_EDGE_RANGE = range(256, 8193)


def auto_save_dates(db: Session) -> bool:
    """Whether dates read from a photo may be saved unreviewed; off until an admin turns it on."""
    row = db.get(AppSetting, AUTO_SAVE_DATES_KEY, populate_existing=True)
    return row is not None and row.value is True


def image_long_edge(db: Session) -> int:
    """The long edge in pixels of the image a model is shown; a bad stored value is ignored."""
    row = db.get(AppSetting, IMAGE_LONG_EDGE_KEY, populate_existing=True)
    value = None if row is None else row.value
    if isinstance(value, int) and not isinstance(value, bool) and value in LONG_EDGE_RANGE:
        return value
    return DEFAULT_LONG_EDGE
