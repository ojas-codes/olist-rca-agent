-- Phase 1: Create Medallion Schemas & Dedicated Read-Only Role for AI Agent
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS agent;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rca_agent_ro') THEN
        CREATE ROLE rca_agent_ro LOGIN PASSWORD 'change_me_local_dev';
    END IF;
END $$;

GRANT USAGE ON SCHEMA mart, agent TO rca_agent_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA mart GRANT SELECT ON TABLES TO rca_agent_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA agent GRANT SELECT ON TABLES TO rca_agent_ro;
