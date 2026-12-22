import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from web import config

_db_lock = threading.RLock()


def _now_local():
    return datetime.now().astimezone()


def _get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or config.DATABASE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    """Create database tables and seed default non-secret settings if missing."""
    with _db_lock:
        conn = _get_connection()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    source TEXT NOT NULL,
                    description TEXT NOT NULL,
                    ai_result TEXT,
                    image_path TEXT
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_date ON events(event_date);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_ts ON events(timestamp);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

            now_iso = _now_local().isoformat(timespec="seconds")
            for key, value in config.DEFAULT_SETTINGS.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (key, json.dumps(value), now_iso),
                )
            conn.commit()
        finally:
            conn.close()


def insert_event(
    event_type: str,
    description: str,
    source: str = "SYSTEM",
    ai_result: str | None = None,
    image_path: str | None = None,
) -> int:
    """Insert a security or system event into SQLite safely."""
    now = _now_local()
    ts_iso = now.isoformat(timespec="seconds")
    date_str = now.strftime("%Y-%m-%d")

    safe_image = None
    if image_path:
        # Store only the basename inside captures/ to prevent arbitrary path exposure
        safe_image = Path(image_path).name

    with _db_lock:
        conn = _get_connection()
        try:
            cur = conn.execute(
                """
                INSERT INTO events (timestamp, event_date, event_type, source, description, ai_result, image_path)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts_iso,
                    date_str,
                    event_type.strip().upper(),
                    source.strip().upper(),
                    description.strip(),
                    ai_result.strip().upper() if ai_result else None,
                    safe_image,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def get_events(
    date_from: str | None = None,
    date_to: str | None = None,
    event_type: str | None = None,
    search: str | None = None,
    page: int = 1,
    per_page: int = 20,
) -> dict:
    """Query paginated events with optional date, type, and search filters."""
    page = max(1, int(page))
    per_page = max(1, min(100, int(per_page)))
    offset = (page - 1) * per_page

    clauses = []
    params: list = []

    if date_from:
        clauses.append("event_date >= ?")
        params.append(date_from.strip())
    if date_to:
        clauses.append("event_date <= ?")
        params.append(date_to.strip())
    if event_type and event_type.upper() != "ALL":
        clauses.append("event_type = ?")
        params.append(event_type.strip().upper())
    if search:
        like_term = f"%{search.strip()}%"
        clauses.append(
            "(description LIKE ? OR event_type LIKE ? OR source LIKE ? OR COALESCE(ai_result, '') LIKE ?)"
        )
        params.extend([like_term, like_term, like_term, like_term])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with _db_lock:
        conn = _get_connection()
        try:
            total = conn.execute(
                f"SELECT COUNT(*) FROM events {where_sql}",
                params,
            ).fetchone()[0]

            rows = conn.execute(
                f"""
                SELECT id, timestamp, event_date, event_type, source, description, ai_result, image_path
                FROM events
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, per_page, offset],
            ).fetchall()

            items = [dict(row) for row in rows]
        finally:
            conn.close()

    total_pages = max(1, (total + per_page - 1) // per_page)
    return {
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
    }


def get_event_types() -> list[str]:
    with _db_lock:
        conn = _get_connection()
        try:
            rows = conn.execute(
                "SELECT DISTINCT event_type FROM events ORDER BY event_type ASC"
            ).fetchall()
            return [row[0] for row in rows]
        finally:
            conn.close()


def get_event_stats() -> dict:
    """Return real aggregated event metrics from SQLite."""
    today = _now_local().strftime("%Y-%m-%d")

    with _db_lock:
        conn = _get_connection()
        try:
            counts_rows = conn.execute(
                """
                SELECT event_type, COUNT(*) AS cnt
                FROM events
                GROUP BY event_type
                """
            ).fetchall()
            counts = {row["event_type"]: row["cnt"] for row in counts_rows}

            today_rows = conn.execute(
                """
                SELECT substr(timestamp, 12, 2) AS hour_str,
                       SUM(CASE WHEN event_type = 'PIR_MOTION' THEN 1 ELSE 0 END) AS motion_cnt,
                       SUM(CASE WHEN event_type = 'AI_PERSON' THEN 1 ELSE 0 END) AS person_cnt,
                       SUM(CASE WHEN event_type = 'ALARM_ON' THEN 1 ELSE 0 END) AS alarm_cnt
                FROM events
                WHERE event_date = ?
                GROUP BY hour_str
                ORDER BY hour_str ASC
                """,
                (today,),
            ).fetchall()
            hourly_map = {
                row["hour_str"]: {
                    "motion": row["motion_cnt"] or 0,
                    "person": row["person_cnt"] or 0,
                    "alarm": row["alarm_cnt"] or 0,
                }
                for row in today_rows
                if row["hour_str"] is not None
            }

            recent_rows = conn.execute(
                """
                SELECT id, timestamp, event_type, source, description, ai_result, image_path
                FROM events
                ORDER BY id DESC
                LIMIT 8
                """
            ).fetchall()
        finally:
            conn.close()

    hourly_series = []
    for hour in range(24):
        h_key = f"{hour:02d}"
        bucket = hourly_map.get(h_key, {"motion": 0, "person": 0, "alarm": 0})
        hourly_series.append(
            {
                "hour": f"{h_key}:00",
                "motion": bucket["motion"],
                "person": bucket["person"],
                "alarm": bucket["alarm"],
            }
        )

    return {
        "pir_motion_count": counts.get("PIR_MOTION", 0),
        "ai_person_count": counts.get("AI_PERSON", 0),
        "ai_no_person_count": counts.get("AI_NO_PERSON", 0),
        "alarm_count": counts.get("ALARM_ON", 0),
        "ai_error_count": counts.get("AI_ERROR", 0) + counts.get("AI_TIMEOUT", 0),
        "total_events": sum(counts.values()),
        "today_date": today,
        "hourly_series": hourly_series,
        "recent_events": [dict(r) for r in recent_rows],
    }


def clear_events() -> int:
    """Delete all event history rows after explicit user confirmation."""
    with _db_lock:
        conn = _get_connection()
        try:
            cur = conn.execute("DELETE FROM events")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()


def get_settings() -> dict:
    """Return all non-secret settings merged with defaults."""
    result = dict(config.DEFAULT_SETTINGS)
    with _db_lock:
        conn = _get_connection()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            for row in rows:
                key = row["key"]
                if key in result:
                    try:
                        result[key] = json.loads(row["value"])
                    except json.JSONDecodeError:
                        result[key] = row["value"]
        finally:
            conn.close()
    return result


def update_settings(new_values: dict) -> dict:
    """Persist validated non-secret settings."""
    now_iso = _now_local().isoformat(timespec="seconds")
    allowed_keys = set(config.DEFAULT_SETTINGS.keys())

    with _db_lock:
        conn = _get_connection()
        try:
            for key, val in new_values.items():
                if key in allowed_keys:
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value = excluded.value,
                            updated_at = excluded.updated_at
                        """,
                        (key, json.dumps(val), now_iso),
                    )
            conn.commit()
        finally:
            conn.close()
    return get_settings()
