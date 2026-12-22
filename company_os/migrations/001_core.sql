-- Core of the company operating system.
-- The rules that must never be broken live here as triggers, so a bug in the
-- Python code cannot send something the owner did not approve.
-- All times are UTC text, 'YYYY-MM-DDTHH:MM:SSZ', which sorts correctly.

-- People and structure -------------------------------------------------------

CREATE TABLE departments (
    key     TEXT PRIMARY KEY,
    name    TEXT NOT NULL,
    paused  INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1))
);

CREATE TABLE agents (
    key         TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    department  TEXT NOT NULL REFERENCES departments(key),
    reports_to  TEXT REFERENCES agents(key),      -- NULL means the owner
    charter     TEXT NOT NULL,
    stage       INTEGER NOT NULL                  -- roadmap stage it starts work in
);

-- Owner access ---------------------------------------------------------------

CREATE TABLE owner_account (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    password_hash  TEXT NOT NULL
);

CREATE TABLE owner_sessions (
    id          INTEGER PRIMARY KEY,
    token_hash  TEXT NOT NULL UNIQUE,
    csrf        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    ended_at    TEXT
);

CREATE TABLE login_failures (
    at  TEXT NOT NULL
);

-- Pause switch ---------------------------------------------------------------

CREATE TABLE control (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    paused      INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    reason      TEXT NOT NULL DEFAULT '',
    changed_by  TEXT NOT NULL DEFAULT 'system',
    changed_at  TEXT NOT NULL,
    worker_seen_at  TEXT                       -- last heartbeat of the worker
);

-- Activity log: append only, each row sealed with the hash of the one before --

CREATE TABLE activity_log (
    id         INTEGER PRIMARY KEY,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,          -- 'owner', 'system' or an agent key
    event      TEXT NOT NULL,          -- for example 'action.approved'
    subject    TEXT NOT NULL,          -- for example 'action:12'
    summary    TEXT NOT NULL,
    detail     TEXT NOT NULL,          -- JSON
    prev_hash  TEXT NOT NULL,
    hash       TEXT NOT NULL
);
CREATE INDEX activity_subject ON activity_log(subject);

CREATE TRIGGER activity_no_update BEFORE UPDATE ON activity_log
BEGIN SELECT RAISE(ABORT, 'the activity log cannot be changed'); END;
CREATE TRIGGER activity_no_delete BEFORE DELETE ON activity_log
BEGIN SELECT RAISE(ABORT, 'the activity log cannot be deleted'); END;

-- Nightly runs and their tasks -----------------------------------------------

CREATE TABLE runs (
    id          INTEGER PRIMARY KEY,
    night       TEXT NOT NULL,         -- the Kolkata date the window opens on
    kind        TEXT NOT NULL CHECK (kind IN ('nightly', 'rehearsal')),
    status      TEXT NOT NULL CHECK (status IN ('running', 'finished', 'missed')),
    opens_at    TEXT NOT NULL,
    closes_at   TEXT NOT NULL,
    started_at  TEXT,
    ended_at    TEXT,
    report      TEXT                   -- JSON, written when the run closes
);
CREATE UNIQUE INDEX one_run_per_night ON runs(night) WHERE kind = 'nightly';

CREATE TABLE tasks (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER NOT NULL REFERENCES runs(id),
    agent        TEXT NOT NULL REFERENCES agents(key),
    kind         TEXT NOT NULL,
    title        TEXT NOT NULL,
    input        TEXT NOT NULL DEFAULT '{}',
    priority     INTEGER NOT NULL DEFAULT 50,     -- lower runs first
    not_before   TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'running', 'done', 'failed', 'blocked', 'skipped')),
    attempts     INTEGER NOT NULL DEFAULT 0,
    lease_until  TEXT,
    result       TEXT,
    note         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX tasks_queue ON tasks(run_id, status, not_before, priority);

CREATE TRIGGER task_respects_pause BEFORE UPDATE OF status ON tasks
WHEN NEW.status = 'running' AND (
    (SELECT paused FROM control WHERE id = 1) = 1
    OR (SELECT d.paused FROM departments d JOIN agents a ON a.department = d.key
        WHERE a.key = NEW.agent) = 1)
BEGIN SELECT RAISE(ABORT, 'paused: no task may start'); END;

-- Outward actions and the owner's decisions ----------------------------------
-- An action is anything that leaves the company: an email, a post, a merge to
-- production, a purchase. Its content is frozen when proposed. A change makes a
-- new action that needs its own approval.

