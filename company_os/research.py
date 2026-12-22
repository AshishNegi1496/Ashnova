"""Research claims. Without a supporting source, a claim is a guess and is shown as one."""
import sqlite3

from . import activity, clock
from .db import transaction


def add_claim(conn: sqlite3.Connection, *, agent: str, topic: str, statement: str, confidence: str = "low",
              sources: list[dict] = ()) -> int:
    """Record a claim. Adding the same claim again adds its new sources to it.

    Each source has url, title, quote, and optionally supports (True unless it contradicts the claim).
    """
    topic, statement = topic.strip(), statement.strip()
    if not topic or not statement:
        raise ValueError("a claim needs a topic and a statement")
    moment = clock.stamp(clock.now())
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO claims (agent, topic, statement, confidence, created_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (topic, statement) DO UPDATE SET confidence = excluded.confidence",
                (agent, topic, statement, confidence, moment))
            claim_id = conn.execute("SELECT id FROM claims WHERE topic = ? AND statement = ?",
                                    (topic, statement)).fetchone()["id"]
            for source in sources:
                conn.execute(
                    "INSERT INTO claim_sources (claim_id, url, title, quote, supports, read_on) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (claim_id, source["url"], source["title"], source["quote"],
                     int(source.get("supports", True)), moment))
            status = conn.execute("SELECT status FROM claims_with_status WHERE id = ?", (claim_id,)).fetchone()[0]
            activity.record(conn, agent, "claim.recorded", f"claim:{claim_id}",
                            f"Research, {status}: {statement}", confidence=confidence)
    except sqlite3.IntegrityError as error:
        raise ValueError(f"the claim was not accepted: {error}") from error
    except KeyError as error:
        raise ValueError(f"a source needs {error}") from error
    return claim_id


def topics(conn: sqlite3.Connection) -> list[tuple[str, list[dict]]]:
    """Every claim with its sources, grouped by topic."""
    sources: dict[int, list] = {}
    for row in conn.execute("SELECT * FROM claim_sources ORDER BY supports DESC, id"):
        sources.setdefault(row["claim_id"], []).append(row)
    grouped: dict[str, list] = {}
    for row in conn.execute("SELECT * FROM claims_with_status ORDER BY topic, id"):
        grouped.setdefault(row["topic"], []).append({**dict(row), "sources": sources.get(row["id"], [])})
    return list(grouped.items())
