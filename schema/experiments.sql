-- Gruesight experiments database schema (version 1).
-- Owned exclusively by gruesight-experiments (`$GRUESIGHT_WORKSPACE/experiments.db`).
-- Core run records live separately in `$GRUESIGHT_WORKSPACE/gruesight.db` (owned by the `gruesight` binary)
-- and are joined logically by immutable `run_id` + `run_sha256`.

CREATE TABLE experiments (
    id              TEXT PRIMARY KEY,           -- '<game dir name>/<manifest name>'
    manifest_sha256 TEXT NOT NULL,
    plan_sha256     TEXT NOT NULL,
    freeze_sha      TEXT,
    git_commit      TEXT NOT NULL,
    schema_version  INTEGER NOT NULL
) STRICT;

-- One ledger row per run, stored once as JSON; typed columns are generated from it.
-- A JSON type check backs each generated column so wrong types fail closed even if Python is bypassed.
CREATE TABLE experiment_runs (
    row_no     INTEGER PRIMARY KEY AUTOINCREMENT,   -- commit order
    experiment TEXT NOT NULL REFERENCES experiments(id),
    row_json   TEXT NOT NULL CHECK (json_valid(row_json)),
    idx        INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.idx')) STORED,
    arm        TEXT    GENERATED ALWAYS AS (json_extract(row_json, '$.arm')) STORED,
    role       TEXT    GENERATED ALWAYS AS (json_extract(row_json, '$.role')) STORED,
    chain      INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.chain')) STORED,
    seq        INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.seq')) STORED,
    chain_try  INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.chain_try')) STORED,
    replaces   INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.replaces')) STORED,
    run_id     TEXT    GENERATED ALWAYS AS (json_extract(row_json, '$.run_id')) STORED,
    status     TEXT    GENERATED ALWAYS AS (json_extract(row_json, '$.status')) STORED,
    steps      INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.steps')) STORED,
    deaths     INTEGER GENERATED ALWAYS AS (json_extract(row_json, '$.deaths')) STORED,
    cost       REAL    GENERATED ALWAYS AS (json_extract(row_json, '$.cost')) STORED,
    note_cost  REAL    GENERATED ALWAYS AS (json_extract(row_json, '$.note_cost')) STORED,
    probe_cost REAL    GENERATED ALWAYS AS (json_extract(row_json, '$.probe_cost')) STORED,
    UNIQUE (experiment, idx),
    -- required
    CHECK (coalesce(json_type(row_json, '$.idx'), 'absent') = 'integer'),
    CHECK (coalesce(json_type(row_json, '$.arm'), 'absent') = 'text'),
    CHECK (coalesce(json_type(row_json, '$.role'), 'absent') = 'text'),
    CHECK (coalesce(json_type(row_json, '$.status'), 'absent') = 'text'),
    -- optional (absent or null allowed)
    CHECK (coalesce(json_type(row_json, '$.chain'), 'null') IN ('null', 'integer')),
    CHECK (coalesce(json_type(row_json, '$.seq'), 'null') IN ('null', 'integer')),
    CHECK (coalesce(json_type(row_json, '$.chain_try'), 'null') IN ('null', 'integer')),
    CHECK (coalesce(json_type(row_json, '$.replaces'), 'null') IN ('null', 'integer')),
    CHECK (coalesce(json_type(row_json, '$.run_id'), 'null') IN ('null', 'text')),
    CHECK (coalesce(json_type(row_json, '$.steps'), 'null') IN ('null', 'integer')),
    CHECK (coalesce(json_type(row_json, '$.deaths'), 'null') IN ('null', 'integer')),
    CHECK (coalesce(json_type(row_json, '$.cost'), 'null') IN ('null', 'integer', 'real')),
    CHECK (coalesce(json_type(row_json, '$.note_cost'), 'null') IN ('null', 'integer', 'real')),
    CHECK (coalesce(json_type(row_json, '$.probe_cost'), 'null') IN ('null', 'integer', 'real'))
) STRICT;
CREATE INDEX experiment_runs_arm ON experiment_runs (experiment, arm, role);
CREATE INDEX experiment_runs_run ON experiment_runs (run_id);

