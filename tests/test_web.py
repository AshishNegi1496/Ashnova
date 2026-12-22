import re

import pytest
from fastapi.testclient import TestClient

from company_os import actions, control, nightly, owner
from company_os.web import create_app
from tests.conftest import PASSWORD
from tests.test_actions import draft, status


@pytest.fixture
def anonymous(conn, db_path):
    owner.set_password(conn, PASSWORD)
    return TestClient(create_app(db_path), follow_redirects=False)


@pytest.fixture
def client(anonymous):
    assert anonymous.post("/sign-in", data={"password": PASSWORD}).status_code == 303
    return anonymous


def csrf(client):
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/").text)[1]


def test_every_page_needs_sign_in(anonymous, conn):
    action_id = draft(conn)
    for path in ("/", "/approvals", f"/approvals/{action_id}", "/team", "/activity", "/research", "/calendar"):
        assert anonymous.get(path).headers["location"] == "/sign-in"
    for path in (f"/approvals/{action_id}/decide", "/resume", "/pause", "/budget", "/team/sales"):
        assert anonymous.post(path, data={"decision": "approve", "seen": "x"}).headers["location"] == "/sign-in"
    assert anonymous.post("/sign-in", data={"password": "nope"}).status_code == 401
    assert status(conn, action_id) == "waiting"


def test_pages_open(client, conn):
    action_id = draft(conn)
    for path in ("/", "/approvals", f"/approvals/{action_id}", "/team", "/activity", "/research", "/calendar", "/style.css"):
        assert client.get(path).status_code == 200


def test_approve_from_the_page(client, conn):
    action_id = draft(conn)
    seen = actions.get(conn, action_id)["content_hash"]
    url = f"/approvals/{action_id}/decide"
    assert client.post(url, data={"decision": "approve", "seen": seen, "csrf": "wrong"}).status_code == 403
    assert client.post(url, data={"decision": "approve", "seen": "old", "csrf": csrf(client)}).status_code == 409
    assert status(conn, action_id) == "waiting"
    assert client.post(url, data={"decision": "approve", "seen": seen, "csrf": csrf(client)}).status_code == 303
    assert status(conn, action_id) == "approved"


def test_edit_from_the_page(client, conn):
    action_id = draft(conn, payload={"body": "one", "count": 3})
    answer = client.post(f"/approvals/{action_id}/edit",
                         data={"csrf": csrf(client), "field:body": "two\r\nlines", "field:other": "x"})
    new = int(answer.headers["location"].rsplit("/", 1)[1])
    assert actions.json.loads(actions.get(conn, new)["payload"]) == {"body": "two\nlines", "count": 3}


def test_pause_and_resume_from_the_page(client, conn):
    client.post("/pause", data={"csrf": csrf(client)})
    assert control.is_paused(conn)
    assert "Paused since" in client.get("/").text
    client.post("/resume", data={"csrf": csrf(client)})
    assert not control.is_paused(conn)


def test_agent_text_is_shown_as_text(client, conn):
    action_id = draft(conn, title="<script>x</script>", payload={"body": "<img src=x>"})
    page = client.get(f"/approvals/{action_id}").text
    assert "<script>" not in page and "<img" not in page


def test_finished_tasks_are_not_called_sent(client, conn, tmp_path):
    nightly.rehearse(conn, tmp_path / "backups")
    page = client.get("/").text
    assert '<span class="tag done">Finished</span>' in page and ">Sent<" not in page


def test_content_keeps_its_order(client, conn):
    page = client.get(f"/approvals/{draft(conn)}").text
    assert page.index("<h3>Subject") < page.index("<h3>Body")
