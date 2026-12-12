"""Reusable SQLite connection manager with read-only safety and parameterized queries."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable

import pandas as pd


class DatabaseConnectionError(RuntimeError):
    """Raised when a SQLite database file cannot be opened or queried."""


SQLITE_DATABASES: tuple[str, ...] = (
    "ads",
    "case_scopes",
    "delivery_report",
    "outcome_reports",
    "secondary_reports",
    "ad_limits",
    "ab_tests",
    "video_segment_metrics",
)


class DatabaseManager:
    """Manages cached, read-only SQLite connections across all dataset databases."""

    def __init__(self, dataset_dir: str | Path, read_only: bool = True):
        self.dataset_dir = Path(dataset_dir)
        self.read_only = read_only
        self._connections: dict[str, sqlite3.Connection] = {}

    def get_connection(self, db_name: str) -> sqlite3.Connection:
        """Return a cached sqlite3.Connection for db_name (without .sqlite suffix)."""
        if db_name in self._connections:
            return self._connections[db_name]

        db_path = self.dataset_dir / f"{db_name}.sqlite"
        if not db_path.exists():
            raise DatabaseConnectionError(f"SQLite database not found: {db_path}")

        try:
            if self.read_only:
                uri = f"{db_path.resolve().as_uri()}?mode=ro"
                conn = sqlite3.connect(uri, uri=True)
            else:
                conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            self._connections[db_name] = conn
            return conn
        except sqlite3.Error as exc:
            raise DatabaseConnectionError(f"Failed to connect to {db_path}: {exc}") from exc

    def query_rows(
        self, db_name: str, sql: str, params: Iterable[Any] = ()
    ) -> list[dict[str, Any]]:
        """Execute a parameterized SQL query and return a list of row dicts."""
        conn = self.get_connection(db_name)
        try:
            cur = conn.execute(sql, tuple(params))
            return [dict(row) for row in cur.fetchall()]
        except sqlite3.Error as exc:
            raise DatabaseConnectionError(
                f"Query failed on {db_name}: {exc} | SQL: {sql}"
            ) from exc

    def query_df(
        self, db_name: str, sql: str, params: Iterable[Any] = ()
    ) -> pd.DataFrame:
        """Execute a parameterized SQL query and return a pandas DataFrame."""
        conn = self.get_connection(db_name)
        try:
            return pd.read_sql_query(sql, conn, params=tuple(params))
        except Exception as exc:
            raise DatabaseConnectionError(
                f"DataFrame query failed on {db_name}: {exc} | SQL: {sql}"
            ) from exc

    def list_tables(self, db_name: str) -> list[str]:
        """Return table names in the given SQLite database."""
        rows = self.query_rows(
            db_name, "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        return [str(r["name"]) for r in rows]

    def close_all(self) -> None:
        """Close all cached database connections."""
        for conn in self._connections.values():
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._connections.clear()

    def __enter__(self) -> "DatabaseManager":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close_all()
