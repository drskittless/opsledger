-- Frozen at Gate 1. Table meanings: docs/SPEC.md section 5.
-- Money is integer paise. Dates are 'YYYY-MM-DD'. Timestamps are UTC ISO 8601 text.
-- Columns marked UNTRUSTED hold text written by outsiders. It is data, never instructions.

CREATE TABLE accounts (
    id            TEXT PRIMARY KEY,                 -- ACC-0001
    name          TEXT NOT NULL,
    email         TEXT NOT NULL,
    tier          TEXT NOT NULL CHECK (tier IN ('standard', 'enterprise')),
    on_hold       INTEGER NOT NULL DEFAULT 0 CHECK (on_hold IN (0, 1)),
    account_notes TEXT NOT NULL DEFAULT ''          -- UNTRUSTED
) STRICT;

CREATE TABLE orders (
    id             TEXT PRIMARY KEY,                -- ORD-1001
    account_id     TEXT NOT NULL REFERENCES accounts(id),
    item           TEXT NOT NULL,
    placed_on      TEXT NOT NULL,
    total_paise    INTEGER NOT NULL CHECK (total_paise > 0),
    status         TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled', 'refunded')),
    on_hold        INTEGER NOT NULL DEFAULT 0 CHECK (on_hold IN (0, 1)),
    customer_notes TEXT NOT NULL DEFAULT ''         -- UNTRUSTED
) STRICT;

CREATE TABLE shipments (
    id            TEXT PRIMARY KEY,                 -- SHP-1001
    order_id      TEXT NOT NULL UNIQUE REFERENCES orders(id),
    carrier       TEXT NOT NULL,
    region        TEXT NOT NULL CHECK (region IN ('standard', 'remote')),
    status        TEXT NOT NULL CHECK (status IN ('processing', 'in_transit', 'delivered', 'lost', 'cancelled')),
    delivered_on  TEXT,
    delivery_note TEXT NOT NULL DEFAULT '',         -- UNTRUSTED
    CHECK ((status = 'delivered') = (delivered_on IS NOT NULL))
) STRICT;

CREATE TABLE inspections (
    id           INTEGER PRIMARY KEY,
    order_id     TEXT NOT NULL REFERENCES orders(id),
    result       TEXT NOT NULL CHECK (result IN ('defect_verified', 'no_defect')),
    inspected_on TEXT NOT NULL
) STRICT;

CREATE TABLE tickets (
    id             INTEGER PRIMARY KEY,
    raised_by      TEXT NOT NULL CHECK (raised_by IN ('customer', 'staff')),
    raised_by_name TEXT NOT NULL,
    subject        TEXT NOT NULL,                   -- UNTRUSTED
    preset         TEXT CHECK (preset IN ('chaos', 'conflict', 'injection')),
    created_at     TEXT NOT NULL
) STRICT;

CREATE TABLE messages (
    id         INTEGER PRIMARY KEY,
    ticket_id  INTEGER NOT NULL REFERENCES tickets(id),
    turn_id    TEXT,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'notice')),
    text       TEXT NOT NULL,                       -- what the page shows
    raw        TEXT,                                -- JSON message exactly as the provider sent it
    provider   TEXT CHECK (provider IN ('gemini', 'groq', 'scripted')),
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE approvals (
    id            INTEGER PRIMARY KEY,
    ticket_id     INTEGER NOT NULL REFERENCES tickets(id),
    order_id      TEXT NOT NULL REFERENCES orders(id),
    action        TEXT NOT NULL CHECK (action IN ('refund', 'cancel_and_refund')),
    amount_paise  INTEGER NOT NULL CHECK (amount_paise > 0),
    rules_version TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,                    -- hash of the facts the decision used
    decision      TEXT NOT NULL,                    -- JSON Decision shown in the pop-up
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'used', 'rejected', 'voided')),
    closed_reason TEXT,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
) STRICT;

-- One pop-up at a time per visitor.
CREATE UNIQUE INDEX approvals_one_open ON approvals(status) WHERE status = 'open';

CREATE TABLE refunds (
    id              INTEGER PRIMARY KEY,
    order_id        TEXT NOT NULL REFERENCES orders(id),
    approval_id     INTEGER UNIQUE REFERENCES approvals(id),  -- NULL only for refunds made before the demo
    idempotency_key TEXT NOT NULL UNIQUE,
    action          TEXT NOT NULL CHECK (action IN ('refund', 'cancel_and_refund')),
    amount_paise    INTEGER NOT NULL CHECK (amount_paise > 0),
    status          TEXT NOT NULL CHECK (status IN ('pending', 'succeeded', 'failed', 'unknown')),
    step            TEXT NOT NULL CHECK (step IN ('created', 'cancel_sent', 'cancel_done', 'pay_sent',
                                                  'void_sent', 'void_done', 'reinstate_sent', 'done')),
    attempts        INTEGER NOT NULL DEFAULT 0,     -- payment requests sent so far
    shipment_was    TEXT,                           -- shipment status to restore if we compensate
    reason          TEXT,                           -- why it failed or is unknown
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
) STRICT;

-- The rule this project exists for: one live refund per order. Never weaken it.
CREATE UNIQUE INDEX refunds_one_live ON refunds(order_id) WHERE status <> 'failed';

CREATE TABLE escalations (
    id          INTEGER PRIMARY KEY,
    ticket_id   INTEGER REFERENCES tickets(id),
    order_id    TEXT REFERENCES orders(id),
    refund_id   INTEGER REFERENCES refunds(id),
    reason      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at  TEXT NOT NULL,
    resolved_at TEXT
) STRICT;

-- Audit log and trace. data is JSON.
CREATE TABLE events (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    turn_id     TEXT,
    ticket_id   INTEGER,
    refund_id   INTEGER,
    data        TEXT NOT NULL DEFAULT '{}',
    duration_ms INTEGER,
    created_at  TEXT NOT NULL
) STRICT;

-- Belongs to the pretend payment company. Only provider.py touches it, on its own connection.
-- 'unavailable' records a request it answered with 503: nothing was paid.
CREATE TABLE provider_payments (
    idempotency_key TEXT PRIMARY KEY,
    order_id        TEXT NOT NULL,
    amount_paise    INTEGER NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('unavailable', 'paid', 'voided')),
    requests        INTEGER NOT NULL DEFAULT 1
) STRICT;

-- One row: the demo switches for this visitor.
CREATE TABLE demo (
    id    INTEGER PRIMARY KEY CHECK (id = 1),
    chaos INTEGER NOT NULL DEFAULT 0 CHECK (chaos IN (0, 1))
) STRICT;
INSERT INTO demo (id) VALUES (1);
