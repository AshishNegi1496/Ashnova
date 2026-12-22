"""The nightly run, 22:00 to 04:00 Asia/Kolkata, and the worker that keeps it."""
import json
import sqlite3
import time
import traceback
from datetime import date, timedelta
from pathlib import Path

from . import actions, activity, clock, control, work
from .db import transaction
from .org import NIGHTLY_PLAN

LEASE = timedelta(minutes=30)
MAX_ATTEMPTS = 2


def open_run(conn: sqlite3.Connection, night: date, kind: str = "nightly") -> int:
    """Open the run for a night and queue its plan. Opening a night twice is harmless."""
    opens, closes = clock.window(night)
    moment = clock.now()
    if kind == "rehearsal":
        opens, closes = moment, moment + clock.WINDOW_LENGTH
    with transaction(conn):
        if kind == "nightly":
            row = conn.execute("SELECT id FROM runs WHERE night = ? AND kind = 'nightly'",
                               (night.isoformat(),)).fetchone()
            if row:
                return row["id"]
        run_id = conn.execute(
            "INSERT INTO runs (night, kind, status, opens_at, closes_at, started_at) "
            "VALUES (?, ?, 'running', ?, ?, ?)",
            (night.isoformat(), kind, clock.stamp(opens), clock.stamp(closes), clock.stamp(moment)),
        ).lastrowid
        for priority, (offset, agent, task_kind, title) in enumerate(NIGHTLY_PLAN):
            start = opens if kind == "rehearsal" else opens + offset
            conn.execute(
                "INSERT INTO tasks (run_id, agent, kind, title, priority, not_before) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, agent, task_kind, title, priority * 10, clock.stamp(start)))
        activity.record(conn, "system", "run.opened", f"run:{run_id}",
                        f"{'Nightly run' if kind == 'nightly' else 'Rehearsal'} started for {night}")
    return run_id


def _claim(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row | None:
    moment = clock.now()
    with transaction(conn):
        # A task whose worker died goes back in the queue, a limited number of times.
        for row in conn.execute("SELECT * FROM tasks WHERE run_id = ? AND status = 'running' AND lease_until < ?",
                                (run_id, clock.stamp(moment))).fetchall():
            status = "queued" if row["attempts"] < MAX_ATTEMPTS else "failed"
            conn.execute("UPDATE tasks SET status = ?, note = 'The worker stopped during this task.' WHERE id = ?",
                         (status, row["id"]))
            activity.record(conn, "system", "task.recovered", f"task:{row['id']}",
                            f"Worker stopped during: {row['title']}")
        if control.is_paused(conn):
            return None
        task = conn.execute(
            "SELECT t.* FROM tasks t JOIN agents a ON a.key = t.agent JOIN departments d ON d.key = a.department "
            "WHERE t.run_id = ? AND t.status = 'queued' AND t.not_before <= ? AND d.paused = 0 "
            "ORDER BY t.priority, t.id LIMIT 1", (run_id, clock.stamp(moment))).fetchone()
        if task is None:
            return None
        conn.execute("UPDATE tasks SET status = 'running', attempts = attempts + 1, lease_until = ? WHERE id = ?",
                     (clock.stamp(moment + LEASE), task["id"]))
    return task


def _finish(conn, task, status: str, summary: str, note: str = "", result: dict | None = None) -> None:
    with transaction(conn):
        conn.execute("UPDATE tasks SET status = ?, note = ?, result = ?, lease_until = NULL WHERE id = ?",
                     (status, note, work.encode(result) if result else None, task["id"]))
        activity.record(conn, task["agent"], f"task.{status}", f"task:{task['id']}", summary)


def _do(conn: sqlite3.Connection, task: sqlite3.Row, closes_at: str, backups: Path) -> None:
    handler = work.handlers.get(task["kind"])
    if handler is None:
        note = f"Needs {work.NEEDS.get(task['kind'], 'a handler')}, which is not connected yet."
        _finish(conn, task, "blocked", f"Could not start: {task['title']}", note)
        return
    desk = work.desk_for(task["kind"], conn, task["agent"], task["run_id"], clock.parse(closes_at), backups)
    try:
        result = handler(desk, json.loads(task["input"]))
    except work.Paused:
        with transaction(conn):
            conn.execute("UPDATE tasks SET status = 'queued', attempts = attempts - 1, lease_until = NULL "
                         "WHERE id = ?", (task["id"],))
            activity.record(conn, "system", "task.paused", f"task:{task['id']}", f"Paused: {task['title']}")
    except Exception as error:
        traceback.print_exc()
        _finish(conn, task, "failed", f"Failed: {task['title']}", f"{type(error).__name__}: {error}")
    else:
        _finish(conn, task, "done", f"Finished: {task['title']}", result.get("summary", ""), result)


def close_run(conn: sqlite3.Connection, run_id: int) -> None:
    """Write the morning report. Always happens, whatever went wrong in the night."""
    with transaction(conn):
        reason = "The company was paused." if control.is_paused(conn) else "The night ended first."
        conn.execute("UPDATE tasks SET status = 'skipped', note = ? WHERE run_id = ? AND status = 'queued'",
                     (reason, run_id))
        conn.execute("UPDATE tasks SET status = 'failed', note = 'Still running when the night ended.' "
                     "WHERE run_id = ? AND status = 'running'", (run_id,))
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM tasks WHERE run_id = ? GROUP BY status",
                                   (run_id,)).fetchall())
        waiting = conn.execute("SELECT COUNT(*) FROM actions WHERE status = 'waiting'").fetchone()[0]
        conn.execute("UPDATE runs SET status = 'finished', ended_at = ?, report = ? WHERE id = ?",
                     (clock.stamp(clock.now()), json.dumps({"tasks": counts, "waiting": waiting}), run_id))
        activity.record(conn, "system", "run.closed", f"run:{run_id}",
                        f"Run finished: {counts.get('done', 0)} of {sum(counts.values())} tasks done", tasks=counts)


