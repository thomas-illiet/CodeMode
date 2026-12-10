DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codemode_worker') THEN
        CREATE ROLE codemode_worker LOGIN PASSWORD 'demo-worker';
    END IF;
END
$$;
GRANT CONNECT ON DATABASE codemode TO codemode_worker;
