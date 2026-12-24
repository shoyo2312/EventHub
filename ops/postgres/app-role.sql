-- The role the app connects as. POSTGRES_USER is a superuser: it can run shell commands on the
-- database server, so one SQL injection would cost the whole machine. Run once, before the
-- first migration:
--   docker compose exec -T postgres psql -U eventhub -v password="..." < ops/postgres/app-role.sql
CREATE ROLE eventhub_app LOGIN PASSWORD :'password' NOSUPERUSER;
GRANT USAGE ON SCHEMA public TO eventhub_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO eventhub_app;
-- And on the tables that later migrations create.
ALTER DEFAULT PRIVILEGES FOR ROLE eventhub IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO eventhub_app;
-- A migration then takes UPDATE and DELETE on admin_actions back: the audit log is only added to.
-- Migrations run as the owner, so these limits never interrupt them.
ALTER ROLE eventhub_app SET statement_timeout = '10s';
ALTER ROLE eventhub_app SET lock_timeout = '5s';
ALTER ROLE eventhub_app SET idle_in_transaction_session_timeout = '60s';
