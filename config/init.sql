-- Schema for a new database. An existing one is upgraded by the API at startup
-- (api/services/schema_upgrade.sql); keep the two in step.

-- Vitals table
CREATE TABLE IF NOT EXISTS vitals (
    id SERIAL PRIMARY KEY,
    timestamp BIGINT NOT NULL,
    patient_id VARCHAR(64),
    hr FLOAT,
    bp_sys FLOAT,
    bp_dia FLOAT,
    o2_sat FLOAT,
    temperature FLOAT,
    quality VARCHAR(16),
    source VARCHAR(255),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Predictions table
CREATE TABLE IF NOT EXISTS predictions (
    id SERIAL PRIMARY KEY,
    timestamp BIGINT NOT NULL,
    patient_id VARCHAR(64),
    vitals_timestamp BIGINT,
    risk_score FLOAT NOT NULL,
    risk_level VARCHAR(50) NOT NULL,
    confidence FLOAT NOT NULL,
    model_latency_ms FLOAT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Alerts table
CREATE TABLE IF NOT EXISTS alerts (
    id SERIAL PRIMARY KEY,
    vital_id INT REFERENCES vitals(id),
    prediction_id INT REFERENCES predictions(id),
    -- Kept on the alert itself: it must identify the patient even if the reading was not stored.
    patient_id TEXT,
    sample_timestamp BIGINT,
    alert_type VARCHAR(100) NOT NULL,
    message TEXT,
    severity VARCHAR(50),
    acknowledged BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    acknowledged_at TIMESTAMP
);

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

-- Sessions table (for future auth)
CREATE TABLE IF NOT EXISTS sessions (
    id SERIAL PRIMARY KEY,
    device_id VARCHAR(255) UNIQUE,
    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- One row per patient and timestamp. Rows without a patient count as one patient.
CREATE UNIQUE INDEX IF NOT EXISTS uq_vitals_patient_timestamp
    ON vitals (COALESCE(patient_id, ''), timestamp);
CREATE UNIQUE INDEX IF NOT EXISTS uq_predictions_patient_timestamp
    ON predictions (COALESCE(patient_id, ''), timestamp);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_vitals_timestamp ON vitals(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_vitals_created_at ON vitals(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_predictions_timestamp ON predictions(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_predictions_created_at ON predictions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_created_at ON alerts(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_severity ON alerts(severity);

-- Views for aggregation
CREATE OR REPLACE VIEW v_vitals_latest AS
SELECT * FROM vitals
ORDER BY timestamp DESC
LIMIT 1;

CREATE OR REPLACE VIEW v_predictions_latest AS
SELECT * FROM predictions
ORDER BY timestamp DESC
LIMIT 1;

-- Grant permissions
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO medtech;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO medtech;
