from datetime import date

import pytest

from company_os import activity, actions, clock, control, lock, nightly, work
from company_os.org import NIGHTLY_PLAN


@pytest.fixture
def backups(tmp_path):
    return tmp_path / "backups"


@pytest.fixture
def handler():
    """Register a temporary handler for the research task."""
    yield lambda function: work.handlers.__setitem__("research.market", function)
    work.handlers.pop("research.market", None)


def runs(conn):
    return [(r["night"], r["status"]) for r in conn.execute("SELECT * FROM runs ORDER BY id")]


def task(conn, kind="research.market"):
    return conn.execute("SELECT * FROM tasks WHERE kind = ? ORDER BY id DESC", (kind,)).fetchone()


def through_the_night(conn, time, backups, until_hour=4, day=23):
    end = clock.window(date(2026, 12, day - 1))[1]
    while clock.now() <= end:
        nightly.step(conn, backups)
        time.forward(minutes=5)


def test_window_is_ten_pm_to_four_am_in_kolkata(time):
    for day, hour, minute, night in [(22, 21, 59, None), (22, 22, 0, 22), (23, 0, 0, 22), (23, 3, 59, 22),
                                     (23, 4, 0, None)]:
        time.kolkata(day, hour, minute)
        assert clock.current_night(clock.now()) == (date(2026, 12, night) if night else None)


def test_nothing_runs_in_the_daytime(conn, backups):
    nightly.step(conn, backups)
    assert runs(conn) == []


def test_a_whole_night(conn, time, backups):
    time.kolkata(22, 22)
    through_the_night(conn, time, backups)
    assert runs(conn) == [("2026-12-22", "finished")]
    results = {t["kind"]: t["status"] for t in conn.execute("SELECT * FROM tasks")}
    assert len(results) == len(NIGHTLY_PLAN)
    assert results["engineering.selfcheck"] == results["executive.review"] == "done"
    assert results["research.market"] == "blocked"
    assert "1 of 7 tasks finished, 6 could not start" in task(conn, "executive.review")["note"]
    assert len(list(backups.glob("*.db"))) == 1
    assert activity.first_broken_entry(conn) is None


def test_tasks_wait_for_their_start_time(conn, time, backups):
    time.kolkata(22, 22)
    for _ in range(3):
        nightly.step(conn, backups)
    assert task(conn)["status"] == "blocked"
    assert task(conn, "engineering.selfcheck")["status"] == "queued"


def test_a_failing_task_does_not_stop_the_night(conn, time, backups, handler):
    def broken(desk, _input):
        raise ValueError("bad data")
    handler(broken)
    time.kolkata(22, 22)
    through_the_night(conn, time, backups)
    assert (task(conn)["status"], task(conn)["note"]) == ("failed", "ValueError: bad data")
    assert task(conn, "executive.review")["status"] == "done"


def test_pause_in_the_middle_of_a_task(conn, time, backups, who, handler):
    calls = []

    def slow(desk, _input):
        calls.append(1)
        if len(calls) == 1:
            control.pause(conn, "owner", "stop")
        desk.checkpoint()
        return {"summary": "finished"}
    handler(slow)
    time.kolkata(22, 22)
    nightly.step(conn, backups)
    assert task(conn)["status"] == "queued"
    nightly.step(conn, backups)
    assert len(calls) == 1
    control.resume(conn, who)
    nightly.step(conn, backups)
    assert task(conn)["status"] == "done"


def test_paused_all_night(conn, time, backups):
    control.pause(conn, "owner", "holiday")
    time.kolkata(22, 22)
    through_the_night(conn, time, backups)
    assert {t["status"] for t in conn.execute("SELECT status FROM tasks")} == {"skipped"}
    assert runs(conn) == [("2026-12-22", "finished")]


def test_task_of_a_dead_worker_is_retried_once_then_failed(conn, time):
    time.kolkata(22, 22)
    run_id = nightly.open_run(conn, date(2026, 12, 22))
    assert nightly._claim(conn, run_id)["kind"] == "research.market"
    assert nightly._claim(conn, run_id) is None  # still leased
    time.forward(minutes=31)
    assert nightly._claim(conn, run_id)["kind"] == "research.market"
    time.forward(minutes=31)
    nightly._claim(conn, run_id)
    assert task(conn)["status"] == "failed"


def test_missed_nights_are_reported(conn, time, backups):
    time.kolkata(22, 22)
    through_the_night(conn, time, backups)
    time.kolkata(24, 9)
    nightly.step(conn, backups)
    nightly.step(conn, backups)
    assert runs(conn) == [("2026-12-22", "finished"), ("2026-12-23", "missed")]


def test_agents_get_no_way_to_decide(conn, time, backups, handler):
    seen = {}

    def agent(desk, _input):
        seen["public"] = {n for n in dir(desk) if not n.startswith("_")}
        desk.propose(kind="email.send", title="t", target="x@example.com", payload={"body": "b"}, reason="r")
        return {"summary": "drafted one"}
    handler(agent)
    time.kolkata(22, 22)
    nightly.step(conn, backups)
    assert seen["public"] == {"agent", "backups", "checkpoint", "deadline", "note", "propose", "run_id", "spend",
                              "claim", "plan_content", "write_content", "submit_content"}
    assert conn.execute("SELECT status FROM actions").fetchone()[0] == "waiting"
    assert actions.dispatch_due(conn) == 0


def test_altered_log_pauses_the_company(conn, backups):
    activity.record(conn, "system", "x", "y", "z")
    conn.execute("DROP TRIGGER activity_no_update")
    conn.execute("UPDATE activity_log SET summary = 'changed'")
    nightly.rehearse(conn, backups)
    assert control.is_paused(conn)


def test_only_one_worker(tmp_path):
    with lock.hold(tmp_path / "w"):
        with pytest.raises(lock.AlreadyRunning):
            lock.hold(tmp_path / "w")
    lock.hold(tmp_path / "w").close()
