"""Read-only database access.

Every connection this module hands out is locked to read-only at three levels:

1.  The connection string is expected to point at a database user that only has
    SELECT / USAGE grants (this is the real protection - enforce it on the DB).
2.  On every physical connect we put the session itself into read-only mode, so
    the server rejects any write even if the user were over-privileged.
3.  Any raw SQL that passes through `run_readonly_sql` is checked against a
    keyword denylist before it is sent.

The agent never issues DDL or DML of its own; it only reads catalog metadata.
"""

import logging
import os
import re

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine

logger = logging.getLogger("db-connector")

WRITE_KEYWORDS = (
    "insert", "update", "delete", "merge", "upsert", "truncate", "drop",
    "alter", "create", "grant", "revoke", "comment on", "call", "do",
    "copy", "vacuum", "reindex", "refresh", "lock", "set",
)

# Statements the session should run before anything else, per dialect.
READ_ONLY_PRELUDE = {
    "postgresql": ["SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"],
    "mysql": ["SET SESSION TRANSACTION READ ONLY"],
    "mariadb": ["SET SESSION TRANSACTION READ ONLY"],
    "sqlite": [],      # enforced via the URI (mode=ro) when a file path is used
    "mssql": [],       # enforce with a db_datareader-only login
    "oracle": ["SET TRANSACTION READ ONLY"],
}


class WriteAttemptError(RuntimeError):
    """Raised when something tries to push a non-SELECT statement through."""


def assert_select_only(sql: str) -> str:
    """Reject anything that is not a plain read."""
    stripped = re.sub(r"(--[^\n]*)|(/\*.*?\*/)", " ", sql, flags=re.S).strip().lower()
    if not stripped.startswith(("select", "with", "show", "explain", "describe")):
        raise WriteAttemptError(f"Refusing non-read statement: {sql[:80]!r}")
    for keyword in WRITE_KEYWORDS:
        if re.search(rf"(^|[\s(;,]){re.escape(keyword)}\b", stripped):
            raise WriteAttemptError(f"Refusing statement containing {keyword!r}: {sql[:80]!r}")
    if ";" in stripped.rstrip(";"):
        raise WriteAttemptError("Refusing multi-statement SQL")
    return sql


def build_readonly_engine(db_url=None, connect_args=None) -> Engine:
    """Creates a SQLAlchemy engine pinned to read-only sessions.

    `connect_args` is passed straight to the driver. The profiler uses it to set a
    per-statement timeout, because doing that in SQL would need `SET`, which
    `assert_select_only` rejects - correctly.
    """
    db_url = db_url or os.getenv("DB_URL")
    if not db_url:
        raise ValueError("DB_URL is not set. Point it at a read-only database user.")

    engine = create_engine(db_url, pool_pre_ping=True, future=True,
                           connect_args=connect_args or {})
    dialect = engine.dialect.name
    prelude = READ_ONLY_PRELUDE.get(dialect, [])

    @event.listens_for(engine, "connect")
    def _force_read_only(dbapi_connection, connection_record):
        if not prelude:
            return
        cursor = dbapi_connection.cursor()
        try:
            for statement in prelude:
                cursor.execute(statement)
            dbapi_connection.commit()
        except Exception as exc:  # a read-only user may not even be allowed to SET
            logger.warning(f"Could not set session read-only on {dialect}: {exc}")
        finally:
            cursor.close()

    logger.info(f"Read-only engine ready for dialect '{dialect}'")
    return engine


def run_readonly_sql(engine: Engine, sql: str, params=None):
    """Executes a guarded read query and returns a list of row mappings."""
    assert_select_only(sql)
    with engine.connect() as conn:
        result = conn.execute(text(sql), params or {})
        return [dict(row) for row in result.mappings()]
