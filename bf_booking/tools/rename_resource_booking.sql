-- Rename the OCA `resource_booking` module to `bf_booking` in the database, in ONE transaction.
-- Run it with Odoo STOPPED for this database, after a backup, and BEFORE upgrading `bf_booking`
-- and every installed module of the appointment family in one run:
--   psql -d <database> -v ON_ERROR_STOP=1 -f rename_resource_booking.sql
-- Do NOT uninstall `resource_booking` instead: its uninstall hook deletes booking activities.
-- Safe to replay: on a database already renamed it does nothing and says so.
\set ON_ERROR_STOP 1
BEGIN;

DO $$
DECLARE etat_bf text; etat_rb text;
BEGIN
  SELECT state INTO etat_rb FROM ir_module_module WHERE name = 'resource_booking';
  SELECT state INTO etat_bf FROM ir_module_module WHERE name = 'bf_booking';
  IF etat_rb IS NULL THEN
    IF etat_bf = 'installed' THEN
      RAISE NOTICE 'already renamed: bf_booking installed, resource_booking absent. Nothing to do.';
      RETURN;
    END IF;
    RAISE EXCEPTION 'resource_booking absent and bf_booking is %: unexpected database', etat_bf;
  END IF;
  -- An upgrade run with the OCA code still on the addons_path brings back an uninstalled
  -- resource_booking row next to the renamed module: that is still "already renamed".
  IF etat_rb = 'uninstalled' AND etat_bf = 'installed' THEN
    RAISE NOTICE 'already renamed: bf_booking installed, resource_booking uninstalled. Nothing to do.';
    RETURN;
  END IF;
  IF etat_rb <> 'installed' THEN
    RAISE EXCEPTION 'resource_booking is %, not installed: stopping', etat_rb;
  END IF;
  -- A bf_booking row may exist if the apps list was refreshed with the code on disk:
  -- it must be uninstalled, and it is removed (dependencies cascade).
  IF etat_bf IS NOT NULL THEN
    IF etat_bf <> 'uninstalled' THEN
      RAISE EXCEPTION 'bf_booking already present in state %: stopping', etat_bf;
    END IF;
    IF EXISTS (SELECT 1 FROM ir_model_data WHERE module = 'bf_booking') THEN
      RAISE EXCEPTION 'bf_booking not installed but owns XML identifiers: stopping';
    END IF;
    DELETE FROM ir_model_data WHERE module = 'base' AND name = 'module_bf_booking';
    DELETE FROM ir_module_module WHERE name = 'bf_booking';
    RAISE NOTICE 'uninstalled bf_booking row removed';
  END IF;

  -- Only modules of this family may depend on resource_booking: another extension
  -- (an OCA resource_booking_* module, say) would be left with an unmet dependency
  -- after the upgrade and silently stop loading. Remove or port it first.
  IF EXISTS (SELECT 1 FROM ir_module_module_dependency d
               JOIN ir_module_module m ON m.id = d.module_id
              WHERE d.name = 'resource_booking' AND m.state <> 'uninstalled'
                AND left(m.name, 3) <> 'bf_') THEN
    RAISE EXCEPTION 'modules outside the family depend on resource_booking: %: stopping',
      (SELECT string_agg(m.name, ', ') FROM ir_module_module_dependency d
         JOIN ir_module_module m ON m.id = d.module_id
        WHERE d.name = 'resource_booking' AND m.state <> 'uninstalled'
          AND left(m.name, 3) <> 'bf_');
  END IF;

  UPDATE ir_module_module SET name = 'bf_booking' WHERE name = 'resource_booking';
  UPDATE ir_model_data SET module = 'bf_booking' WHERE module = 'resource_booking';
  UPDATE ir_model_data SET name = 'module_bf_booking'
   WHERE module = 'base' AND name = 'module_resource_booking';
  UPDATE ir_module_module_dependency SET name = 'bf_booking' WHERE name = 'resource_booking';

  IF EXISTS (SELECT 1 FROM ir_model_data WHERE module = 'resource_booking')
     OR EXISTS (SELECT 1 FROM ir_module_module_dependency WHERE name = 'resource_booking') THEN
    RAISE EXCEPTION 'references to resource_booking remain: stopping';
  END IF;
  RAISE NOTICE 'renamed: % XML identifiers under bf_booking',
    (SELECT count(*) FROM ir_model_data WHERE module = 'bf_booking');
END $$;

COMMIT;
