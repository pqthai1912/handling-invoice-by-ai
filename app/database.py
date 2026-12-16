from functools import cache
from os import getenv
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import URL, Engine, create_engine, event

from app.settings import data_dir


class DatabaseConfigurationError(ValueError):
    pass


@cache
def get_engine() -> Engine:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    config = dotenv_values(env_path, interpolate=False)
    mode = getenv("INVOICE_DB", config.get("INVOICE_DB")) or "mysql"
    if mode == "sqlite":
        directory = data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        engine = create_engine(URL.create("sqlite+pysqlite", database=str(directory / "invoices.db")))

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

        return engine
    if mode != "mysql":
        raise DatabaseConfigurationError("INVOICE_DB must be mysql or sqlite.")

    password = getenv("MYSQL_PASSWORD", config.get("MYSQL_PASSWORD"))
    if not password:
        raise DatabaseConfigurationError("Set MYSQL_PASSWORD in the project's .env file")

    try:
        port = int(getenv("MYSQL_PORT", config.get("MYSQL_PORT")) or "3307")
    except ValueError as exc:
        raise DatabaseConfigurationError("MYSQL_PORT must be an integer") from exc
    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError("MYSQL_PORT must be between 1 and 65535")

    url = URL.create(
        "mysql+pymysql",
        username="invoice_app",
        password=password,
        host="127.0.0.1",
        port=port,
        database="invoice_ai",
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_timeout=5,
        connect_args={"connect_timeout": 3, "read_timeout": 5, "write_timeout": 5},
    )