CREATE TABLE actions (
    id               INTEGER PRIMARY KEY,
    agent            TEXT NOT NULL REFERENCES agents(key),
    kind             TEXT NOT NULL,
    title            TEXT NOT NULL,
    target           TEXT NOT NULL,
    payload          TEXT NOT NULL,               -- JSON
    reason           TEXT NOT NULL,
    scheduled_for    TEXT,
    content_hash     TEXT NOT NULL,
    dedupe_key       TEXT UNIQUE,
    replaces_id      INTEGER REFERENCES actions(id),
    status           TEXT NOT NULL DEFAULT 'waiting'
                     CHECK (status IN ('waiting', 'approved', 'rejected', 'replaced', 'cancelled',
                                       'expired', 'executing', 'rehearsed', 'done', 'failed',
                                       'needs_check')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_at  TEXT,
    result           TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX actions_status ON actions(status);

CREATE TABLE decisions (
    id            INTEGER PRIMARY KEY,
    action_id     INTEGER NOT NULL REFERENCES actions(id),
    decision      TEXT NOT NULL CHECK (decision IN ('approve', 'reject')),
    content_hash  TEXT NOT NULL,
    session_id    INTEGER NOT NULL REFERENCES owner_sessions(id),
    note          TEXT NOT NULL DEFAULT '',
    at            TEXT NOT NULL
);
CREATE UNIQUE INDEX one_decision_per_action ON decisions(action_id);

CREATE TRIGGER decisions_no_update BEFORE UPDATE ON decisions
BEGIN SELECT RAISE(ABORT, 'a decision cannot be changed'); END;
CREATE TRIGGER decisions_no_delete BEFORE DELETE ON decisions
BEGIN SELECT RAISE(ABORT, 'a decision cannot be deleted'); END;
CREATE TRIGGER decision_matches_content BEFORE INSERT ON decisions
WHEN NEW.content_hash IS NOT (SELECT content_hash FROM actions WHERE id = NEW.action_id)
BEGIN SELECT RAISE(ABORT, 'the decision is for different content'); END;

CREATE TRIGGER action_starts_waiting BEFORE INSERT ON actions
WHEN NEW.status <> 'waiting'
BEGIN SELECT RAISE(ABORT, 'a new action must wait for approval'); END;
CREATE TRIGGER action_no_delete BEFORE DELETE ON actions
BEGIN SELECT RAISE(ABORT, 'an action cannot be deleted'); END;
CREATE TRIGGER action_content_frozen
BEFORE UPDATE OF id, agent, kind, title, target, payload, reason, scheduled_for, content_hash ON actions
BEGIN SELECT RAISE(ABORT, 'the content of an action cannot be changed'); END;

CREATE TRIGGER action_needs_approval BEFORE UPDATE OF status ON actions
WHEN NEW.status IN ('approved', 'executing', 'rehearsed', 'done') AND NOT EXISTS (
    SELECT 1 FROM decisions d
    WHERE d.action_id = OLD.id AND d.decision = 'approve' AND d.content_hash = OLD.content_hash)
BEGIN SELECT RAISE(ABORT, 'the owner has not approved this action'); END;

CREATE TRIGGER action_legal_moves BEFORE UPDATE OF status ON actions
WHEN NOT (
       (OLD.status = 'waiting'     AND NEW.status IN ('approved', 'rejected', 'replaced', 'cancelled'))
    OR (OLD.status = 'approved'    AND NEW.status IN ('executing', 'cancelled', 'expired'))
    OR (OLD.status = 'executing'   AND NEW.status IN ('rehearsed', 'done', 'failed', 'needs_check', 'approved'))
    OR (OLD.status = 'needs_check' AND NEW.status IN ('done', 'approved', 'cancelled')))
BEGIN SELECT RAISE(ABORT, 'that change of status is not allowed'); END;

CREATE TRIGGER action_respects_pause BEFORE UPDATE OF status ON actions
WHEN NEW.status = 'executing' AND (
    (SELECT paused FROM control WHERE id = 1) = 1
    OR (SELECT d.paused FROM departments d JOIN agents a ON a.department = d.key
        WHERE a.key = OLD.agent) = 1)
BEGIN SELECT RAISE(ABORT, 'paused: nothing may go out'); END;

-- Money ----------------------------------------------------------------------
-- The limit starts at zero, so nothing that costs money can run until the owner
-- sets one. Amounts are in paise to avoid rounding.

CREATE TABLE budget (
    id                   INTEGER PRIMARY KEY CHECK (id = 1),
    monthly_limit_paise  INTEGER NOT NULL DEFAULT 0 CHECK (monthly_limit_paise >= 0)
);

CREATE TABLE spending (
    id            INTEGER PRIMARY KEY,
    month         TEXT NOT NULL,                  -- Kolkata month, 'YYYY-MM'
    agent         TEXT NOT NULL REFERENCES agents(key),
    what          TEXT NOT NULL,
    amount_paise  INTEGER NOT NULL CHECK (amount_paise >= 0),
    at            TEXT NOT NULL
);

CREATE TRIGGER spending_within_limit BEFORE INSERT ON spending
WHEN NEW.amount_paise + (SELECT COALESCE(SUM(amount_paise), 0) FROM spending WHERE month = NEW.month)
     > (SELECT monthly_limit_paise FROM budget WHERE id = 1)
BEGIN SELECT RAISE(ABORT, 'over the monthly spending limit'); END;

INSERT INTO control (id, changed_at) VALUES (1, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));
INSERT INTO budget (id) VALUES (1);
