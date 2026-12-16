
from __future__ import annotations

import logging.config
import os
import re
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.pool import NullPool


config = context.config

if config.config_file_name:
    logging.config.fileConfig(config.config_file_name)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def required_env(name: str) -> str:
    value = os.getenv(name)

    if value is None or not value.strip():
        raise RuntimeError(
            f"Missing environment variable: {name}"
        )

    return value


DB_HOST = required_env("DB_HOST")
DB_NAME = required_env("DB_NAME")
DB_SCHEMA = required_env("DB_SCHEMA")

DB_MIGRATOR_USER = required_env("DB_MIGRATOR_USER")
DB_MIGRATOR_PASSWORD = required_env("DB_MIGRATOR_PASSWORD")

try:
    DB_PORT = int(required_env("DB_PORT"))
except ValueError as exc:
    raise RuntimeError("Invalid DB_PORT") from exc

if not 1 <= DB_PORT <= 65535:
    raise ValueError("DB_PORT is outside the valid range")

if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", DB_SCHEMA):
    raise ValueError("Invalid database schema name")

if DB_SCHEMA.lower() in {"public", "pg_catalog", "information_schema"}:
    raise RuntimeError("DAWR must use a dedicated schema")

if DB_MIGRATOR_USER == required_env("DB_APP_USER"):
    raise RuntimeError("Application and migration roles must be separate")


from src.models import Base


target_metadata = Base.metadata

if target_metadata.schema != DB_SCHEMA:
    raise RuntimeError("Model schema does not match DB_SCHEMA")

if any(
    table.schema != DB_SCHEMA
    for table in target_metadata.tables.values()
):
    raise RuntimeError("Models contain tables outside the DAWR schema")


MIGRATOR_DATABASE_URL = URL.create(
    drivername="postgresql+psycopg",
    username=DB_MIGRATOR_USER,
    password=DB_MIGRATOR_PASSWORD,
    host=DB_HOST,
    port=DB_PORT,
    database=DB_NAME,
)


def include_name(name, type_, parent_names):
    """Limit autogeneration to DAWR-managed tables."""

    if type_ == "schema":
        return name == DB_SCHEMA

    if type_ == "table":
        schema_name = parent_names.get("schema_name")

        return (
            schema_name == DB_SCHEMA
            and f"{DB_SCHEMA}.{name}" in target_metadata.tables
        )

    return True


def verify_database(connection: Connection) -> None:
    """Validate the database, role, schema and PostGIS."""

    result = connection.execute(
        text("""
            SELECT
                current_database(),
                current_user,
                current_schema(),
                EXISTS (
                    SELECT 1
                    FROM pg_namespace
                    WHERE nspname = :schema
                ),
                (
                    SELECT extversion
                    FROM pg_extension
                    WHERE extname = 'postgis'
                )
        """),
        {"schema": DB_SCHEMA},
    ).one()

    (
        database,
        user,
        default_schema,
        schema_exists,
        postgis_version,
    ) = result

    if database != DB_NAME:
        raise RuntimeError("Connected to the wrong database")

    if user != DB_MIGRATOR_USER:
        raise RuntimeError("Incorrect migration role")

    if default_schema != "public":
        raise RuntimeError(
            "Alembic requires public as the default schema"
        )

    if not schema_exists:
        raise RuntimeError(f"Target schema does not exist: {DB_SCHEMA}")

    if not postgis_version:
        raise RuntimeError("PostGIS extension is not installed")

    has_usage, has_create = connection.execute(
        text("""
            SELECT
                has_schema_privilege(
                    current_user, :schema, 'USAGE'
                ),
                has_schema_privilege(
                    current_user, :schema, 'CREATE'
                )
        """),
        {"schema": DB_SCHEMA},
    ).one()

    if not has_usage:
        raise RuntimeError("Migrator lacks schema USAGE privilege")

    if not has_create:
        raise RuntimeError("Migrator lacks schema CREATE privilege")

    print(f"DAWR Database: {database}")
    print(f"Migration User: {user}")
    print(f"Default Schema: {default_schema}")
    print(f"Target Schema: {DB_SCHEMA}")
    print(f"PostGIS Version: {postgis_version}")


def migration_options() -> dict:
    """Shared migration settings."""

    return {
        "target_metadata": target_metadata,
        "include_schemas": True,
        "include_name": include_name,
        "version_table": "alembic_version",
        "version_table_schema": DB_SCHEMA,
        "compare_type": True,
        "compare_server_default": True,
        "transactional_ddl": True,
    }


def run_migrations_offline() -> None:
    """Generate migration SQL without connecting."""

    context.configure(
        dialect_name="postgresql",
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **migration_options(),
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using the dedicated migrator role."""

    connectable = create_engine(
        MIGRATOR_DATABASE_URL,
        poolclass=NullPool,
        connect_args={
            "options": "-csearch_path=public"
        },
    )

    try:
        with connectable.connect() as connection:

            # Complete preflight checks in a separate transaction.
            with connection.begin():
                verify_database(connection)

            if connection.in_transaction():
                raise RuntimeError(
                    "Unexpected open transaction before Alembic"
                )

            # Keep DAWR explicit during schema reflection.
            context.configure(
                connection=connection,
                **migration_options(),
            )

            with context.begin_transaction():
                context.run_migrations()

    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
