from sqlalchemy.orm import Session

from umseitig.settings_store import get_setting

AUTO_SAVE_DATES_KEY = "ai.auto_save_dates"
IMAGE_LONG_EDGE_KEY = "ai.image_long_edge"
DEFAULT_LONG_EDGE = 2048
LONG_EDGE_RANGE = range(256, 8193)


def auto_save_dates(db: Session) -> bool:
    """Whether dates read from a photo may be saved unreviewed; off until an admin turns it on."""
    return get_setting(db, AUTO_SAVE_DATES_KEY, None) is True


def image_long_edge(db: Session) -> int:
    """The long edge in pixels of the image a model is shown; a bad stored value is ignored."""
    value = get_setting(db, IMAGE_LONG_EDGE_KEY, None)
    if isinstance(value, int) and not isinstance(value, bool) and value in LONG_EDGE_RANGE:
        return value
    return DEFAULT_LONG_EDGE
