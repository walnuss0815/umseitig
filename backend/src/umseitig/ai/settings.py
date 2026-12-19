from sqlalchemy.orm import Session

from umseitig.models import AppSetting

AUTO_SAVE_DATES_KEY = "ai.auto_save_dates"


def auto_save_dates(db: Session) -> bool:
    """Whether dates read from a photo may be saved unreviewed; off until an admin turns it on."""
    row = db.get(AppSetting, AUTO_SAVE_DATES_KEY, populate_existing=True)
    return row is not None and row.value is True
