-- Research claims and the content calendar.

-- A claim is a guess until a source supports it. That is worked out from the
-- links below and never stored, so nobody can mark a guess as fact.
CREATE TABLE claims (
    id          INTEGER PRIMARY KEY,
    agent       TEXT NOT NULL REFERENCES agents(key),
    topic       TEXT NOT NULL,
    statement   TEXT NOT NULL,
    confidence  TEXT NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
    created_at  TEXT NOT NULL,
    UNIQUE (topic, statement)
);

CREATE TABLE claim_sources (
    id        INTEGER PRIMARY KEY,
    claim_id  INTEGER NOT NULL REFERENCES claims(id),
    url       TEXT NOT NULL CHECK (url LIKE 'https://%' OR url LIKE 'http://%'),
    title     TEXT NOT NULL CHECK (TRIM(title) <> ''),
    quote     TEXT NOT NULL CHECK (TRIM(quote) <> ''),   -- the words that support or contradict it
    supports  INTEGER NOT NULL CHECK (supports IN (0, 1)),
    read_on   TEXT NOT NULL,
    UNIQUE (claim_id, url, quote)
);

CREATE VIEW claims_with_status AS
SELECT c.*,
       COALESCE(SUM(s.supports = 1), 0) AS for_count,
       COALESCE(SUM(s.supports = 0), 0) AS against_count,
       CASE WHEN COALESCE(SUM(s.supports = 1), 0) = 0 THEN 'guess'
            WHEN SUM(s.supports = 0) > 0 THEN 'disputed'
            ELSE 'sourced' END AS status
FROM claims c LEFT JOIN claim_sources s ON s.claim_id = c.id
GROUP BY c.id;

-- The calendar. Publishing always goes through an action, whose status is the
-- truth about whether the item went out.
CREATE TABLE content_items (
    id           INTEGER PRIMARY KEY,
    agent        TEXT NOT NULL REFERENCES agents(key),
    channel      TEXT NOT NULL CHECK (channel IN ('linkedin', 'instagram', 'website')),
    planned_for  TEXT NOT NULL,
    title        TEXT NOT NULL,
    text         TEXT NOT NULL DEFAULT '',
    action_id    INTEGER REFERENCES actions(id),
    created_at   TEXT NOT NULL
);
CREATE INDEX content_by_date ON content_items(planned_for);
