-- ---------------------------------------------------------------------------
-- Creates the read-only role the analysis agent connects as.
--
-- This is the outermost safety layer: even if every guard in the Python code
-- failed, the database itself would refuse a write from this role.
--
-- Runs first (00_) so the DEFAULT PRIVILEGES below apply to every table the
-- later init scripts create.
-- ---------------------------------------------------------------------------

CREATE ROLE analyst_ro WITH LOGIN PASSWORD 'analyst_ro';

-- May open a connection to this database, and nothing more.
GRANT CONNECT ON DATABASE sampledb TO analyst_ro;
GRANT USAGE ON SCHEMA public TO analyst_ro;

-- Explicitly deny the ability to create anything.
REVOKE CREATE ON SCHEMA public FROM analyst_ro;
REVOKE ALL ON DATABASE sampledb FROM PUBLIC;

-- Anything the bootstrap superuser creates from here on is readable.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO analyst_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES TO analyst_ro;
