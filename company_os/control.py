"""Pause switch and spending limit.

Anything may pause the company. Only the owner may resume it.
"""
import sqlite3

from . import activity, clock
from .db import transaction
from .owner import OwnerSession


class OverBudget(Exception):
    pass


def state(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM control WHERE id = 1").fetchone()


def is_paused(conn: sqlite3.Connection, agent: str | None = None) -> bool:
    if state(conn)["paused"]:
        return True
    if agent is None:
        return False
    row = conn.execute(
        "SELECT d.paused FROM departments d JOIN agents a ON a.department = d.key WHERE a.key = ?", (agent,)
    ).fetchone()
    return bool(row and row["paused"])


def pause(conn: sqlite3.Connection, actor: str, reason: str) -> None:
    with transaction(conn):
        changed = conn.execute(
            "UPDATE control SET paused = 1, reason = ?, changed_by = ?, changed_at = ? WHERE paused = 0",
            (reason, actor, clock.stamp(clock.now())),
        ).rowcount
        if changed:
            activity.record(conn, actor, "company.paused", "company", "Company paused", reason=reason)


def resume(conn: sqlite3.Connection, who: OwnerSession) -> None:
    with transaction(conn):
        changed = conn.execute(
            "UPDATE control SET paused = 0, reason = '', changed_by = 'owner', changed_at = ? WHERE paused = 1",
            (clock.stamp(clock.now()),),
        ).rowcount
        if changed:
            activity.record(conn, "owner", "company.resumed", "company", "Company resumed", session=who.id)


def set_department_paused(conn: sqlite3.Connection, who: OwnerSession, key: str, paused: bool) -> None:
    with transaction(conn):
        row = conn.execute("SELECT name, paused FROM departments WHERE key = ?", (key,)).fetchone()
        if row is None:
            raise LookupError(key)
        if bool(row["paused"]) == paused:
            return
        conn.execute("UPDATE departments SET paused = ? WHERE key = ?", (int(paused), key))
        word = "paused" if paused else "resumed"
        activity.record(conn, "owner", f"department.{word}", f"department:{key}", f"{row['name']} {word}",
                        session=who.id)


def set_budget(conn: sqlite3.Connection, who: OwnerSession, rupees: int) -> None:
    if rupees < 0:
        raise ValueError("the limit cannot be negative")
    with transaction(conn):
        conn.execute("UPDATE budget SET monthly_limit_paise = ?", (rupees * 100,))
        activity.record(conn, "owner", "budget.set", "budget", f"Monthly spending limit set to ₹{rupees:,}",
                        session=who.id)


def spend(conn: sqlite3.Connection, agent: str, what: str, amount_paise: int) -> None:
    """Book a cost before paying it. Raises OverBudget if it would pass the limit."""
    moment = clock.now()
    with transaction(conn):
        try:
            conn.execute(
                "INSERT INTO spending (month, agent, what, amount_paise, at) VALUES (?, ?, ?, ?, ?)",
                (clock.month(moment), agent, what, amount_paise, clock.stamp(moment)),
            )
        except sqlite3.IntegrityError as error:
            if "spending limit" in str(error):
                raise OverBudget(str(error)) from error
            raise
        activity.record(conn, agent, "budget.spent", "budget", f"₹{amount_paise / 100:,.2f} for {what}")


def budget(conn: sqlite3.Connection) -> dict:
    limit = conn.execute("SELECT monthly_limit_paise FROM budget").fetchone()[0]
    spent = conn.execute(
        "SELECT COALESCE(SUM(amount_paise), 0) FROM spending WHERE month = ?", (clock.month(clock.now()),)
    ).fetchone()[0]
    return {"limit": limit / 100, "spent": spent / 100}
