"""Alembic environment. init_db() passes its own connection; the command line opens one from DATABASE_URL."""
from alembic import context

from app.models import Base, engine


def run(conn):
    context.configure(connection=conn, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if conn := context.config.attributes.get("connection"):
    run(conn)
else:
    with engine().connect() as c:
        run(c)
        c.commit()
