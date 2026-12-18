from alembic import context

from umseitig import models  # noqa: F401  (registers the tables on Base.metadata)
from umseitig.db import Base, make_engine

engine = make_engine(context.config.attributes["url"])
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
