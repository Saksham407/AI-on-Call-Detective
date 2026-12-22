CREATE ROLE ingestion_app LOGIN PASSWORD 'ingestion_fake_password_do_not_use';
GRANT CONNECT ON DATABASE logistics TO ingestion_app;

CREATE SCHEMA IF NOT EXISTS raw AUTHORIZATION platform;
CREATE SCHEMA IF NOT EXISTS staging AUTHORIZATION platform;
CREATE SCHEMA IF NOT EXISTS marts AUTHORIZATION platform;
CREATE SCHEMA IF NOT EXISTS ops AUTHORIZATION platform;

GRANT USAGE ON SCHEMA raw, staging, marts, ops TO ingestion_app;

ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA raw
    GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO ingestion_app;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA staging
    GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO ingestion_app;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA marts
    GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO ingestion_app;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA ops
    GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO ingestion_app;

ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA raw
    GRANT USAGE, SELECT ON SEQUENCES TO ingestion_app;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA staging
    GRANT USAGE, SELECT ON SEQUENCES TO ingestion_app;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA marts
    GRANT USAGE, SELECT ON SEQUENCES TO ingestion_app;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA ops
    GRANT USAGE, SELECT ON SEQUENCES TO ingestion_app;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ro') THEN
        EXECUTE 'CREATE ROLE agent_ro LOGIN PASSWORD ''agent_ro_fake_password_do_not_use''';
    END IF;
END
$$;
GRANT CONNECT ON DATABASE logistics TO agent_ro;
GRANT USAGE ON SCHEMA raw, staging, marts, ops TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA raw, staging, marts, ops TO agent_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE platform IN SCHEMA raw, staging, marts, ops
    GRANT SELECT ON TABLES TO agent_ro;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON ALL TABLES IN SCHEMA raw, staging, marts, ops FROM agent_ro;
REVOKE CREATE ON SCHEMA raw, staging, marts, ops FROM agent_ro;
REVOKE TEMP ON DATABASE logistics FROM PUBLIC;
REVOKE TEMP ON DATABASE logistics FROM agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '5000ms';
ALTER ROLE agent_ro SET lock_timeout = '1000ms';
ALTER ROLE agent_ro SET idle_in_transaction_session_timeout = '10000ms';
