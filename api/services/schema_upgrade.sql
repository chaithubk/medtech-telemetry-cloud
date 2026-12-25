-- Upgrades a database created by an earlier config/init.sql. Runs in one transaction.
-- The views select *, which pins the column types and order, so they are rebuilt.
DROP VIEW IF EXISTS v_vitals_latest;
DROP VIEW IF EXISTS v_predictions_latest;

ALTER TABLE vitals ADD COLUMN IF NOT EXISTS patient_id VARCHAR(64);
ALTER TABLE vitals ALTER COLUMN quality TYPE VARCHAR(16) USING quality::text;
ALTER TABLE predictions ADD COLUMN IF NOT EXISTS patient_id VARCHAR(64);
ALTER TABLE predictions ADD COLUMN IF NOT EXISTS vitals_timestamp BIGINT;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS patient_id TEXT;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS sample_timestamp BIGINT;

-- Two patients may be sampled in the same millisecond.
ALTER TABLE vitals DROP CONSTRAINT IF EXISTS vitals_timestamp_key;
ALTER TABLE predictions DROP CONSTRAINT IF EXISTS predictions_timestamp_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_vitals_patient_timestamp
    ON vitals (COALESCE(patient_id, ''), timestamp);
CREATE UNIQUE INDEX IF NOT EXISTS uq_predictions_patient_timestamp
    ON predictions (COALESCE(patient_id, ''), timestamp);

CREATE VIEW v_vitals_latest AS
SELECT * FROM vitals ORDER BY timestamp DESC LIMIT 1;
CREATE VIEW v_predictions_latest AS
SELECT * FROM predictions ORDER BY timestamp DESC LIMIT 1;

-- Alarm history: what the device's alarm engine reported, never changed afterwards.
CREATE TABLE IF NOT EXISTS alarm_events (
    id BIGSERIAL PRIMARY KEY,
    writer_session_id TEXT NOT NULL,
    sequence BIGINT NOT NULL,
    timestamp_ms BIGINT NOT NULL,
    event TEXT NOT NULL,
    alarm_id TEXT NOT NULL,
    condition TEXT,
    priority TEXT,
    patient_id TEXT,
    ack_id TEXT,
    actor_id TEXT,
    reason TEXT,
    version TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- A redelivered message is stored once; a missing sequence is a lost event.
    UNIQUE (writer_session_id, sequence)
);
CREATE OR REPLACE FUNCTION refuse_alarm_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'alarm_events is append-only';
END
$$;
DROP TRIGGER IF EXISTS alarm_events_append_only ON alarm_events;
CREATE TRIGGER alarm_events_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON alarm_events
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_alarm_event_change();
