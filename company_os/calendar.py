"""The content calendar. An item is published only through the approval queue."""
import sqlite3
from datetime import datetime, timedelta

from . import actions, activity, clock
from .db import transaction

CHANNELS = {"linkedin": "LinkedIn", "instagram": "Instagram", "website": "Website"}
# An item whose action ended in one of these can be submitted again.
_ENDED = ("rejected", "cancelled", "expired", "failed", "rehearsed")


def plan(conn: sqlite3.Connection, *, agent: str, channel: str, planned_for: datetime, title: str,
         text: str = "") -> int:
    if channel not in CHANNELS:
        raise ValueError(f"'{channel}' is not a channel")
    if not title.strip():
        raise ValueError("an item needs a title")
    with transaction(conn):
        item_id = conn.execute(
            "INSERT INTO content_items (agent, channel, planned_for, title, text, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (agent, channel, clock.stamp(planned_for), title.strip(), text, clock.stamp(clock.now()))).lastrowid
        activity.record(conn, agent, "content.planned", f"content:{item_id}",
                        f"Planned for {CHANNELS[channel]}: {title.strip()}")
    return item_id


def write(conn: sqlite3.Connection, *, agent: str, item_id: int, text: str) -> None:
    """Change the draft. Once submitted, the text the owner sees is fixed."""
    with transaction(conn):
        item = _open_item(conn, item_id)
        conn.execute("UPDATE content_items SET text = ? WHERE id = ?", (text, item_id))
        activity.record(conn, agent, "content.written", f"content:{item_id}", f"Draft written: {item['title']}")


def submit(conn: sqlite3.Connection, *, agent: str, item_id: int, target: str, reason: str) -> int:
    """Send the draft to the owner for approval, for its planned time."""
    with transaction(conn):
        item = _open_item(conn, item_id)
        if not item["text"].strip():
            raise ValueError("this item has no text yet")
        action_id = actions.propose(
            conn, agent=agent, kind=f"{item['channel']}.publish", title=item["title"], target=target,
            payload={"text": item["text"]}, reason=reason, scheduled_for=clock.parse(item["planned_for"]))
        conn.execute("UPDATE content_items SET action_id = ? WHERE id = ?", (action_id, item_id))
    return action_id


def _open_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row:
    item = conn.execute("SELECT * FROM content_items WHERE id = ?", (item_id,)).fetchone()
    if item is None:
        raise ValueError(f"there is no calendar item {item_id}")
    if item["action_id"] and _latest(conn, item["action_id"])["status"] not in _ENDED:
        raise ValueError("this item is already with the owner or published")
    return item


def _latest(conn: sqlite3.Connection, action_id: int) -> sqlite3.Row:
    """Follow the owner's edits to the newest version."""
    while newer := conn.execute("SELECT id FROM actions WHERE replaces_id = ?", (action_id,)).fetchone():
        action_id = newer["id"]
    return actions.get(conn, action_id)


def upcoming(conn: sqlite3.Connection, days_back: int = 7) -> list[dict]:
    since = clock.stamp(clock.now() - timedelta(days=days_back))
    items = []
    for row in conn.execute("SELECT * FROM content_items WHERE planned_for >= ? ORDER BY planned_for, id", (since,)):
        action = _latest(conn, row["action_id"]) if row["action_id"] else None
        items.append({**dict(row), "channel_name": CHANNELS[row["channel"]],
                      "status": action["status"] if action else ("draft" if row["text"].strip() else "idea"),
                      "latest_action": action["id"] if action else None})
    return items
