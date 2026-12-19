from alembic import context

from umseitig import models  # noqa: F401  (registers the tables on Base.metadata)
from umseitig.db import Base, make_engine

engine = make_engine(context.config.attributes["url"])
sqlite = engine.dialect.name == "sqlite"
try:
    with engine.connect() as connection:
        if sqlite:
            # Batch migrations drop and rename tables, which foreign key enforcement would refuse
            # while rows point at them. The pragma is a no-op inside a transaction.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
            transactional_ddl=True if sqlite else None,
        )
        with context.begin_transaction():
            if sqlite:
                # pysqlite does not open a transaction before DDL; without one a failed
                # migration leaves its half-built tables behind
                connection.exec_driver_sql("BEGIN")
            else:
                # app pods starting together: the second one waits, then finds nothing to do
                connection.exec_driver_sql("SELECT pg_advisory_xact_lock(7355609)")
            context.run_migrations()
            if sqlite:
                violations = connection.exec_driver_sql("PRAGMA foreign_key_check").all()
                if violations:
                    raise RuntimeError(f"migration left broken foreign keys: {violations}")
        if sqlite:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
finally:
    engine.dispose()
