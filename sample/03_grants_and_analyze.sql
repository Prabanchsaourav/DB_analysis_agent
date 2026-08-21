-- ---------------------------------------------------------------------------
-- Runs last. Two jobs:
--
-- 1. Grant SELECT on everything that now exists. The DEFAULT PRIVILEGES set in
--    00_readonly_user.sql should already cover these, but granting explicitly
--    means the demo works even if the init scripts are reordered or a table is
--    created by a different role.
--
-- 2. ANALYZE. Postgres keeps its row estimates in pg_class.reltuples, and that
--    column is -1 until the table has been analysed. The agent reads those
--    estimates instead of counting rows, so a freshly-loaded database has to be
--    analysed once or every table looks like "unknown".
-- ---------------------------------------------------------------------------

GRANT SELECT ON ALL TABLES IN SCHEMA public TO analyst_ro;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO analyst_ro;

-- The hr schema is created by 01_schema.sql, after 00 set its default
-- privileges, so it needs granting explicitly.
GRANT USAGE ON SCHEMA hr TO analyst_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA hr TO analyst_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA hr GRANT SELECT ON TABLES TO analyst_ro;

ANALYZE;
