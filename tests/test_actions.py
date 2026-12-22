import sqlite3
from datetime import timedelta

import pytest

from company_os import actions, clock, control, owner
from company_os.connectors import NotSent


def draft(conn, **changes):
    return actions.propose(conn, **{
        "agent": "outreach_drafting", "kind": "email.send", "title": "Interview invitation",
        "target": "test@example.com", "payload": {"subject": "Hello", "body": "Hi"},
        "reason": "Fits the profile", **changes})


def approve(conn, who, action_id):
    actions.decide(conn, who, action_id, True, actions.get(conn, action_id)["content_hash"])


def status(conn, action_id):
    return actions.get(conn, action_id)["status"]


def test_nothing_goes_out_without_approval(conn, sent):
    action_id = draft(conn)
    assert actions.dispatch_due(conn) == 0
    assert (sent, status(conn, action_id)) == ([], "waiting")


def test_approved_action_goes_out_once(conn, who, sent):
    action_id = draft(conn)
    approve(conn, who, action_id)
    actions.dispatch_due(conn)
    actions.dispatch_due(conn)
    assert sent == [("test@example.com", {"subject": "Hello", "body": "Hi"}, f"company-os-{action_id}")]
    assert status(conn, action_id) == "done"


def test_without_a_connection_approval_is_only_a_rehearsal(conn, who):
    action_id = draft(conn)
    approve(conn, who, action_id)
    actions.dispatch_due(conn)
    assert status(conn, action_id) == "rehearsed"


def test_rejected_action_never_goes_out(conn, who, sent):
    action_id = draft(conn)
    actions.decide(conn, who, action_id, False, actions.get(conn, action_id)["content_hash"])
    actions.dispatch_due(conn)
    assert (sent, status(conn, action_id)) == ([], "rejected")
    with pytest.raises(actions.Refused):
        approve(conn, who, action_id)


@pytest.mark.parametrize("status_", ["approved", "executing", "done", "rehearsed"])
def test_database_refuses_to_skip_approval(conn, status_):
    action_id = draft(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE actions SET status = ? WHERE id = ?", (status_, action_id))


def test_database_refuses_changed_content(conn, who):
    action_id = draft(conn)
    approve(conn, who, action_id)
    for column in ("payload", "target", "content_hash", "scheduled_for", "kind"):
        with pytest.raises(sqlite3.IntegrityError, match="cannot be changed"):
            conn.execute(f"UPDATE actions SET {column} = 'x' WHERE id = ?", (action_id,))


def test_decision_needs_a_real_owner_session_and_matching_content(conn):
    action_id = draft(conn)
    good = actions.get(conn, action_id)["content_hash"]
    with pytest.raises(sqlite3.IntegrityError):
        actions.decide(conn, owner.OwnerSession(999, ""), action_id, True, good)
    with pytest.raises(actions.Refused, match="different"):
        actions.decide(conn, owner.OwnerSession(1, ""), action_id, True, "other")
    assert status(conn, action_id) == "waiting"


def test_edit_makes_a_new_version_that_needs_its_own_approval(conn, who, sent):
    old = draft(conn)
    new = actions.revise(conn, who, old, {"subject": "Hello", "body": "Better"})
    assert (status(conn, old), status(conn, new)) == ("replaced", "waiting")
    actions.dispatch_due(conn)
    assert sent == []
    approve(conn, who, new)
    actions.dispatch_due(conn)
    assert sent[0][1]["body"] == "Better"


def test_waits_for_its_scheduled_time(conn, who, sent, time):
    action_id = draft(conn, scheduled_for=clock.now() + timedelta(hours=2))
    approve(conn, who, action_id)
    actions.dispatch_due(conn)
    assert sent == []
    time.forward(hours=2)
    actions.dispatch_due(conn)
    assert len(sent) == 1


def test_pause_holds_approved_actions(conn, who, sent):
    action_id = draft(conn)
    approve(conn, who, action_id)
    control.pause(conn, "owner", "stop")
    actions.dispatch_due(conn)
    assert sent == []
    with pytest.raises(sqlite3.IntegrityError, match="paused"):
        conn.execute("UPDATE actions SET status = 'executing' WHERE id = ?", (action_id,))
    control.resume(conn, who)
    control.set_department_paused(conn, who, "sales", True)
    actions.dispatch_due(conn)
    assert sent == []
    control.set_department_paused(conn, who, "sales", False)
    actions.dispatch_due(conn)
    assert len(sent) == 1


def test_approval_goes_stale(conn, who, sent, time):
    action_id = draft(conn)
    approve(conn, who, action_id)
    time.forward(hours=73)
    actions.dispatch_due(conn)
    assert (sent, status(conn, action_id)) == ([], "expired")


def test_certain_failure_is_retried_then_gives_up(conn, who, sent, time):
    action_id = draft(conn)
    approve(conn, who, action_id)
    sent.error = NotSent("rate limited")
    actions.dispatch_due(conn)
    assert status(conn, action_id) == "approved"
    assert actions.dispatch_due(conn) == 0  # waits before the next try
    for _ in range(2):
        time.forward(hours=1)
        actions.dispatch_due(conn)
    assert (status(conn, action_id), actions.get(conn, action_id)["attempts"]) == ("failed", 3)


def test_unclear_failure_is_never_resent_by_itself(conn, who, sent, time):
    action_id = draft(conn)
    approve(conn, who, action_id)
    sent.error = TimeoutError("no answer")
    actions.dispatch_due(conn)
    sent.error = None
    time.forward(hours=1)
    actions.dispatch_due(conn)
    assert (sent, status(conn, action_id)) == ([], "needs_check")
    actions.settle_check(conn, who, action_id, went_out=False)
    actions.dispatch_due(conn)
    assert (len(sent), status(conn, action_id)) == (1, "done")


def test_crash_while_sending_asks_the_owner(conn, who, sent):
    action_id = draft(conn)
    approve(conn, who, action_id)
    conn.execute("UPDATE actions SET status = 'executing' WHERE id = ?", (action_id,))
    assert actions.recover(conn) == 1
    actions.dispatch_due(conn)
    assert (sent, status(conn, action_id)) == ([], "needs_check")


def test_taking_back_approval(conn, who, sent):
    action_id = draft(conn)
    approve(conn, who, action_id)
    actions.cancel(conn, who, action_id)
    actions.dispatch_due(conn)
    assert (sent, status(conn, action_id)) == ([], "cancelled")


def test_same_draft_is_proposed_once_and_unknown_kinds_are_refused(conn):
    assert draft(conn, dedupe_key="a") == draft(conn, dedupe_key="a")
    with pytest.raises(actions.Refused):
        draft(conn, kind="domain.buy_quietly")
    with pytest.raises(actions.Refused):
        draft(conn, reason=" ")
