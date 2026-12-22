import sqlite3

import pytest

from company_os import activity, cli, control, owner
from tests.conftest import PASSWORD


def test_log_cannot_be_changed(conn):
    activity.record(conn, "system", "x", "y", "z")
    for sql in ("UPDATE activity_log SET summary = 'other'", "DELETE FROM activity_log"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


def test_tampering_with_the_log_is_noticed(conn):
    for word in ("one", "two", "three"):
        activity.record(conn, "system", "x", "y", word)
    assert activity.first_broken_entry(conn) is None
    conn.execute("DROP TRIGGER activity_no_update")
    conn.execute("UPDATE activity_log SET summary = 'changed' WHERE summary = 'two'")
    broken = activity.first_broken_entry(conn)
    assert conn.execute("SELECT summary FROM activity_log WHERE id = ?", (broken,)).fetchone()[0] == "changed"


def test_nothing_can_be_spent_until_the_owner_sets_a_limit(conn, who):
    with pytest.raises(control.OverBudget):
        control.spend(conn, "cto", "model use", 1)
    control.set_budget(conn, who, 100)
    control.spend(conn, "cto", "model use", 9_999)
    with pytest.raises(control.OverBudget):
        control.spend(conn, "cto", "model use", 2)
    assert control.budget(conn) == {"limit": 100, "spent": 99.99}


def test_budget_resets_with_the_kolkata_month(conn, who, time):
    control.set_budget(conn, who, 1)
    control.spend(conn, "cto", "model use", 100)
    time.kolkata(31, 23, 59)
    with pytest.raises(control.OverBudget):
        control.spend(conn, "cto", "model use", 100)
    time.forward(minutes=1)
    control.spend(conn, "cto", "model use", 100)


def test_sign_in_locks_after_wrong_passwords(conn, time):
    owner.set_password(conn, PASSWORD)
    for _ in range(5):
        with pytest.raises(owner.SignInRefused, match="not right"):
            owner.sign_in(conn, "wrong")
    with pytest.raises(owner.SignInRefused, match="15 minutes"):
        owner.sign_in(conn, PASSWORD)
    time.forward(minutes=16)
    assert owner.sign_in(conn, PASSWORD)


def test_session_ends(conn, time):
    owner.set_password(conn, PASSWORD)
    token = owner.sign_in(conn, PASSWORD)
    time.forward(hours=13)
    assert owner.session(conn, token) is None
    token = owner.sign_in(conn, PASSWORD)
    owner.set_password(conn, PASSWORD + "2")
    assert owner.session(conn, token) is None


def test_set_password_asks_again_after_a_slip(conn, tmp_path, monkeypatch):
    typed = iter(["short", "simple1", "simple2", "simple1", "simple1"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: next(typed))
    monkeypatch.setenv("COMPANY_OS_DATA", str(tmp_path))
    assert cli.main(["set-password"]) == 0
    assert owner.sign_in(conn, "simple1")
