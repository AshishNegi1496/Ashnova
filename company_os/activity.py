"""The activity log. Every change of state writes here, in the same transaction."""
import hashlib
import json
import sqlite3

from . import clock
from .db import transaction

_FIRST = "0" * 64
_FIELDS = ("at", "actor", "event", "subject", "summary", "detail", "prev_hash")


def _seal(row) -> str:
    return hashlib.sha256(json.dumps([row[f] for f in _FIELDS]).encode()).hexdigest()


def record(conn: sqlite3.Connection, actor: str, event: str, subject: str, summary: str, **detail):
    with transaction(conn):
        last = conn.execute("SELECT hash FROM activity_log ORDER BY id DESC LIMIT 1").fetchone()
        row = {
            "at": clock.stamp(clock.now()),
            "actor": actor,
            "event": event,
            "subject": subject,
            "summary": summary,
            "detail": json.dumps(detail, sort_keys=True, ensure_ascii=False),
            "prev_hash": last["hash"] if last else _FIRST,
        }
        conn.execute(
            f"INSERT INTO activity_log ({', '.join(_FIELDS)}, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*(row[f] for f in _FIELDS), _seal(row)),
        )


def first_broken_entry(conn: sqlite3.Connection) -> int | None:
    """The id of the first entry that was altered or whose predecessor is gone."""
    previous = _FIRST
    for row in conn.execute("SELECT * FROM activity_log ORDER BY id"):
        if row["prev_hash"] != previous or row["hash"] != _seal(row):
            return row["id"]
        previous = row["hash"]
    return None
