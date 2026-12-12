CREATE TABLE stations (
    code text PRIMARY KEY,
    name text NOT NULL,
    x double precision NOT NULL,
    y double precision NOT NULL
);

CREATE TABLE routes (
    code text PRIMARY KEY,
    name text NOT NULL,
    color text NOT NULL,
    simulated boolean NOT NULL
);

CREATE TABLE route_edges (
    route_code text REFERENCES routes ON DELETE CASCADE,
    from_code text REFERENCES stations,
    to_code text REFERENCES stations,
    minutes integer NOT NULL CHECK (minutes > 0),
    PRIMARY KEY (route_code, from_code, to_code),
    CHECK (from_code <> to_code)
);

CREATE TABLE users (
    id uuid PRIMARY KEY,
    email text UNIQUE NOT NULL CHECK (email = lower(email)),
    display_name text NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('passenger','operator','admin')),
    station_code text REFERENCES stations,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((role = 'operator') = (station_code IS NOT NULL))
);

CREATE TABLE sessions (
    token_hash bytea PRIMARY KEY,
    user_id uuid REFERENCES users ON DELETE CASCADE NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_expiry ON sessions (expires_at);
CREATE INDEX sessions_user ON sessions (user_id);

CREATE TABLE rate_windows (
    bucket text NOT NULL,
    subject text NOT NULL,
    window_start bigint NOT NULL,
    hits integer NOT NULL DEFAULT 1,
    PRIMARY KEY (bucket, subject, window_start)
);
CREATE INDEX rate_windows_by_age ON rate_windows (window_start);

CREATE TABLE entries (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('found','report')),
    created_by uuid REFERENCES users NOT NULL,
    category text NOT NULL DEFAULT 'other',
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','open','closed','collected','expired','failed')),
    request_key uuid NOT NULL,
    request_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    UNIQUE (id, kind),
    UNIQUE (created_by, kind, request_key)
);
CREATE INDEX entries_owner ON entries (created_by, kind, created_at DESC);
CREATE INDEX entries_expiry ON entries (expires_at) WHERE state IN ('pending','open','failed');

CREATE TABLE found_items (
    entry_id uuid PRIMARY KEY,
    kind text GENERATED ALWAYS AS ('found') STORED,
    inventory_id text NOT NULL UNIQUE,
    found_station text NOT NULL REFERENCES stations,
    custody_station text NOT NULL REFERENCES stations,
    counter text NOT NULL,
    found_at timestamptz NOT NULL,
    FOREIGN KEY (entry_id, kind) REFERENCES entries (id, kind) ON DELETE CASCADE
);
CREATE INDEX found_custody ON found_items (custody_station, found_at DESC);

CREATE TABLE lost_reports (
    entry_id uuid PRIMARY KEY,
    kind text GENERATED ALWAYS AS ('report') STORED,
    description text NOT NULL,
    lost_at timestamptz,
    boarding text REFERENCES stations,
    destination text REFERENCES stations,
    direction text REFERENCES stations,
    FOREIGN KEY (entry_id, kind) REFERENCES entries (id, kind) ON DELETE CASCADE
);

CREATE TABLE photos (
    id uuid PRIMARY KEY,
    entry_id uuid REFERENCES entries ON DELETE CASCADE NOT NULL,
    object_key text NOT NULL UNIQUE,
    preview_key text UNIQUE,
    digest text NOT NULL,
    perceptual_hash text,
    UNIQUE (entry_id, digest)
);
CREATE INDEX photos_entry ON photos (entry_id);
CREATE INDEX photos_perceptual ON photos (perceptual_hash);

CREATE TABLE attributes (
    entry_id uuid REFERENCES entries ON DELETE CASCADE,
    name text,
    source text CHECK (source IN ('verified','reported','inferred')),
    value jsonb NOT NULL,
    PRIMARY KEY (entry_id, name, source)
);

CREATE TABLE embeddings (
    vector_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entry_id uuid REFERENCES entries ON DELETE CASCADE NOT NULL,
    space text NOT NULL CHECK (space IN ('semantic','visual')),
    model_version text NOT NULL,
    channel text NOT NULL CHECK (channel IN ('text','image','detail')),
    slot integer NOT NULL CHECK (slot >= 0),
    dim integer NOT NULL CHECK (dim > 0),
    data bytea NOT NULL CHECK (octet_length(data) = dim * 4),
    UNIQUE (entry_id, space, model_version, channel, slot)
);

