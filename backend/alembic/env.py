"""Run online migrations using the application's database configuration."""

from alembic import context

from backend.app.models.db import engine

with engine.connect() as connection:
    context.configure(connection=connection, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()