import uuid
from typing import Self

from pydantic import BaseModel

from umseitig.models import User


class UserOut(BaseModel):
    id: uuid.UUID
    username: str
    display_name: str
    email: str | None
    role: str
    language: str
    disabled: bool
    oidc: bool

    @classmethod
    def from_user(cls, user: User) -> Self:
        return cls(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            role=user.role,
            language=user.language,
            disabled=user.disabled_at is not None,
            oidc=user.oidc_subject is not None,
        )
