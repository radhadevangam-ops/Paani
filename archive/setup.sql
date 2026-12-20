-- Owner-only archive. Apply in a transaction after schema.sql.
-- Nothing in the resident API reads this schema.
CREATE SCHEMA IF NOT EXISTS paani_archive;
REVOKE ALL ON SCHEMA paani_archive FROM PUBLIC;
CREATE TABLE IF NOT EXISTS paani_archive.prototype_one (
    locality_id bigint NOT NULL REFERENCES public.localities(id),
    source_id text NOT NULL CHECK (source_id ~ '^[A-Z0-9][A-Z0-9._-]{0,63}$'),
    record_type text NOT NULL DEFAULT 'Documented' CHECK (record_type = 'Documented'),
    actual_arrival timestamptz NOT NULL,
    duration_minutes integer CHECK (duration_minutes BETWEEN 1 AND 1440),
    original_date_ist date,
    original_time_ist time,
    imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (locality_id, source_id),
    UNIQUE (locality_id, actual_arrival),
    CHECK (isfinite(actual_arrival) AND actual_arrival <= imported_at),
    CHECK (original_time_ist IS NULL OR original_date_ist IS NOT NULL),
    CHECK (original_date_ist BETWEEN (actual_arrival AT TIME ZONE 'Asia/Kolkata')::date
                                 AND (imported_at AT TIME ZONE 'Asia/Kolkata')::date),
    CHECK (((original_date_ist + original_time_ist) AT TIME ZONE 'Asia/Kolkata')
           BETWEEN actual_arrival AND imported_at)
);
ALTER TABLE paani_archive.prototype_one ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE paani_archive.prototype_one FROM PUBLIC;

-- Use the real database clock, even if an input supplies its own import date.
CREATE OR REPLACE FUNCTION paani_archive.stamp_receipt() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.imported_at := clock_timestamp();
    ELSE
        NEW.imported_at := OLD.imported_at;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION paani_archive.stamp_receipt() FROM PUBLIC;
CREATE OR REPLACE TRIGGER record_import
    BEFORE INSERT OR UPDATE ON paani_archive.prototype_one
    FOR EACH ROW EXECUTE FUNCTION paani_archive.stamp_receipt();

-- The hosted API roles do not exist on a fresh standalone PostgreSQL server.
DO $$
DECLARE r text;
BEGIN
    FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','service_role')
    LOOP
        EXECUTE format('REVOKE ALL ON SCHEMA paani_archive FROM %I', r);
        EXECUTE format('REVOKE ALL ON TABLE paani_archive.prototype_one FROM %I', r);
        EXECUTE format('REVOKE ALL ON FUNCTION paani_archive.stamp_receipt() FROM %I', r);
    END LOOP;
END;
$$;
