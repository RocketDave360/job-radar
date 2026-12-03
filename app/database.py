import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "jobs.db"


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def column_names(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def init_db():
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS searches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                keywords TEXT NOT NULL,
                location TEXT DEFAULT '',
                radius_miles INTEGER DEFAULT 25,
                min_hourly REAL DEFAULT 0,
                remote_only INTEGER DEFAULT 0,
                part_time_only INTEGER DEFAULT 0,
                apprenticeships_only INTEGER DEFAULT 0,
                no_experience_only INTEGER DEFAULT 0,
                max_age_days INTEGER DEFAULT 14,
                age INTEGER DEFAULT 17,
                enabled INTEGER DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                title TEXT NOT NULL,
                company TEXT,
                location TEXT,
                salary TEXT,
                hourly_rate REAL,
                contract_type TEXT,
                remote INTEGER DEFAULT 0,
                posted_at TEXT,
                description TEXT,
                url TEXT NOT NULL,
                search_id INTEGER,
                age INTEGER DEFAULT 17,
                suitability_score INTEGER DEFAULT 0,
                suitable INTEGER DEFAULT 0,
                first_seen TEXT DEFAULT CURRENT_TIMESTAMP,
                last_seen TEXT DEFAULT CURRENT_TIMESTAMP,
                shortlisted INTEGER DEFAULT 0,
                applied INTEGER DEFAULT 0,
                hidden INTEGER DEFAULT 0,
                UNIQUE(source, external_id)
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_search
            ON jobs(search_id, suitability_score DESC);

            CREATE INDEX IF NOT EXISTS idx_jobs_suitable
            ON jobs(suitable, suitability_score DESC);
            """
        )

        if "min_hourly" not in column_names(conn, "searches"):
            conn.execute(
                "ALTER TABLE searches ADD COLUMN min_hourly REAL DEFAULT 0"
            )

        if "hourly_rate" not in column_names(conn, "jobs"):
            conn.execute("ALTER TABLE jobs ADD COLUMN hourly_rate REAL")