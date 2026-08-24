from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DB_PATH = Path(os.environ.get("JOBSEARCH_DB", DATA_DIR / "jobsearch.sqlite3"))


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [row_to_dict(row) or {} for row in rows]


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                ollama_base_url TEXT NOT NULL DEFAULT 'http://localhost:11434',
                ollama_model TEXT NOT NULL DEFAULT 'llama3.1',
                schedule_enabled INTEGER NOT NULL DEFAULT 0,
                schedule_hour INTEGER NOT NULL DEFAULT 8,
                schedule_minute INTEGER NOT NULL DEFAULT 0,
                auto_analyze INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            INSERT OR IGNORE INTO settings (
                id,
                ollama_base_url,
                ollama_model,
                schedule_enabled,
                schedule_hour,
                schedule_minute,
                auto_analyze,
                updated_at
            ) VALUES (
                1,
                'http://localhost:11434',
                'llama3.1',
                0,
                8,
                0,
                1,
                datetime('now')
            );

            CREATE TABLE IF NOT EXISTS resumes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                content_type TEXT NOT NULL,
                raw_bytes BLOB NOT NULL,
                extracted_text TEXT NOT NULL,
                parser_warnings TEXT NOT NULL DEFAULT '[]',
                uploaded_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS job_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                last_scraped_at TEXT,
                last_error TEXT
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER,
                source_name TEXT,
                title TEXT NOT NULL,
                company TEXT,
                location TEXT,
                url TEXT NOT NULL UNIQUE,
                description TEXT,
                scraped_at TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new',
                fit_score INTEGER,
                callback_likelihood INTEGER,
                priority TEXT,
                why_apply TEXT,
                resume_tips TEXT NOT NULL DEFAULT '[]',
                missing_keywords TEXT NOT NULL DEFAULT '[]',
                positioning TEXT,
                analysis_json TEXT,
                analysis_status TEXT NOT NULL DEFAULT 'pending',
                analysis_error TEXT,
                analyzed_at TEXT,
                relevance_score INTEGER,
                relevance_label TEXT,
                relevance_reason TEXT,
                relevance_json TEXT,
                FOREIGN KEY (source_id) REFERENCES job_sources(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
            CREATE INDEX IF NOT EXISTS idx_jobs_fit_score ON jobs(fit_score);
            CREATE INDEX IF NOT EXISTS idx_jobs_seen ON jobs(last_seen_at);
            CREATE INDEX IF NOT EXISTS idx_sources_enabled ON job_sources(enabled);

            CREATE TABLE IF NOT EXISTS interviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'in_progress',
                interviewer_brief TEXT,
                questions_json TEXT NOT NULL DEFAULT '[]',
                answers_json TEXT NOT NULL DEFAULT '{}',
                feedback_json TEXT,
                decision TEXT,
                overall_score INTEGER,
                summary TEXT,
                generation_status TEXT NOT NULL DEFAULT 'pending',
                generation_error TEXT,
                feedback_status TEXT NOT NULL DEFAULT 'pending',
                feedback_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_interviews_job_id ON interviews(job_id);
            CREATE INDEX IF NOT EXISTS idx_interviews_status ON interviews(status);

            CREATE TABLE IF NOT EXISTS market_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                context_note TEXT NOT NULL DEFAULT '',
                report_json TEXT NOT NULL,
                market_status TEXT NOT NULL DEFAULT 'pending',
                market_error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_market_reports_created ON market_reports(created_at);
            """
        )
        existing_job_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()
        }
        job_column_migrations = {
            "relevance_score": "ALTER TABLE jobs ADD COLUMN relevance_score INTEGER",
            "relevance_label": "ALTER TABLE jobs ADD COLUMN relevance_label TEXT",
            "relevance_reason": "ALTER TABLE jobs ADD COLUMN relevance_reason TEXT",
            "relevance_json": "ALTER TABLE jobs ADD COLUMN relevance_json TEXT",
        }
        for column, statement in job_column_migrations.items():
            if column not in existing_job_columns:
                conn.execute(statement)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_relevance_score ON jobs(relevance_score)")
