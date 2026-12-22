"""What agents can do. Handlers receive a Desk, never the database.

A handler is registered for a task kind. A kind with no handler is reported as
blocked with the reason, so an empty night never looks like a productive one.
"""
import json
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from . import actions, activity, calendar, clock, control, research

NEEDS = {
    "research.market": "a language model",
    "engineering.develop": "a language model and the code repository",
    "video.produce": "a language model and a video provider",
    "marketing.prepare": "a language model",
    "sales.research_leads": "a language model and the sales database",
    "sales.update_pipeline": "the sales database",
}


class Paused(Exception):
    """Raised inside a handler when the owner pauses. The task goes back in the queue."""


class Desk:
    """The only door between an agent and the company."""

    def __init__(self, conn: sqlite3.Connection, agent: str, run_id: int, deadline: datetime, backups: Path):
        self.__conn = conn
        self.agent = agent
        self.run_id = run_id
        self.deadline = deadline
        self.backups = backups

    def checkpoint(self) -> None:
        """Call between steps of long work, so that pause takes effect quickly."""
        if control.is_paused(self.__conn, self.agent):
            raise Paused

    def propose(self, **action) -> int:
        self.checkpoint()
        return actions.propose(self.__conn, agent=self.agent, **action)

    def claim(self, **claim) -> int:
        self.checkpoint()
        return research.add_claim(self.__conn, agent=self.agent, **claim)

    def plan_content(self, **item) -> int:
        self.checkpoint()
        return calendar.plan(self.__conn, agent=self.agent, **item)

    def write_content(self, item_id: int, text: str) -> None:
        self.checkpoint()
        calendar.write(self.__conn, agent=self.agent, item_id=item_id, text=text)

    def submit_content(self, item_id: int, target: str, reason: str) -> int:
        self.checkpoint()
        return calendar.submit(self.__conn, agent=self.agent, item_id=item_id, target=target, reason=reason)

    def spend(self, what: str, amount_paise: int) -> None:
        self.checkpoint()
        control.spend(self.__conn, self.agent, what, amount_paise)

    def note(self, summary: str, **detail) -> None:
        activity.record(self.__conn, self.agent, "agent.note", f"run:{self.run_id}", summary, **detail)


class SystemDesk(Desk):
    """Extra reach for the two built-in jobs that are plain code, not a model."""

    def __init__(self, conn, *args):
        super().__init__(conn, *args)
        self.conn = conn


handlers: dict[str, Callable[[Desk, dict], dict]] = {}
_system_kinds: set[str] = set()


def handles(kind: str, system: bool = False):
    def register(function):
        handlers[kind] = function
        if system:
            _system_kinds.add(kind)
        return function
    return register


def desk_for(kind: str, *args) -> Desk:
    return (SystemDesk if kind in _system_kinds else Desk)(*args)


@handles("engineering.selfcheck", system=True)
def selfcheck(desk: SystemDesk, _input: dict) -> dict:
    """Verify the database and the log, then take a backup and prove it opens."""
    if desk.conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        control.pause(desk.conn, "system", "The database failed its integrity check.")
        raise RuntimeError("database integrity check failed")
    broken = activity.first_broken_entry(desk.conn)
    if broken:
        control.pause(desk.conn, "system", f"The activity log was altered at entry {broken}.")
        raise RuntimeError(f"activity log altered at entry {broken}")
    desk.backups.mkdir(parents=True, exist_ok=True)
    path = desk.backups / f"company-{clock.now():%Y%m%d-%H%M%S}.db"
    copy = sqlite3.connect(path)
    try:
        desk.conn.backup(copy)
        entries = copy.execute("SELECT COUNT(*) FROM activity_log").fetchone()[0]
    finally:
        copy.close()
    for old in sorted(desk.backups.glob("company-*.db"))[:-14]:
        old.unlink()
    return {"summary": f"Database and log are intact. Backup taken with {entries} log entries.",
            "backup": path.name}


@handles("executive.review", system=True)
def review(desk: SystemDesk, _input: dict) -> dict:
    """Counts only. Judgement comes when a model is connected; nothing is invented here."""
    tasks = dict(desk.conn.execute(
        "SELECT status, COUNT(*) FROM tasks WHERE run_id = ? AND kind <> 'executive.review' GROUP BY status",
        (desk.run_id,)).fetchall())
    waiting = desk.conn.execute("SELECT COUNT(*) FROM actions WHERE status = 'waiting'").fetchone()[0]
    check = desk.conn.execute("SELECT COUNT(*) FROM actions WHERE status = 'needs_check'").fetchone()[0]
    parts = [f"{tasks.get('done', 0)} of {sum(tasks.values())} tasks finished"]
    if tasks.get("failed"):
        parts.append(f"{tasks['failed']} failed")
    if tasks.get("blocked"):
        parts.append(f"{tasks['blocked']} could not start")
    parts.append(f"{waiting} waiting for your approval")
    if check:
        parts.append(f"{check} to check by hand")
    return {"summary": ", ".join(parts) + ".", "tasks": tasks, "waiting": waiting}


def encode(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)