def tick(conn: sqlite3.Connection, run_id: int, backups: Path) -> bool:
    """Do one task if one is ready. Close the run when it is over. True while it is open."""
    run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run["status"] != "running":
        return False
    if clock.stamp(clock.now()) >= run["closes_at"]:
        close_run(conn, run_id)
        return False
    task = _claim(conn, run_id)
    if task:
        _do(conn, task, run["closes_at"], backups)
    open_tasks = conn.execute("SELECT COUNT(*) FROM tasks WHERE run_id = ? AND status IN ('queued', 'running')",
                              (run_id,)).fetchone()[0]
    if open_tasks == 0:
        close_run(conn, run_id)
        return False
    return True


def rehearse(conn: sqlite3.Connection, backups: Path) -> int:
    """Run the whole night's plan now, without waiting for each start time."""
    if control.is_paused(conn):
        raise RuntimeError("The company is paused. Resume it first.")
    run_id = open_run(conn, clock.now().astimezone(clock.KOLKATA).date(), "rehearsal")
    while tick(conn, run_id, backups):
        ready = conn.execute(
            "SELECT COUNT(*) FROM tasks t JOIN agents a ON a.key = t.agent JOIN departments d "
            "ON d.key = a.department WHERE t.run_id = ? AND t.status = 'queued' AND d.paused = 0",
            (run_id,)).fetchone()[0]
        if control.is_paused(conn) or not ready:
            close_run(conn, run_id)
            break
    return run_id


def _tidy_past_nights(conn: sqlite3.Connection) -> None:
    """Close a run left open by a crash, and record last night if the worker was off."""
    moment = clock.now()
    for row in conn.execute("SELECT id FROM runs WHERE status = 'running' AND closes_at <= ?",
                            (clock.stamp(moment),)).fetchall():
        close_run(conn, row["id"])
    last_night = (moment.astimezone(clock.KOLKATA) - timedelta(days=1)).date()
    opens, closes = clock.window(last_night)
    if closes > moment:
        return
    with transaction(conn):
        known = conn.execute("SELECT 1 FROM runs WHERE night = ? AND kind = 'nightly'",
                             (last_night.isoformat(),)).fetchone()
        ran_before = conn.execute("SELECT 1 FROM runs WHERE kind = 'nightly' AND night < ?",
                                  (last_night.isoformat(),)).fetchone()
        if known or not ran_before:
            return
        run_id = conn.execute(
            "INSERT INTO runs (night, kind, status, opens_at, closes_at) VALUES (?, 'nightly', 'missed', ?, ?)",
            (last_night.isoformat(), clock.stamp(opens), clock.stamp(closes))).lastrowid
        activity.record(conn, "system", "run.missed", f"run:{run_id}",
                        f"No run on {last_night}: the worker was not running")


def step(conn: sqlite3.Connection, backups: Path) -> None:
    """One heartbeat: send what is due, then move tonight's run along."""
    conn.execute("UPDATE control SET worker_seen_at = ?", (clock.stamp(clock.now()),))
    actions.dispatch_due(conn)
    _tidy_past_nights(conn)
    night = clock.current_night(clock.now())
    if night:
        tick(conn, open_run(conn, night), backups)


def run_forever(conn: sqlite3.Connection, backups: Path, every_seconds: int = 20) -> None:
    actions.recover(conn)
    activity.record(conn, "system", "worker.started", "worker", "Worker started")
    while True:
        try:
            step(conn, backups)
        except sqlite3.OperationalError:
            traceback.print_exc()  # for example the disk is full or the file is busy; try again
        time.sleep(every_seconds)
