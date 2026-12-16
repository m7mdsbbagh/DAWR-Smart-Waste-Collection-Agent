
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def required_env(name: str) -> str:
    value = os.getenv(name)

    if not value:
        raise RuntimeError(
            f"Missing environment variable: {name}"
        )

    return value


DB_NAME = required_env("DB_NAME")
DB_SCHEMA = required_env("DB_SCHEMA")
DB_APP_USER = required_env("DB_APP_USER")
DB_PORT = int(required_env("DB_PORT"))

if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", DB_SCHEMA):
    raise ValueError("Invalid database schema name")


DATABASE_URL = URL.create(
    drivername="postgresql+psycopg",
    username=DB_APP_USER,
    password=required_env("DB_APP_PASSWORD"),
    host=required_env("DB_HOST"),
    port=DB_PORT,
    database=DB_NAME,
)

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={
        "options": f"-csearch_path={DB_SCHEMA},public"
    },
)
