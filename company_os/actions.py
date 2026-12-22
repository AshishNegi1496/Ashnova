"""Outward actions: propose, decide, carry out.

Agents propose. The owner decides. The dispatcher carries out what was approved,
exactly as approved. The database enforces the same rules (see 001_core.sql).
"""
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta

from . import activity, clock, control
from .connectors import NotSent, registry
from .db import transaction
from .owner import OwnerSession

# Everything that can leave the company. Anything else is refused.
KINDS = {
    "email.send": "Send an email",
    "linkedin.publish": "Publish on LinkedIn",
    "instagram.publish": "Publish on Instagram",
    "website.publish": "Publish on the website",
    "github.merge": "Merge to production",
    "account.connect": "Connect an account",
    "money.spend": "Spend money",
}
MAX_ATTEMPTS = 3
# An approval goes stale, so a post does not go out days late after a long pause.
APPROVAL_LASTS = timedelta(hours=72)


class Refused(Exception):
    pass


def content_hash(kind, target, payload_json, scheduled_for) -> str:
    return hashlib.sha256(json.dumps([kind, target, payload_json, scheduled_for]).encode()).hexdigest()


def get(conn: sqlite3.Connection, action_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
    if row is None:
        raise Refused(f"There is no action {action_id}.")
    return row


def _move(conn, action_id: int, status: str, **columns) -> None:
    columns |= {"status": status, "updated_at": clock.stamp(clock.now())}
    conn.execute(
        f"UPDATE actions SET {', '.join(f'{c} = ?' for c in columns)} WHERE id = ?",
        (*columns.values(), action_id),
    )


def propose(conn: sqlite3.Connection, *, agent: str, kind: str, title: str, target: str, payload: dict,
            reason: str, scheduled_for: datetime | None = None, dedupe_key: str | None = None,
            replaces_id: int | None = None, actor: str | None = None) -> int:
    """Put an action in front of the owner. The same dedupe_key is proposed once."""
    if kind not in KINDS:
        raise Refused(f"'{kind}' is not a known kind of action.")
    if not (title.strip() and target.strip() and reason.strip() and payload):
        raise Refused("An action needs a title, a target, content and a reason.")
    payload_json = json.dumps(payload, ensure_ascii=False)  # keeps the order the owner reads
    when = clock.stamp(scheduled_for) if scheduled_for else None
    moment = clock.stamp(clock.now())
    with transaction(conn):
        if dedupe_key:
            existing = conn.execute("SELECT id FROM actions WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
            if existing:
                return existing["id"]
        action_id = conn.execute(
            "INSERT INTO actions (agent, kind, title, target, payload, reason, scheduled_for, content_hash, "
            "dedupe_key, replaces_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (agent, kind, title.strip(), target.strip(), payload_json, reason.strip(), when,
             content_hash(kind, target.strip(), payload_json, when), dedupe_key, replaces_id, moment, moment),
        ).lastrowid
        activity.record(conn, actor or agent, "action.proposed", f"action:{action_id}",
                        f"{KINDS[kind]}: {title.strip()}")
    return action_id


def decide(conn: sqlite3.Connection, who: OwnerSession, action_id: int, approve: bool, seen_hash: str,
           note: str = "") -> None:
    """Record the owner's decision on exactly the content they were shown."""
    with transaction(conn):
        action = get(conn, action_id)
        if action["status"] != "waiting":
            raise Refused("This one has already been decided or changed.")
        if seen_hash != action["content_hash"]:
            raise Refused("The content is different from what you were shown. Open it again.")
        conn.execute(
            "INSERT INTO decisions (action_id, decision, content_hash, session_id, note, at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (action_id, "approve" if approve else "reject", seen_hash, who.id, note,
             clock.stamp(clock.now())),
        )
        status = "approved" if approve else "rejected"
        _move(conn, action_id, status)
        activity.record(conn, "owner", f"action.{status}", f"action:{action_id}",
                        f"{status.capitalize()}: {action['title']}", note=note, session=who.id)


def revise(conn: sqlite3.Connection, who: OwnerSession, action_id: int, payload: dict) -> int:
    """Replace a waiting action with an edited copy, which waits for approval itself."""
    with transaction(conn):
        old = get(conn, action_id)
        if old["status"] != "waiting":
            raise Refused("Only something still waiting can be edited.")
        _move(conn, action_id, "replaced")
        return propose(
            conn, agent=old["agent"], kind=old["kind"], title=old["title"], target=old["target"],
            payload=payload, reason=old["reason"], replaces_id=action_id, actor="owner",
            scheduled_for=clock.parse(old["scheduled_for"]) if old["scheduled_for"] else None)


