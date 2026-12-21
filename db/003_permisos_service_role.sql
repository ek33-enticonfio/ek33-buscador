-- EK33 Buscador - migracion 003 (21-dic-2026)
-- En proyectos nuevos de Supabase las tablas creadas por SQL no quedan
-- habilitadas para la API. Se da acceso SOLO a la llave de servicio
-- (service_role). anon y authenticated siguen sin acceso.
grant usage on schema public to service_role;
grant all on all tables in schema public to service_role;
grant all on all sequences in schema public to service_role;
alter default privileges in schema public grant all on tables to service_role;
alter default privileges in schema public grant all on sequences to service_role;
