"""Ultra Lite's own SQLite database; independent of the shared QMPACK catalogue.

No game or connector I/O here. All writes are transactional and account-scoped.
"""
from contextlib import contextmanager
from pathlib import Path
import json
import sqlite3

SCHEMA_VERSION = 3

SCHEMA = (
    """CREATE TABLE app_state (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        active_account TEXT REFERENCES accounts(account_key),
        preferences TEXT,
        geometry TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE accounts (
        account_key TEXT PRIMARY KEY,
        region TEXT NOT NULL,
        username TEXT,
        created_at REAL NOT NULL,
        last_sync REAL NOT NULL
    )""",
    """CREATE TABLE account_sections (
        account_key TEXT NOT NULL REFERENCES accounts(account_key) ON DELETE CASCADE,
        section TEXT NOT NULL,
        payload TEXT NOT NULL,
        synced_at REAL NOT NULL,
        PRIMARY KEY (account_key, section)
    )""",
    """CREATE TABLE progression (
        account_key TEXT PRIMARY KEY REFERENCES accounts(account_key) ON DELETE CASCADE,
        target TEXT NOT NULL,
        route TEXT NOT NULL,
        recommendations TEXT NOT NULL
    )""",
    "INSERT INTO app_state(singleton) VALUES (1)",
)

# Separate from account state and future weight-dependent scoring caches.
REFERENCE_SCHEMA = (
    """CREATE TABLE reference_generation (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        identity TEXT NOT NULL,
        row_count INTEGER NOT NULL
    )""",
    """CREATE TABLE reference_cache (
        kind TEXT NOT NULL,
        item_key TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY(kind,item_key)
    )""",
)

# Weight-independent historical candidates and profile-specific rankings.
SCORING_SCHEMA = (
    "CREATE TABLE scoring_profiles (profile TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE suitability_candidates (identity TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    """CREATE TABLE suitability_scores (
        profile TEXT NOT NULL, mode TEXT NOT NULL, identity TEXT NOT NULL,
        payload TEXT NOT NULL, PRIMARY KEY(profile,mode))""",
)

def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def decode(value):
    return json.loads(value)


class Database:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "ultralite.sqlite3"
        with self.transaction() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
                if tables:
                    raise ValueError("Unrecognised database schema; existing data retained.")
                for statement in SCHEMA + REFERENCE_SCHEMA + SCORING_SCHEMA:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif version == 1:
                for statement in REFERENCE_SCHEMA + SCORING_SCHEMA:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif version == 2:
                for statement in SCORING_SCHEMA:conn.execute(statement)
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise ValueError("Unsupported local database version; existing data retained.")
            # Force a read of all required tables so a damaged/missing schema fails visibly.
            for table in ("accounts", "app_state", "account_sections", "progression", "reference_generation", "reference_cache", "scoring_profiles", "suitability_candidates", "suitability_scores"):
                conn.execute(f"SELECT * FROM {table} LIMIT 1").fetchall()

    @contextmanager
    def transaction(self, *, write=True):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def preferences(self):
        with self.transaction(write=False) as conn:
            row = conn.execute("SELECT preferences, geometry FROM app_state WHERE singleton=1").fetchone()
            if row is None:
                raise ValueError("Missing application state")
            return (None if row["preferences"] is None else decode(row["preferences"]), row["geometry"])

    def save_preferences(self, values, geometry):
        # Shared preferences and geometry are never attached to an account key.
        with self.transaction() as conn:
            conn.execute("UPDATE app_state SET preferences=?, geometry=? WHERE singleton=1",
                         (encode(values), geometry))