CREATE TABLE vector_clock (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    revision bigint NOT NULL DEFAULT 0
);
INSERT INTO vector_clock DEFAULT VALUES;

CREATE TABLE vector_changes (
    revision bigint PRIMARY KEY,
    entry_id uuid REFERENCES entries NOT NULL
);

CREATE TABLE index_snapshots (
    kind text NOT NULL,
    space text NOT NULL,
    revision bigint NOT NULL,
    model_version text NOT NULL,
    algorithm text NOT NULL,
    path text NOT NULL,
    digest text NOT NULL,
    vector_count bigint NOT NULL,
    byte_count bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, space, model_version, revision)
);

CREATE TABLE candidate_matches (
    report_id uuid REFERENCES lost_reports ON DELETE CASCADE,
    item_id uuid REFERENCES found_items ON DELETE CASCADE,
    score double precision NOT NULL,
    probability double precision CHECK (probability BETWEEN 0 AND 1),
    state text NOT NULL CHECK (state IN ('strong_candidate','manual_review','no_reliable_match')),
    features jsonb NOT NULL,
    contributions jsonb NOT NULL,
    generated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (report_id, item_id)
);
CREATE INDEX matches_report_score ON candidate_matches (report_id, score DESC);

CREATE TABLE claims (
    id uuid PRIMARY KEY,
    report_id uuid NOT NULL,
    item_id uuid NOT NULL,
    claimant_id uuid REFERENCES users NOT NULL,
    status text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted','approved','rejected','released','withdrawn')),
    reviewer_id uuid REFERENCES users,
    review_note text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (report_id, item_id) REFERENCES candidate_matches,
    UNIQUE (claimant_id, item_id)
);
CREATE UNIQUE INDEX one_active_approval ON claims (item_id) WHERE status IN ('approved','released');
CREATE INDEX claims_item_status ON claims (item_id, status);
CREATE INDEX claims_owner ON claims (claimant_id, created_at DESC);

CREATE TABLE ownership_evidence (
    id uuid PRIMARY KEY,
    claim_id uuid REFERENCES claims ON DELETE CASCADE NOT NULL,
    private_text text,
    object_key text UNIQUE,
    expires_at timestamptz NOT NULL,
    CHECK ((private_text IS NULL) <> (object_key IS NULL))
);
CREATE INDEX evidence_claim ON ownership_evidence (claim_id);
CREATE INDEX evidence_expiry ON ownership_evidence (expires_at);

CREATE TABLE custody_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id uuid REFERENCES found_items NOT NULL,
    actor_id uuid REFERENCES users NOT NULL,
    station_code text REFERENCES stations NOT NULL,
    action text NOT NULL CHECK (action IN ('registered','transferred','released')),
    note text,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX custody_item ON custody_history (item_id, occurred_at DESC);

CREATE TABLE notifications (
    id uuid PRIMARY KEY,
    user_id uuid REFERENCES users NOT NULL,
    report_id uuid REFERENCES lost_reports,
    item_id uuid REFERENCES found_items,
    claim_id uuid REFERENCES claims,
    event_key text NOT NULL UNIQUE,
    kind text NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','delivered','failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    read_at timestamptz
);
CREATE INDEX notifications_user ON notifications (user_id, created_at DESC);

CREATE TABLE audit_logs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id uuid REFERENCES users,
    action text NOT NULL,
    entity_id uuid,
    station_code text REFERENCES stations,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_station_time ON audit_logs (station_code, id DESC);

CREATE TABLE outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    topic text NOT NULL,
    dedupe_key text UNIQUE NOT NULL,
    payload jsonb NOT NULL,
    attempts int NOT NULL DEFAULT 0,
    run_after timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    finished_at timestamptz,
    dead_at timestamptz,
    error_kind text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX outbox_ready ON outbox (run_after, id) WHERE finished_at IS NULL AND dead_at IS NULL;
CREATE INDEX outbox_dead ON outbox (dead_at DESC) WHERE dead_at IS NOT NULL;