def cancel(conn: sqlite3.Connection, who: OwnerSession, action_id: int) -> None:
    """Take back an approval, or drop an action, before it goes out."""
    with transaction(conn):
        action = get(conn, action_id)
        if action["status"] not in ("waiting", "approved", "needs_check"):
            raise Refused("It is too late to cancel this one.")
        _move(conn, action_id, "cancelled")
        activity.record(conn, "owner", "action.cancelled", f"action:{action_id}",
                        f"Cancelled: {action['title']}", session=who.id)


def settle_check(conn: sqlite3.Connection, who: OwnerSession, action_id: int, went_out: bool) -> None:
    """The owner looked and says whether an unclear action really went out."""
    with transaction(conn):
        action = get(conn, action_id)
        if action["status"] != "needs_check":
            raise Refused("This one does not need checking.")
        if went_out:
            _move(conn, action_id, "done")
        else:
            _move(conn, action_id, "approved", next_attempt_at=None)
        activity.record(conn, "owner", "action.checked", f"action:{action_id}",
                        f"Owner checked: {'it went out' if went_out else 'it did not go out, trying again'}",
                        session=who.id)


def recover(conn: sqlite3.Connection) -> int:
    """After a crash: an action caught mid-send may have gone out, so ask, never resend."""
    with transaction(conn):
        stuck = conn.execute("SELECT id, title FROM actions WHERE status = 'executing'").fetchall()
        for row in stuck:
            _move(conn, row["id"], "needs_check", result="The system stopped while this was going out.")
            activity.record(conn, "system", "action.unclear", f"action:{row['id']}",
                            f"May or may not have gone out: {row['title']}")
    return len(stuck)


def dispatch_due(conn: sqlite3.Connection) -> int:
    """Carry out every approved action that is due. Returns how many were tried."""
    tried = 0
    moment = clock.stamp(clock.now())
    due = conn.execute(
        "SELECT id FROM actions WHERE status = 'approved' AND COALESCE(scheduled_for, '') <= ? "
        "AND COALESCE(next_attempt_at, '') <= ? ORDER BY COALESCE(scheduled_for, created_at), id",
        (moment, moment),
    ).fetchall()
    for row in due:
        tried += _dispatch(conn, row["id"])
    return tried


def _dispatch(conn: sqlite3.Connection, action_id: int) -> bool:
    # Claim it. Pause, cancel and a second dispatcher all compete for this lock.
    with transaction(conn):
        action = get(conn, action_id)
        if action["status"] != "approved" or control.is_paused(conn, action["agent"]):
            return False
        subject, title = f"action:{action_id}", action["title"]
        approved_at = conn.execute(
            "SELECT at FROM decisions WHERE action_id = ? AND decision = 'approve'", (action_id,)
        ).fetchone()["at"]
        fresh_from = max(approved_at, action["scheduled_for"] or "")
        if clock.parse(fresh_from) + APPROVAL_LASTS < clock.now():
            _move(conn, action_id, "expired")
            activity.record(conn, "system", "action.expired", subject, f"Approval went stale: {title}")
            return False
        _move(conn, action_id, "executing", attempts=action["attempts"] + 1)
        activity.record(conn, "system", "action.started", subject, f"Sending: {title}")

    connector = registry.get(action["kind"])
    attempt = action["attempts"] + 1
    if connector is None:
        status, event, words = "rehearsed", "action.rehearsed", "Rehearsed, nothing was sent"
        result, retry_at = "No account is connected for this, so nothing was sent.", None
    else:
        try:
            result = connector(action["target"], json.loads(action["payload"]), f"company-os-{action_id}")
            status, event, words, retry_at = "done", "action.done", "Sent", None
        except NotSent as error:
            result = str(error)
            if attempt < MAX_ATTEMPTS:
                status, event, words = "approved", "action.retry", "Not sent, will try again"
                retry_at = clock.stamp(clock.now() + timedelta(minutes=5 * 4 ** (attempt - 1)))
            else:
                status, event, words, retry_at = "failed", "action.failed", "Failed", None
        except Exception as error:  # anything unclear may have gone out
            result = f"{type(error).__name__}: {error}"
            status, event, words, retry_at = "needs_check", "action.unclear", "May or may not have gone out", None
    with transaction(conn):
        _move(conn, action_id, status, result=result, next_attempt_at=retry_at)
        activity.record(conn, "system", event, subject, f"{words}: {title}", result=result)
    return True
