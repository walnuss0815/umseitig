"""give failed files a machine-readable error code

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

source_file = sa.table(
    "source_file",
    sa.column("error", sa.String()),
    sa.column("error_code", sa.String()),
)

# the reasons written before the codes existed; anything else was some kind of unreadable file
CODES = {
    "file type not supported": "unsupported_type",
    "HEIC is not supported yet": "heic_unsupported",
    "file is larger than the size limit": "too_large",
    "image is larger than the pixel limit": "too_many_pixels",
    "password-protected PDF": "password_protected",
    "file disappeared": "disappeared",
    "file disappeared before import": "disappeared",
    "file is empty": "empty_file",
    "file did not become readable": "never_readable",
    "import failed repeatedly": "import_failed_repeatedly",
    "file could not be read": "read_error",
}


def upgrade() -> None:
    op.add_column("source_file", sa.Column("error_code", sa.String(), nullable=True))
    for text, code in CODES.items():
        op.execute(
            sa.update(source_file).values(error_code=code).where(source_file.c.error == text)
        )
    op.execute(
        sa.update(source_file)
        .values(error_code="unreadable")
        .where(source_file.c.error.is_not(None), source_file.c.error_code.is_(None))
    )


def downgrade() -> None:
    with op.batch_alter_table("source_file") as batch:
        batch.drop_column("error_code")
