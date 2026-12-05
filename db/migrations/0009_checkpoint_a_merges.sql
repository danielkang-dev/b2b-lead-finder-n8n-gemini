-- 0009_checkpoint_a_merges.sql: open item 40, settled at the checkpoint A review (Daniel, 11 Nov 2026;
-- MVP session 3 step 1).
--
-- 1. hand_merge_company(duplicate, survivor, reason): Daniel's hand merges. Run only as postgres, in a
--    migration he has reviewed (no hand edits to the database, 11 Nov 2026); the data login can't run it.
--    Unlike merge_company (0002), it merges two companies that have different websites: P12 keeps that out of
--    every automatic path, so it needs Daniel's call each time. The duplicate keeps its website, so a lookup
--    by that website follows to the survivor (surviving_company). The survivor keeps its name and details and
--    fills its blanks from the duplicate, as in merge_company. Model verdicts stay with the company they were
--    made on; Daniel's follow merges (0003).
--
-- 2. The build's one-off data fix for its own records (checkpoint A) is left out of the public copy: it
--    named real companies.


-- ============================================================================
-- 1. Hand merges
-- ============================================================================

CREATE FUNCTION hand_merge_company(p_duplicate bigint, p_survivor bigint, p_reason text)
RETURNS TABLE (company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  d companies%ROWTYPE;  -- the duplicate
  k companies%ROWTYPE;  -- the company that survives (Daniel names it)
BEGIN
  IF NOT coalesce((SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user), false) THEN
    RAISE EXCEPTION 'Hand merges run only as postgres, in a migration Daniel has reviewed'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_reason IS NULL OR btrim(p_reason) = '' THEN
    RAISE EXCEPTION 'A hand merge needs its reason' USING ERRCODE = 'check_violation';
  END IF;

  PERFORM pg_advisory_xact_lock(54420, 2);  -- the same lock as company saves and merge_company

  SELECT * INTO d FROM companies c WHERE c.company_id = surviving_company(p_duplicate) FOR UPDATE;
  SELECT * INTO k FROM companies c WHERE c.company_id = surviving_company(p_survivor) FOR UPDATE;
  IF d.company_id IS NULL OR k.company_id IS NULL THEN
    RAISE EXCEPTION 'Company % or % doesn''t exist', p_duplicate, p_survivor
      USING ERRCODE = 'foreign_key_violation';
  END IF;
  IF d.company_id = k.company_id THEN
    RETURN QUERY SELECT k.company_id, 'unchanged'::text,
      format('company %s is already company %s', p_duplicate, k.company_id);
    RETURN;
  END IF;

  UPDATE companies c SET merged_into = k.company_id, merge_reason = p_reason
   WHERE c.company_id = d.company_id;
  -- Blanks filled as in merge_company (0002): the location as a group.
  UPDATE companies c SET
    main_phone       = coalesce(c.main_phone, d.main_phone),
    city             = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                            THEN d.city ELSE c.city END,
    province         = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                            THEN d.province ELSE c.province END,
    postal_code      = CASE WHEN c.city IS NULL AND c.province IS NULL AND c.postal_code IS NULL
                            THEN d.postal_code ELSE c.postal_code END,
    country          = coalesce(c.country, d.country),
    employees        = coalesce(c.employees, d.employees),
    revenue          = CASE WHEN c.revenue IS NULL THEN d.revenue ELSE c.revenue END,
    revenue_currency = CASE WHEN c.revenue IS NULL THEN d.revenue_currency ELSE c.revenue_currency END,
    ownership        = coalesce(c.ownership, d.ownership),
    last_seen_at     = now()
  WHERE c.company_id = k.company_id;

  RETURN QUERY SELECT k.company_id, 'merged'::text,
    format('company %s merged into company %s by hand: %s', d.company_id, k.company_id, p_reason);
END
$$;

-- Not for the data login or the read-only login: postgres only.
REVOKE ALL ON FUNCTION hand_merge_company(bigint, bigint, text) FROM PUBLIC;