-- Append-only; n counts per experiment, gapless.
CREATE TABLE seal_events (
    experiment     TEXT NOT NULL REFERENCES experiments(id),
    n              INTEGER NOT NULL CHECK (n >= 1),
    event          TEXT NOT NULL CHECK (event IN ('seal', 'unseal')),
    records_sha256 TEXT,
    reason         TEXT,
    at             TEXT NOT NULL,
    last_row_no    INTEGER CHECK (last_row_no IS NULL OR last_row_no >= 0),
    PRIMARY KEY (experiment, n),
    CHECK (event <> 'seal' OR records_sha256 IS NOT NULL),
    CHECK (event <> 'unseal' OR reason IS NOT NULL),
    CHECK ((event = 'seal') = (last_row_no IS NOT NULL))
) STRICT;

------------------------------------------------------------------- triggers

-- Rule sealed_experiment_is_immutable: while an experiment's latest seal event is 'seal',
-- its experiments row and experiment_runs rows refuse insert.
CREATE TRIGGER sealed_experiment_is_immutable_experiments_insert BEFORE INSERT ON experiments
WHEN (SELECT event FROM seal_events WHERE experiment = NEW.id ORDER BY n DESC LIMIT 1) = 'seal'
BEGIN SELECT RAISE(ABORT, 'sealed_experiment_is_immutable: insert on experiments refused, the experiment is sealed'); END;
CREATE TRIGGER sealed_experiment_is_immutable_experiment_runs_insert BEFORE INSERT ON experiment_runs
WHEN (SELECT event FROM seal_events WHERE experiment = NEW.experiment ORDER BY n DESC LIMIT 1) = 'seal'
BEGIN SELECT RAISE(ABORT, 'sealed_experiment_is_immutable: insert on experiment_runs refused, the experiment is sealed'); END;

-- Rule experiment_records_are_append_only: sealed or not, an experiments row or a ledger row is never updated or deleted.
CREATE TRIGGER experiment_records_are_append_only_experiments_update BEFORE UPDATE ON experiments
BEGIN SELECT RAISE(ABORT, 'experiment_records_are_append_only: update on experiments refused'); END;
CREATE TRIGGER experiment_records_are_append_only_experiments_delete BEFORE DELETE ON experiments
BEGIN SELECT RAISE(ABORT, 'experiment_records_are_append_only: delete on experiments refused'); END;
CREATE TRIGGER experiment_records_are_append_only_experiment_runs_update BEFORE UPDATE ON experiment_runs
BEGIN SELECT RAISE(ABORT, 'experiment_records_are_append_only: update on experiment_runs refused'); END;
CREATE TRIGGER experiment_records_are_append_only_experiment_runs_delete BEFORE DELETE ON experiment_runs
BEGIN SELECT RAISE(ABORT, 'experiment_records_are_append_only: delete on experiment_runs refused'); END;

-- Rule seal_events_are_append_only: no update or delete.
CREATE TRIGGER seal_events_are_append_only_update BEFORE UPDATE ON seal_events
BEGIN SELECT RAISE(ABORT, 'seal_events_are_append_only: update refused'); END;
CREATE TRIGGER seal_events_are_append_only_delete BEFORE DELETE ON seal_events
BEGIN SELECT RAISE(ABORT, 'seal_events_are_append_only: delete refused'); END;

-- Rule seal_event_n_is_next: an insert must carry n = the experiment's maximum n + 1 (1 for the first).
CREATE TRIGGER seal_event_n_is_next BEFORE INSERT ON seal_events
WHEN NEW.n <> (SELECT coalesce(max(n), 0) + 1 FROM seal_events WHERE experiment = NEW.experiment)
BEGIN SELECT RAISE(ABORT, 'seal_event_n_is_next: n must be the experiment''s highest n plus 1'); END;

-- Rule seal_events_alternate: the first event is a 'seal', and an event never equals the latest one.
CREATE TRIGGER seal_events_alternate BEFORE INSERT ON seal_events
WHEN NEW.event = coalesce((SELECT event FROM seal_events WHERE experiment = NEW.experiment ORDER BY n DESC LIMIT 1), 'unseal')
BEGIN SELECT RAISE(ABORT, 'seal_events_alternate: the first event must be a seal, and an event must differ from the latest one'); END;

-- Rule seal_covers_all_rows: a seal's last_row_no must be the experiment's current highest row_no (0 if none).
CREATE TRIGGER seal_covers_all_rows BEFORE INSERT ON seal_events
WHEN NEW.event = 'seal' AND NEW.last_row_no IS NOT (SELECT coalesce(max(row_no), 0) FROM experiment_runs WHERE experiment = NEW.experiment)
BEGIN SELECT RAISE(ABORT, 'seal_covers_all_rows: last_row_no must be the experiment''s current highest row_no'); END;
