"""Signal store: every signal Rex's bot forwards is also saved here, so other bots can read it."""
import os
import sqlite3
import threading
from datetime import datetime, timezone

DB_PATH = os.path.join(os.environ.get('DATA_DIR', '.'), 'signal_store.db')
_lock = threading.Lock()


def _connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS signals ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "source_id INTEGER, "
        "created_at TEXT NOT NULL, "
        "text TEXT NOT NULL, "
        "source_name TEXT)"
    )
    columns = [row[1] for row in conn.execute("PRAGMA table_info(signals)")]
    if "source_name" not in columns:  # a store made before group names were kept
        conn.execute("ALTER TABLE signals ADD COLUMN source_name TEXT")
        conn.commit()
    return conn


def save_signal(source_id, text, source_name=None):
    """Save one signal and return its store ID. source_name is the group it came from; the main source group
    leaves it empty, so the signals the store already has and the main group keep working as before."""
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO signals (source_id, created_at, text, source_name) VALUES (?, ?, ?, ?)",
                (source_id, datetime.now(timezone.utc).isoformat(), text, source_name),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def _rows(sql, params):
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    return [{"id": r[0], "source_id": r[1], "created_at": r[2], "text": r[3], "source_name": r[4]} for r in rows]


def list_since(after_id=0, limit=50):
    """Signals with an ID greater than after_id, oldest first."""
    return _rows(
        "SELECT id, source_id, created_at, text, source_name FROM signals WHERE id > ? ORDER BY id LIMIT ?",
        (after_id, limit),
    )


def latest(limit=20):
    """The newest signals, newest first."""
    return list(reversed(_rows(
        "SELECT id, source_id, created_at, text, source_name FROM signals ORDER BY id DESC LIMIT ?",
        (limit,),
    )))
