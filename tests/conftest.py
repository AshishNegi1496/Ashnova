from datetime import UTC, datetime, timedelta

import pytest

from company_os import clock, org, owner
from company_os.connectors import registry
from company_os.db import connect, migrate

PASSWORD = "a long test password"


class Clock:
    """A clock the test moves by hand."""

    def __init__(self):
        self.moment = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)  # 14:30 in Kolkata

    def __call__(self):
        return self.moment

    def forward(self, **delta):
        self.moment += timedelta(**delta)

    def kolkata(self, day, hour, minute=0):
        self.moment = datetime(2026, 12, day, hour, minute, tzinfo=clock.KOLKATA).astimezone(UTC)


@pytest.fixture
def time(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(clock, "now", fake)
    return fake


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "company.db"


@pytest.fixture
def conn(db_path, time):
    conn = connect(db_path)
    migrate(conn)
    org.sync(conn)
    yield conn
    conn.close()


@pytest.fixture
def who(conn):
    owner.set_password(conn, PASSWORD)
    return owner.session(conn, owner.sign_in(conn, PASSWORD))


@pytest.fixture
def sent():
    """A pretend email connection. Set sent.error to make it fail."""
    class Sent(list):
        error = None

    box = Sent()

    def send(target, payload, key):
        if box.error:
            raise box.error
        box.append((target, payload, key))
        return "receipt-1"

    registry["email.send"] = send
    yield box
    registry.clear()
