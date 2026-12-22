from datetime import timedelta

import pytest

from company_os import actions, calendar, clock, research
from tests.test_actions import approve

SOURCE = {"url": "https://example.com/report", "title": "Report", "quote": "It takes four hours."}


def claim(conn, *sources, **changes):
    return research.add_claim(conn, **{"agent": "market_research", "topic": "Time", "statement": "It is slow",
                                       "confidence": "high", "sources": sources, **changes})


def status(conn):
    return conn.execute("SELECT status FROM claims_with_status").fetchone()[0]


def test_a_claim_is_a_guess_until_a_source_supports_it(conn):
    first = claim(conn)
    assert status(conn) == "guess"
    claim(conn, {**SOURCE, "url": "https://example.com/other", "supports": False})
    assert status(conn) == "guess"  # contradicted only, so still not supported
    assert claim(conn, SOURCE) == first
    assert status(conn) == "disputed"


def test_supported_claim_is_sourced(conn):
    claim(conn, SOURCE, SOURCE)
    assert status(conn) == "sourced"
    assert len(research.topics(conn)[0][1][0]["sources"]) == 1


@pytest.mark.parametrize("bad", [{"url": "javascript:alert(1)"}, {"quote": " "}, {"title": ""}])
def test_a_source_needs_a_link_a_title_and_a_quote(conn, bad):
    with pytest.raises(ValueError):
        claim(conn, {**SOURCE, **bad})
    assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0
    with pytest.raises(ValueError):
        claim(conn, {"url": "https://example.com"})


def item(conn, text="Hello"):
    return calendar.plan(conn, agent="content_strategist", channel="linkedin", title="Post", text=text,
                         planned_for=clock.now() + timedelta(days=1))


def submit(conn, item_id):
    return calendar.submit(conn, agent="linkedin_manager", item_id=item_id, target="Test page", reason="Planned")


def shown(conn):
    return calendar.upcoming(conn)[0]["status"]


def test_calendar_item_waits_for_approval_and_its_time(conn, who, time):
    item_id = item(conn, text="")
    assert shown(conn) == "idea"
    with pytest.raises(ValueError, match="no text"):
        submit(conn, item_id)
    calendar.write(conn, agent="content_strategist", item_id=item_id, text="Hello")
    assert shown(conn) == "draft"
    action_id = submit(conn, item_id)
    assert shown(conn) == "waiting"
    with pytest.raises(ValueError, match="already"):
        calendar.write(conn, agent="content_strategist", item_id=item_id, text="Changed later")
    approve(conn, who, action_id)
    assert actions.dispatch_due(conn) == 0
    time.forward(days=1)
    actions.dispatch_due(conn)
    assert shown(conn) == "rehearsed"


def test_calendar_follows_the_owners_edit(conn, who):
    action_id = submit(conn, item(conn))
    new = actions.revise(conn, who, action_id, {"text": "Better"})
    assert calendar.upcoming(conn)[0]["latest_action"] == new
    assert shown(conn) == "waiting"


def test_rejected_item_can_be_rewritten(conn, who):
    item_id = item(conn)
    action_id = submit(conn, item_id)
    actions.decide(conn, who, action_id, False, actions.get(conn, action_id)["content_hash"])
    calendar.write(conn, agent="content_strategist", item_id=item_id, text="Second try")
    assert submit(conn, item_id) != action_id


def test_upgrade_keeps_existing_data(tmp_path, time):
    from importlib import resources

    from company_os import db, org
    conn = db.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE migrations (name TEXT PRIMARY KEY)")
    conn.executescript((resources.files("company_os.migrations") / "001_core.sql").read_text(encoding="utf-8"))
    conn.execute("INSERT INTO migrations VALUES ('001_core.sql')")
    org.sync(conn)
    assert db.migrate(conn) == ["002_research_and_calendar.sql"]
    assert conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0] == len(org.AGENTS)
    conn.close()
