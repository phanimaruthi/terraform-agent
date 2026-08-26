"""
utils/doc_store.py — SQLite Document Cache for Terraform Registry Data
=======================================================================
Stores provider versions and resource schemas locally so the pipeline
never fetches the same data twice within the cache TTL (default 7 days).

Schema overview:
  provider_versions  — latest version string per provider namespace/type
  resource_schemas   — per-resource required/optional args + nested blocks
  fetch_log          — records every refresh for auditing
"""

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_DEFAULT_DB_PATH = Path(__file__).parent.parent / ".registry_cache" / "doc_store.db"
_CACHE_TTL_DAYS = 7


def _utcnow() -> datetime:
    """Returns current UTC time as a timezone-naive datetime for SQLite storage.
    Avoids datetime.fromisoformat() incompatibility with offset-aware strings on Python 3.10.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class DocStore:
    """Thread-safe SQLite-backed store for Terraform Registry metadata."""

    def __init__(
        self,
        db_path: Path = _DEFAULT_DB_PATH,
        cache_ttl_days: int = _CACHE_TTL_DAYS,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl = timedelta(days=cache_ttl_days)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._bootstrap()
        log.debug("DocStore initialised at %s (TTL=%d days)", self.db_path, cache_ttl_days)

    # ─── Bootstrap ───────────────────────────────────────────────────────────

    def _bootstrap(self) -> None:
        """Create tables if they don't exist."""
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS provider_versions (
                provider    TEXT PRIMARY KEY,
                latest      TEXT    NOT NULL,
                checked_at  TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS resource_schemas (
                resource_type    TEXT PRIMARY KEY,
                provider         TEXT    NOT NULL,
                provider_version TEXT    NOT NULL,
                required_args    TEXT    NOT NULL DEFAULT '[]',
                optional_args    TEXT    NOT NULL DEFAULT '[]',
                block_types      TEXT    NOT NULL DEFAULT '{}',
                deprecation_note TEXT    DEFAULT NULL,
                fetched_at       TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fetch_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                event       TEXT    NOT NULL,
                detail      TEXT,
                logged_at   TEXT    NOT NULL
            );
        """)
        self._conn.commit()

    # ─── Provider version API ─────────────────────────────────────────────────

    def get_provider_version(self, provider: str) -> str | None:
        """
        Returns the cached latest version for *provider* (e.g. 'hashicorp/azurerm'),
        or None if not cached / stale.
        """
        row = self._conn.execute(
            "SELECT latest, checked_at FROM provider_versions WHERE provider = ?",
            (provider,),
        ).fetchone()
        if row is None:
            return None
        checked_at = datetime.fromisoformat(row["checked_at"])
        if _utcnow() - checked_at > self.ttl:
            log.debug("Provider version cache stale for %s", provider)
            return None
        return row["latest"]

    def save_provider_version(self, provider: str, version: str) -> None:
        """Upsert the latest version for a provider."""
        now = _utcnow().isoformat()
        self._conn.execute(
            """
            INSERT INTO provider_versions (provider, latest, checked_at)
            VALUES (?, ?, ?)
            ON CONFLICT(provider) DO UPDATE SET latest=excluded.latest, checked_at=excluded.checked_at
            """,
            (provider, version, now),
        )
        self._conn.commit()
        log.debug("Saved provider version: %s = %s", provider, version)

    # ─── Resource schema API ──────────────────────────────────────────────────

    def get_schema(self, resource_type: str) -> dict[str, Any] | None:
        """
        Returns the cached schema dict for *resource_type*, or None if stale/missing.
        """
        row = self._conn.execute(
            "SELECT * FROM resource_schemas WHERE resource_type = ?",
            (resource_type,),
        ).fetchone()
        if row is None:
            return None
        fetched_at = datetime.fromisoformat(row["fetched_at"])
        if _utcnow() - fetched_at > self.ttl:
            log.debug("Schema cache stale for %s", resource_type)
            return None
        return {
            "resource_type":    row["resource_type"],
            "provider":         row["provider"],
            "provider_version": row["provider_version"],
            "required_args":    json.loads(row["required_args"]),
            "optional_args":    json.loads(row["optional_args"]),
            "block_types":      json.loads(row["block_types"]),
            "deprecation_note": row["deprecation_note"],
        }

    def save_schema(
        self,
        resource_type: str,
        provider: str,
        provider_version: str,
        required_args: list[str],
        optional_args: list[str],
        block_types: dict[str, Any],
        deprecation_note: str | None = None,
    ) -> None:
        """Upsert a resource schema."""
        now = _utcnow().isoformat()
        self._conn.execute(
            """
            INSERT INTO resource_schemas
              (resource_type, provider, provider_version, required_args,
               optional_args, block_types, deprecation_note, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(resource_type) DO UPDATE SET
              provider=excluded.provider,
              provider_version=excluded.provider_version,
              required_args=excluded.required_args,
              optional_args=excluded.optional_args,
              block_types=excluded.block_types,
              deprecation_note=excluded.deprecation_note,
              fetched_at=excluded.fetched_at
            """,
            (
                resource_type,
                provider,
                provider_version,
                json.dumps(required_args),
                json.dumps(optional_args),
                json.dumps(block_types),
                deprecation_note,
                now,
            ),
        )
        self._conn.commit()
        log.debug("Saved schema for %s (v%s)", resource_type, provider_version)

    def get_missing_types(self, resource_types: list[str]) -> list[str]:
        """Returns resource types that are NOT in the cache (or are stale)."""
        missing = []
        for rt in resource_types:
            if self.get_schema(rt) is None:
                missing.append(rt)
        return missing

    def bulk_get_schemas(self, resource_types: list[str]) -> dict[str, dict[str, Any]]:
        """Returns a dict of {resource_type: schema} for all cached types."""
        result = {}
        for rt in resource_types:
            schema = self.get_schema(rt)
            if schema:
                result[rt] = schema
        return result

    # ─── Logging ─────────────────────────────────────────────────────────────

    def log_event(self, event: str, detail: str = "") -> None:
        self._conn.execute(
            "INSERT INTO fetch_log (event, detail, logged_at) VALUES (?, ?, ?)",
            (event, detail, _utcnow().isoformat()),
        )
        self._conn.commit()

    # ─── Maintenance ─────────────────────────────────────────────────────────

    def purge_stale(self) -> int:
        """Delete all stale entries. Returns count of deleted rows."""
        cutoff = (_utcnow() - self.ttl).isoformat()
        cur = self._conn.execute(
            "DELETE FROM resource_schemas WHERE fetched_at < ?", (cutoff,)
        )
        self._conn.commit()
        log.info("Purged %d stale schema entries", cur.rowcount)
        return cur.rowcount

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
